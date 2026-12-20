"""When each YouTube video was posted, for its card (James, 2026-12-19: "I need each YouTube
thumbnail to show when it was posted ... a lot of shit on here is old af. Which isn't bad or wrong
... But I need to know").

Only the channel rows (their public feeds) and search came with a date; his feeds, playlists and
the hand-picked lists came without one. Google's API gives it, 50 videos to the unit, and a video's
date never changes, so each is asked once and kept on the box (state_dir/youtube-posted.json).
"""

import asyncio
import contextlib
import datetime as dt
import json
import logging
import os
from collections.abc import Awaitable, Callable
from pathlib import Path
from typing import Any

log = logging.getLogger(__name__)

Lookup = Callable[[list[str]], Awaitable[dict[str, float]]]
WAIT_S = 3.0  # a slow answer isn't waited for: the dates show next time


class Posted:
    def __init__(self, path: Path, lookup: Lookup, can: Callable[[], bool] = lambda: True):
        self.path = path
        self.lookup = lookup
        self.can = can  # signed in to Google
        self._dates: dict[str, float] | None = None
        self._asking: asyncio.Task | None = None

    def _load(self) -> dict[str, float]:
        if self._dates is None:
            try:
                self._dates = {k: float(v) for k, v in json.loads(self.path.read_text()).items()}
            except (OSError, ValueError, AttributeError):
                self._dates = {}
        return self._dates

    def _save(self) -> None:
        tmp = self.path.with_suffix(".tmp")
        with contextlib.suppress(OSError):
            tmp.write_text(json.dumps(self._load()))
            os.replace(tmp, self.path)

    async def _ask(self, ids: list[str]) -> None:
        try:
            got = await self.lookup(ids)
        except Exception as e:  # noqa: BLE001 - no dates this time, not a broken row
            log.warning("YouTube dates: %s", e)
            return
        dates = self._load()
        dates.update(got)
        for vid in ids:  # gone, or private: not asked again
            dates.setdefault(vid, 0.0)
        self._save()

    async def fill(self, *rows: list[dict[str, Any]]) -> None:
        """Give each YouTube video in `rows` that has no date its date (`timestamp`; the UI shows
        how long ago)."""
        items = [it for row in rows for it in row if it.get("source") == "youtube" and not it.get("timestamp")]
        if not items:
            return
        dates = self._load()
        missing = list(dict.fromkeys(it["id"] for it in items if it["id"] not in dates))
        if missing and self.can():
            if self._asking is None or self._asking.done():
                self._asking = asyncio.create_task(self._ask(missing))
            with contextlib.suppress(asyncio.TimeoutError):
                await asyncio.wait_for(asyncio.shield(self._asking), WAIT_S)
        for it in items:
            if ts := dates.get(it["id"]):
                it["timestamp"] = ts


def parse(published: str) -> float | None:
    """Google's "2019-03-04T17:00:08Z" as a Unix time."""
    try:
        return dt.datetime.fromisoformat(published.replace("Z", "+00:00")).timestamp()
    except (AttributeError, ValueError):
        return None
