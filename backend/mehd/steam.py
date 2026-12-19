"""Steam Big Picture next to MEH. (James, 2026-12-16: "Setup steam and add a link in MEH to switch
to it" ... "In steam BP exit to desktop to switch back to MEH.").

Games in MEH.'s menu opens Steam's Big Picture on the TV, starting Steam if it isn't running. While
Steam has the screen MEH. counts as busy (no deploy, no nightly refresh, no screensaver over a
game). Steam's own "Exit to desktop" brings MEH. back: Big Picture's window goes away, Steam's
desktop window (no use on a TV) is left behind MEH. Quitting Steam does the same. Steam keeps
running behind MEH., so going back to Games is quick.

A game started from MEH.'s Games page (James: "direct launching an installed game from MEH.") goes
straight in, and closing it brings MEH. back, not Big Picture.

Steam runs in its own systemd user unit, so a deploy restarting mehd never takes a game down with it.
The command is MEH_STEAM_CMD when set, else Flathub's Steam if installed, else `steam` on the PATH.
"""

import asyncio
import contextlib
import logging
import os
import shlex
import shutil
from collections.abc import Awaitable, Callable
from pathlib import Path

from .windows import Switcher

log = logging.getLogger(__name__)

FLATPAK_ID = "com.valvesoftware.Steam"
UNIT = "meh-steam"


def find_command() -> list[str] | None:
    if cmd := os.environ.get("MEH_STEAM_CMD"):
        return shlex.split(cmd)
    flatpak_dirs = (Path.home() / ".local/share/flatpak/app" / FLATPAK_ID, Path("/var/lib/flatpak/app") / FLATPAK_ID)
    if shutil.which("flatpak") and any(p.exists() for p in flatpak_dirs):
        return ["flatpak", "run", FLATPAK_ID]
    if path := shutil.which("steam"):
        return [path]
    return None


async def _run(*argv: str) -> int:
    try:
        p = await asyncio.create_subprocess_exec(*argv, stdout=asyncio.subprocess.DEVNULL, stderr=asyncio.subprocess.DEVNULL)
        return await p.wait()
    except OSError:
        return 127


async def _run_out(argv: list[str]) -> tuple[int, str]:
    try:
        p = await asyncio.create_subprocess_exec(*argv, stdin=asyncio.subprocess.DEVNULL, stdout=asyncio.subprocess.PIPE,
                                                 stderr=asyncio.subprocess.STDOUT)
        out, _ = await p.communicate()
        return p.returncode or 0, out.decode(errors="replace")
    except OSError as e:
        return 127, str(e)


class Steam:
    POLL_S = 1.5
    START_WAIT_S = 600.0  # Steam's first start updates itself before Big Picture shows
    GONE_AFTER_S = 30.0  # no Steam process this long after asking: it didn't start
    GAME_GONE_S = 5.0  # a game from MEH. with no window this long is over (a launcher may hand over to the game)
    # Steam just started: the game asked for once Big Picture is up and this long on. A game on the
    # command line that starts Steam ran mid-logon and was lost (2026-12-18: "only steam").
    SETTLE_S = 5.0

    def __init__(self, switcher: Switcher, on_front: Callable[[str], Awaitable[None]],
                 command: list[str] | None = None):
        self.switcher = switcher
        self.on_front = on_front  # "steam" when it has the screen, "meh" when MEH. is back
        self.command = command
        self.watcher: asyncio.Task | None = None
        self.game: int | None = None  # the game MEH. started (its close brings MEH. back)
        self._asking: asyncio.Task | None = None  # Steam starting: the game asked for once it's up

    @property
    def installed(self) -> bool:
        return bool(self.command)

    async def install(self, on_step: Callable[[str], Awaitable[None]]) -> None:
        """Flathub's Steam, for this user, and Steam's controller rules. James approves it first
        (Settings > Games). RuntimeError with what went wrong."""
        if not shutil.which("flatpak"):
            raise RuntimeError("Flatpak isn't installed on this box")
        steps = [
            ("Adding Flathub", ["flatpak", "remote-add", "--user", "--if-not-exists", "flathub",
                                "https://dl.flathub.org/repo/flathub.flatpakrepo"]),
            ("Downloading Steam", ["flatpak", "install", "--user", "-y", "--noninteractive", "flathub", FLATPAK_ID]),
        ]
        for label, argv in steps:
            await on_step(label)
            code, out = await _run_out(argv)
            if code:
                raise RuntimeError(f"{label} failed: {out.strip()[-200:]}")
        # Controllers: Steam's udev rules. Needs root; a box without passwordless sudo goes without.
        await on_step("Setting up controllers")
        code, out = await _run_out(["sudo", "-n", "apt-get", "install", "-y", "-q", "steam-devices"])
        if code:
            log.info("steam-devices not installed (%s): controllers may need it", out.strip()[-120:])
        self.command = find_command()
        if not self.command:
            raise RuntimeError("Steam installed, but MEH. can't find it")

    @property
    def active(self) -> bool:
        """Steam has the screen (or is coming up to take it)."""
        return self.watcher is not None and not self.watcher.done()

    async def _windows(self) -> dict:
        try:
            return await asyncio.to_thread(self.switcher.find)
        except Exception:
            return {}

    async def running(self) -> bool:
        return await _run("pgrep", "-x", "steam") == 0

    async def _launch(self, *args: str) -> None:
        assert self.command
        argv = [*self.command, *args]
        if shutil.which("systemd-run") and os.environ.get("XDG_RUNTIME_DIR"):
            unit = [f"--unit={UNIT}"] if "-gamepadui" in args else []
            # The user manager has no DISPLAY of its own (the kiosk's X session may never tell it):
            # hand Steam the screen MEH. is on, or it exits at once.
            env = [f"--setenv={k}={os.environ[k]}" for k in ("DISPLAY", "XAUTHORITY", "PULSE_SERVER")
                   if os.environ.get(k)]
            argv = ["systemd-run", "--user", "--collect", "--quiet", *unit, *env, *argv]
        log.info("steam: %s", shlex.join(argv))
        await asyncio.create_subprocess_exec(*argv, stdin=asyncio.subprocess.DEVNULL, stdout=asyncio.subprocess.DEVNULL,
                                             stderr=asyncio.subprocess.DEVNULL, start_new_session=True)

    async def open(self) -> str:
        """Put Big Picture on the TV: "shown" (it was up), "opening" (asked Steam) or "starting"."""
        if not self.command:
            raise LookupError("Steam isn't installed")
        found = await self._windows()
        if "steam" in found:
            await asyncio.to_thread(self.switcher.show, "steam")
            how = "shown"
        elif await self.running():
            await self._launch("steam://open/bigpicture")
            how = "opening"
        else:
            await self._launch("-gamepadui")
            how = "starting"
        self.game = None
        if not self.active:
            self.watcher = asyncio.create_task(self._watch(), name="steam-watch")
        await self.on_front("steam")
        return how

    async def play(self, appid: int) -> str:
        """Start an installed game: "launching" (Steam was running) or "starting" (Steam first)."""
        if not self.command:
            raise LookupError("Steam isn't installed")
        url = f"steam://rungameid/{appid}"
        if self._asking:
            self._asking.cancel()
        if await self.running():
            await self._launch(url)
            how = "launching"
        else:
            await self._launch("-gamepadui")
            self._asking = asyncio.create_task(self._when_up(url, appid), name="steam-ask")
            how = "starting"
        self.game = appid
        if not self.active:
            self.watcher = asyncio.create_task(self._watch(), name="steam-watch")
        await self.on_front("steam")
        return how

    async def _when_up(self, url: str, appid: int) -> None:
        """Steam starting: the game once Big Picture is on screen and settled (unless he left)."""
        loop = asyncio.get_running_loop()
        started = loop.time()
        try:
            while "steam" not in await self._windows():
                if loop.time() - started > self.START_WAIT_S:
                    return
                await asyncio.sleep(self.POLL_S)
            await asyncio.sleep(self.SETTLE_S)
            if self.game == appid:
                await self._launch(url)
        finally:
            if self._asking is asyncio.current_task():
                self._asking = None

    async def _front(self) -> str | None:
        try:
            return await asyncio.to_thread(self.switcher.front)
        except Exception:
            return None

    async def back(self) -> None:
        """MEH. takes the screen back (the switch button): Steam stays running behind it."""
        if self.watcher and not self.watcher.done():
            self.watcher.cancel()
        if self._asking:
            self._asking.cancel()
        self.watcher = None
        self.game = None

    async def _watch(self) -> None:
        loop = asyncio.get_running_loop()
        started = loop.time()
        seen = False
        game_seen: float | None = None  # when a game's window was last up
        try:
            while True:
                await asyncio.sleep(self.POLL_S)
                found = await self._windows()
                # a game: one Steam named (steam_app_<id>), or a window none of ours in front (native games)
                if "game" in found or await self._front() == "other":
                    seen = True
                    game_seen = loop.time()
                    continue
                if self.game is not None and game_seen is not None:
                    if loop.time() - game_seen < self.GAME_GONE_S:
                        continue
                    log.info("steam: game %s closed: MEH. again", self.game)
                    break
                if "steam" in found:
                    seen = True
                    continue
                waited = loop.time() - started
                if seen:
                    log.info("steam: Big Picture closed: MEH. again")
                    break
                if waited > self.START_WAIT_S or (waited > self.GONE_AFTER_S and not await self.running()):
                    log.warning("steam: Big Picture never came up (%.0f s): MEH. again", waited)
                    break
        except asyncio.CancelledError:
            raise
        except Exception:
            log.exception("steam watcher failed")
        self.watcher = None
        self.game = None
        with contextlib.suppress(Exception):
            await asyncio.to_thread(self.switcher.show, "meh")
        await self.on_front("meh")
