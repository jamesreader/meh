"""One playback of one Plex item in mpv, with progress reported back to Plex.

Plex is the source of truth for watch state: we send timeline updates every 10 s (and on
pause/stop) so Continue Watching matches every other Plex app, and scrobble near the end.
"""

import asyncio
import contextlib
import logging
from collections.abc import Awaitable, Callable
from typing import Any

from .player import Mpv
from .plex import PlexServer, first_part

log = logging.getLogger(__name__)

Emit = Callable[[dict[str, Any]], Awaitable[None]]

REPORT_EVERY_S = 10
WATCHED_AT = 0.90  # fraction of the runtime that counts as watched
OBS_TIME, OBS_PAUSE = 101, 102


class PlaybackSession:
    def __init__(self, mpv: Mpv, server: PlexServer, emit: Emit):
        self.mpv = mpv
        self.server = server
        self.emit = emit
        self.rating_key = ""
        self.title = ""
        self.duration_ms = 0
        self.position_ms = 0
        self.paused = False
        self.ended = False
        self._reporter: asyncio.Task | None = None

    def snapshot(self) -> dict[str, Any]:
        return {
            "id": self.rating_key,
            "title": self.title,
            "position_ms": self.position_ms,
            "duration_ms": self.duration_ms,
            "paused": self.paused,
            "ended": self.ended,
        }

    async def start(self, rating_key: str, resume: bool = True) -> None:
        meta = await self.server.metadata(rating_key)
        part = first_part(meta) if meta else None
        if not meta or not part:
            raise LookupError(f"no playable media for {rating_key}")
        self.rating_key = rating_key
        if meta.get("type") == "episode":
            self.title = f"{meta.get('grandparentTitle', '')} · S{meta.get('parentIndex')}E{meta.get('index')} · {meta.get('title', '')}"
        else:
            self.title = meta.get("title", "")
        self.duration_ms = int(meta.get("duration", 0) or 0)
        offset_ms = int(meta.get("viewOffset", 0) or 0) if resume else 0

        self.mpv.on_event(self._on_event)
        await self.mpv.start()
        await self.mpv.observe(OBS_TIME, "time-pos")
        await self.mpv.observe(OBS_PAUSE, "pause")
        # Subtitles on by default (James reads them even when he can hear fine).
        await self.mpv.set("sid", "auto")
        await self.mpv.load(self.server.part_url(part["key"]), offset_ms / 1000 or None, self.title)
        self._reporter = asyncio.create_task(self._report_loop(), name=f"plex-timeline-{rating_key}")
        await self.emit({"type": "playback", "state": "started", **self.snapshot()})

    async def _on_event(self, msg: dict[str, Any]) -> None:
        ev = msg.get("event")
        if ev == "property-change":
            if msg.get("id") == OBS_TIME and isinstance(msg.get("data"), (int, float)):
                self.position_ms = int(msg["data"] * 1000)
            elif msg.get("id") == OBS_PAUSE and isinstance(msg.get("data"), bool):
                if msg["data"] != self.paused:
                    self.paused = msg["data"]
                    await self._report("paused" if self.paused else "playing")
                    await self.emit({"type": "playback", "state": "paused" if self.paused else "playing",
                                     **self.snapshot()})
        elif ev == "end-file":
            await self.end(stop_player=False)

    async def _report(self, state: str) -> None:
        if not self.duration_ms:
            return
        try:
            await self.server.report_timeline(self.rating_key, state, self.position_ms, self.duration_ms)
        except Exception as e:
            log.warning("timeline report failed: %s", e)

    async def _report_loop(self) -> None:
        while not self.ended:
            await asyncio.sleep(REPORT_EVERY_S)
            if not self.paused:
                await self._report("playing")

    async def end(self, stop_player: bool = True) -> None:
        if self.ended:
            return
        self.ended = True
        if self._reporter:
            self._reporter.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await self._reporter
        await self._report("stopped")
        if self.duration_ms and self.position_ms >= WATCHED_AT * self.duration_ms:
            with contextlib.suppress(Exception):
                await self.server.scrobble(self.rating_key)
        self.mpv.off_event(self._on_event)
        if stop_player and self.mpv.connected:
            with contextlib.suppress(Exception):
                await self.mpv.command("unobserve_property", OBS_TIME)
                await self.mpv.command("unobserve_property", OBS_PAUSE)
                await self.mpv.stop()
        await self.emit({"type": "playback", "state": "ended", **self.snapshot()})
