"""Steam Big Picture next to MEH. (James, 2026-12-16: "Setup steam and add a link in MEH to switch
to it" ... "In steam BP exit to desktop to switch back to MEH.").

Games in MEH.'s menu opens Steam's Big Picture on the TV, starting Steam if it isn't running. While
Steam has the screen MEH. counts as busy (no deploy, no nightly refresh, no screensaver over a
game). Steam's own "Exit to desktop" brings MEH. back: Big Picture's window goes away, Steam's
desktop window (no use on a TV) is left behind MEH. Quitting Steam does the same. Steam keeps
running behind MEH., so going back to Games is quick.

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


class Steam:
    POLL_S = 1.5
    START_WAIT_S = 600.0  # Steam's first start updates itself before Big Picture shows
    GONE_AFTER_S = 30.0  # no Steam process this long after asking: it didn't start

    def __init__(self, switcher: Switcher, on_front: Callable[[str], Awaitable[None]],
                 command: list[str] | None = None):
        self.switcher = switcher
        self.on_front = on_front  # "steam" when it has the screen, "meh" when MEH. is back
        self.command = command
        self.watcher: asyncio.Task | None = None

    @property
    def installed(self) -> bool:
        return bool(self.command)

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
            argv = ["systemd-run", "--user", "--collect", "--quiet", *unit, *argv]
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
        if not self.active:
            self.watcher = asyncio.create_task(self._watch(), name="steam-watch")
        await self.on_front("steam")
        return how

    async def back(self) -> None:
        """MEH. takes the screen back (the switch button): Steam stays running behind it."""
        if self.watcher and not self.watcher.done():
            self.watcher.cancel()
        self.watcher = None

    async def _watch(self) -> None:
        loop = asyncio.get_running_loop()
        started = loop.time()
        seen = False
        try:
            while True:
                await asyncio.sleep(self.POLL_S)
                found = await self._windows()
                up = "steam" in found or "game" in found
                if up:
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
        with contextlib.suppress(Exception):
            await asyncio.to_thread(self.switcher.show, "meh")
        await self.on_front("meh")
