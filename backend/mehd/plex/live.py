"""Plex's notification socket: the moment the library changes, not on a poll.

mehd keeps one outbound connection to the server's /:/websockets/notifications (the server
token in a header, nothing listening on this box) and reconnects with backoff. A movie, show or
episode that's finished processing (timeline state 5) or deleted (9), or a library scan ending,
starts a short wait (DEBOUNCE_S) that gathers the rest of the burst; then `on_change` runs once.
"""

import asyncio
import contextlib
import json
import logging
import ssl
from collections.abc import Awaitable, Callable
from typing import Any

import websockets

log = logging.getLogger(__name__)

DEBOUNCE_S = 5.0
LIBRARY_TYPES = {1, 2, 4}  # movie, show, episode (3 is a season: its episodes come too)
DONE, DELETED = 5, 9
SCAN_ACTIVITIES = ("library.refresh.items", "library.update.section", "library.update.item.metadata")
BACKOFF_S = (1, 2, 5, 10, 30, 60)
STEADY_S = 60  # a connection up this long resets the backoff


def relevant(message: dict[str, Any]) -> bool:
    """Whether a notification means the library's contents changed."""
    c = message.get("NotificationContainer") or {}
    kind = c.get("type")
    if kind == "timeline":
        return any(e.get("type") in LIBRARY_TYPES and e.get("state") in (DONE, DELETED)
                   and e.get("identifier", "com.plexapp.plugins.library") == "com.plexapp.plugins.library"
                   for e in c.get("TimelineEntry") or [])
    if kind == "activity":
        return any(a.get("event") == "ended" and (a.get("Activity") or {}).get("type") in SCAN_ACTIVITIES
                   for a in c.get("ActivityNotification") or [])
    return False


class PlexLive:
    def __init__(self, base_url: str, headers: dict[str, str], on_change: Callable[[], Awaitable[None]],
                 debounce: float = DEBOUNCE_S, connect: Callable[..., Any] = websockets.connect):
        self.url = base_url.rstrip("/").replace("https://", "wss://", 1).replace("http://", "ws://", 1) \
            + "/:/websockets/notifications"
        self.headers = headers
        self.on_change = on_change
        self.debounce = debounce
        self.connect = connect
        self.connected = False
        self._task: asyncio.Task | None = None
        self._pending: asyncio.Task | None = None

    def start(self) -> None:
        if self._task is None or self._task.done():
            self._task = asyncio.create_task(self._run(), name="plex-live")

    async def close(self) -> None:
        for t in (self._task, self._pending):
            if t:
                t.cancel()
                with contextlib.suppress(asyncio.CancelledError, Exception):
                    await t
        self.connected = False

    async def _run(self) -> None:
        tries = 0
        while True:
            loop = asyncio.get_running_loop()
            up_at = None
            try:
                kw: dict[str, Any] = {"additional_headers": self.headers, "open_timeout": 15, "ping_interval": 30}
                if self.url.startswith("wss://"):
                    kw["ssl"] = ssl.create_default_context()
                async with self.connect(self.url, **kw) as ws:
                    self.connected = True
                    up_at = loop.time()
                    log.info("Plex notifications: connected")
                    # anything that happened while we weren't listening
                    if tries:
                        self.changed()
                    async for raw in ws:
                        with contextlib.suppress(ValueError, AttributeError, TypeError):
                            if relevant(json.loads(raw)):
                                self.changed()
            except asyncio.CancelledError:
                raise
            except Exception as e:
                log.info("Plex notifications: %s", e or type(e).__name__)
            self.connected = False
            if up_at is not None and loop.time() - up_at >= STEADY_S:
                tries = 0
            wait = BACKOFF_S[min(tries, len(BACKOFF_S) - 1)]
            tries += 1
            await asyncio.sleep(wait)

    def changed(self) -> None:
        """Something changed: run on_change once, DEBOUNCE_S after the first of a burst."""
        if self._pending is not None and not self._pending.done():
            return
        self._pending = asyncio.create_task(self._after_wait(), name="plex-live-change")

    async def _after_wait(self) -> None:
        await asyncio.sleep(self.debounce)
        try:
            await self.on_change()
        except Exception:
            log.exception("library change handler failed")
