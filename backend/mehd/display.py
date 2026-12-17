"""Refresh-rate matching: the TV runs at the video's frame rate while it plays, so 23.976 film
doesn't judder at 60 Hz, then goes back to what it was.

xrandr on the box's X display does the switching. Only modes the TV offers at the current
resolution are used (lilfucker's Hisense: 60, 59.94, 30, 29.97, 24, 23.98; no 50, so 25/50 fps
video stays at 60). Of the rates that are a whole multiple of the video's, the highest wins:
29.97 video gets 59.94 rather than 29.97, which keeps the UI over it smooth.
"""

import asyncio
import logging
import os
import re
from collections.abc import Awaitable, Callable
from dataclasses import dataclass

log = logging.getLogger(__name__)

# 23.976 and 24 differ by 0.1 %: tight enough to tell them apart, loose enough for xrandr's
# two-decimal rates (23.98 for 23.976).
TOLERANCE = 0.0004

Run = Callable[[list[str]], Awaitable[str]]


@dataclass(frozen=True)
class Mode:
    output: str
    size: str  # "3840x2160"
    rate: float  # the current rate
    rates: tuple[float, ...]  # every rate the output offers at this size
    preferred: float | None = None  # the TV's own rate ("+"): what games and the UI want


def parse_xrandr(text: str) -> Mode | None:
    """The connected output's current mode (the primary one if there are several)."""
    output = size = None
    current: float | None = None
    preferred: float | None = None
    rates: list[float] = []
    primary_found = False
    for line in text.splitlines():
        if m := re.match(r"^(\S+) connected( primary)?", line):
            if output and (primary_found or not m.group(2)):
                continue  # keep the first connected output, or the primary one
            output, primary_found, size, current, preferred, rates = m.group(1), bool(m.group(2)), None, None, None, []
            continue
        if re.match(r"^\S", line):
            continue  # another output, or the Screen line
        if output and size is None and (m := re.match(r"^\s+(\d+x\d+)\s+(.*)$", line)) and "*" in m.group(2):
            size = m.group(1)
            # xrandr writes each rate as "60.00" plus "*" (current) and "+" (preferred), with a
            # space for a mark that isn't there: "60.00*+", "23.98*", and "60.00 +" (two words)
            for tok in m.group(2).split():
                if not tok.rstrip("*+"):
                    if "+" in tok and rates:
                        preferred = rates[-1]
                    continue
                rate = float(tok.rstrip("*+"))
                rates.append(rate)
                if "*" in tok:
                    current = rate
                if "+" in tok:
                    preferred = rate
    if not output or not size or current is None:
        return None
    return Mode(output, size, current, tuple(rates), preferred)


def pick_rate(fps: float, rates: tuple[float, ...]) -> float | None:
    """The best rate for this frame rate, or None when no rate is a whole multiple of it."""
    if not fps or fps <= 0:
        return None
    fits = [r for r in rates for k in (1, 2, 3) if abs(r - k * fps) / (k * fps) <= TOLERANCE]
    return max(fits) if fits else None


async def _xrandr(args: list[str]) -> str:
    proc = await asyncio.create_subprocess_exec("xrandr", *args, stdout=asyncio.subprocess.PIPE,
                                                stderr=asyncio.subprocess.PIPE, env=os.environ.copy())
    out, err = await proc.communicate()
    if proc.returncode:
        raise RuntimeError(f"xrandr {' '.join(args)}: {err.decode(errors='replace').strip()}")
    return out.decode(errors="replace")


class RefreshMatcher:
    """Switches the display to suit a video, and back when playback is over."""

    def __init__(self, run: Run | None = None, settle_s: float = 2.0,
                 save: Callable[[dict | None], None] | None = None, load: Callable[[], dict | None] | None = None):
        self.run = run or (lambda args: _xrandr(args))  # looked up late: tests swap _xrandr out
        self.settle_s = settle_s  # the TV re-syncs after a switch: playback waits this long
        self.original: Mode | None = None  # the mode before the first switch, to go back to
        # The original is written down too, so that if mehd dies mid-film the next start puts the
        # screen back (crash recovery): otherwise the TV would sit at 23.98 Hz until the next play.
        self._save = save or (lambda _m: None)
        self._load = load or (lambda: None)

    async def recover(self) -> bool:
        """After a crash: back to the mode a previous run switched away from, if any."""
        saved = self._load()
        if not saved:
            return False
        try:
            self.original = Mode(saved["output"], saved["size"], float(saved["rate"]), ())
            return await self.restore()
        except Exception as e:
            log.warning("display: couldn't put the screen back after a restart: %s", e)
            self._save(None)
            return False

    async def current(self) -> Mode | None:
        return parse_xrandr(await self.run(["--query"]))

    async def match(self, fps: float) -> float | None:
        """Switch for a video at `fps`. Returns the new rate, or None if nothing changed."""
        mode = await self.current()
        if not mode:
            return None
        rate = pick_rate(fps, mode.rates)
        if rate is None or abs(rate - mode.rate) < 0.005:
            return None
        if self.original is None:
            self.original = mode
            self._save({"output": mode.output, "size": mode.size, "rate": mode.rate})
        await self.run(["--output", mode.output, "--mode", mode.size, "--rate", f"{rate:.2f}"])
        log.info("display %s %s: %.2f Hz -> %.2f Hz for %.3f fps", mode.output, mode.size, mode.rate, rate, fps)
        return rate

    async def restore(self) -> bool:
        """Back to the rate from before playback. True if it switched."""
        if self.original is None:
            return False
        orig, self.original = self.original, None
        self._save(None)
        try:
            mode = await self.current()
        except Exception as e:  # can't tell where it is: switch anyway
            log.warning("display: couldn't read the current mode: %s", e)
            mode = None
        if mode and abs(mode.rate - orig.rate) < 0.005:
            return False
        await self.run(["--output", orig.output, "--mode", orig.size, "--rate", f"{orig.rate:.2f}"])
        log.info("display %s back to %.2f Hz", orig.output, orig.rate)
        return True

    async def reset(self) -> bool:
        """The TV's own rate, whatever happened before (Steam's games want 60 Hz, not a film's 23.98):
        back to the rate from before playback, else to the TV's preferred rate. True if it switched."""
        if self.original is not None:
            return await self.restore()
        mode = await self.current()
        if not mode or mode.preferred is None or abs(mode.rate - mode.preferred) < 0.005:
            return False
        await self.run(["--output", mode.output, "--mode", mode.size, "--rate", f"{mode.preferred:.2f}"])
        log.info("display %s back to its own %.2f Hz (was %.2f)", mode.output, mode.preferred, mode.rate)
        return True
