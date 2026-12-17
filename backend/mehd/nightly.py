"""The nightly refresh, folded into mehd: a long-running player can get worse with time (Plex
HTPC's did: 4K dropped frames after a day, fine again after a restart), so at 04:10, when nothing
plays and nobody's watching, MEH. starts its player fresh. Plex HTPC's own 04:00 restart stays
its timer's job while Plex HTPC is still on the box.

- the standalone mpv (no shell): quit; the next play starts a new one;
- the shell (meh-ui), when it's the app on screen: restarted, so its libmpv and web view are new.
Skipped while anything plays, within 30 minutes of the last play, and while the TV is on.
MEH_NIGHTLY=off turns it off; MEH_NIGHTLY=HH:MM moves it."""

import asyncio
import contextlib
import datetime as dt
import logging
import os
import resource
from collections.abc import Awaitable, Callable
from typing import Any

log = logging.getLogger(__name__)

QUIET_S = 30 * 60


def next_run(now: dt.datetime, at: str) -> dt.datetime:
    h, m = (int(x) for x in at.split(":"))
    t = now.replace(hour=h, minute=m, second=0, microsecond=0)
    return t if t > now else t + dt.timedelta(days=1)


async def _systemctl(*args: str) -> tuple[int, str]:
    proc = await asyncio.create_subprocess_exec("systemctl", "--user", *args, stdout=asyncio.subprocess.PIPE,
                                                stderr=asyncio.subprocess.DEVNULL)
    out, _ = await proc.communicate()
    return proc.returncode or 0, out.decode().strip()


class Nightly:
    def __init__(self, d: Any, at: str | None = None, systemctl: Callable[..., Awaitable[tuple[int, str]]] = _systemctl):
        self.d = d
        self.at = (at if at is not None else os.environ.get("MEH_NIGHTLY", "04:10")).strip().lower()
        self.systemctl = systemctl
        self._task: asyncio.Task | None = None

    @property
    def enabled(self) -> bool:
        return self.at not in ("off", "no", "0", "")

    def start(self) -> None:
        if self.enabled:
            self._task = asyncio.create_task(self._loop(), name="nightly")

    async def close(self) -> None:
        if self._task:
            self._task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await self._task

    async def _loop(self) -> None:
        while True:
            now = dt.datetime.now()
            await asyncio.sleep((next_run(now, self.at) - now).total_seconds())
            try:
                await self.run()
            except Exception:
                log.exception("nightly refresh failed")

    async def why_not(self) -> str | None:
        d = self.d
        if d.session is not None and not d.session.ended:
            return "something is playing"
        if d.last_played and asyncio.get_running_loop().time() - d.last_played < QUIET_S:
            return "played in the last 30 minutes"
        if d.tv is not None:
            try:
                if await d.tv.power_mode() == "PowerOn":
                    return "the TV is on"
            except Exception:
                return "couldn't ask the TV whether it's on"
        return None

    async def run(self) -> list[str]:
        """Do it now (if it's quiet). Returns what it did."""
        if reason := await self.why_not():
            log.info("nightly refresh skipped: %s", reason)
            return []
        done = []
        mpv = self.d.mpv
        if mpv.connected and not mpv.embedded:
            await mpv.close()
            done.append("player")
        front = None
        with contextlib.suppress(Exception):
            front = (await asyncio.to_thread(self.d.switcher.status)).get("front")
        code, state = await self.systemctl("is-active", "meh-ui")
        # never pull the screen away from Steam (a game), or anything else that has it
        if state == "active" and front in (None, "meh", "mpv") and not self.d.steam.active:
            if mpv.embedded:
                await mpv.close(quit_player=False)
            await self.systemctl("restart", "meh-ui")
            done.append("shell")
        log.info("nightly refresh: %s (mehd max RSS %d MB)", ", ".join(done) or "nothing to refresh",
                 resource.getrusage(resource.RUSAGE_SELF).ru_maxrss // 1024)
        return done
