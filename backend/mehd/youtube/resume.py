"""Where each YouTube video was left, so playing it again picks up there (James, 2026-12-20:
"Doesn't seem I can resume a YouTube video if I back out of it").

Plex keeps its own resume points; YouTube gives no app its. So the box keeps them
(state_dir/youtube-resume.json), with the card, for YouTube's "Continue watching" row.
"""

import contextlib
import json
import os
import time
from pathlib import Path
from typing import Any

from .later import KEEP

MAX = 100  # the latest left; older ones start over
FROM_MS = 10_000  # left in the first seconds: not started
END_MS = 60_000  # this close to the end (or in its last 5%, if that's shorter): watched
SAVE_EVERY_S = 60  # while it plays; a pause or a stop saves at once


class ResumePoints:
    def __init__(self, path: Path):
        self.path = path
        self._points: dict[str, dict[str, Any]] | None = None  # the latest left last
        self._saved_at = 0.0

    def _load(self) -> dict[str, dict[str, Any]]:
        if self._points is None:
            try:
                got = json.loads(self.path.read_text())
                self._points = {p["video"]["id"]: p for p in got if p["position_ms"] > 0 and p["duration_ms"] > 0}
            except (OSError, ValueError, KeyError, TypeError):
                self._points = {}
        return self._points

    def _save(self) -> None:
        self._saved_at = time.monotonic()
        tmp = self.path.with_suffix(".tmp")
        with contextlib.suppress(OSError):
            self.path.parent.mkdir(parents=True, exist_ok=True)
            tmp.write_text(json.dumps(list(self._load().values())))
            os.replace(tmp, self.path)

    def note(self, video: dict[str, Any], position_ms: int, duration_ms: int, *, finished: bool = False,
             playing: bool = False) -> None:
        """It's at `position_ms` now. Barely started, or as good as over: it starts from the top next time."""
        points = self._load()
        had = points.pop(video["id"], None)
        left = duration_ms - position_ms
        if not finished and position_ms >= FROM_MS and left > min(END_MS, duration_ms * 0.05):
            points[video["id"]] = {"position_ms": position_ms, "duration_ms": duration_ms,
                                   "video": {k: video.get(k) for k in (*KEEP, "timestamp")}}
            for vid in list(points)[:-MAX]:
                del points[vid]
        elif had is None:
            return
        if not playing or time.monotonic() - self._saved_at >= SAVE_EVERY_S:
            self._save()

    def at(self, video_id: str) -> int | None:
        p = self._load().get(video_id)
        return p["position_ms"] if p else None

    def mark(self, *rows: list[dict[str, Any]]) -> None:
        """Put each YouTube video's progress on its card. Always set: rows are cached, points move."""
        points = self._load()
        for it in (it for row in rows for it in row if it.get("source") == "youtube"):
            p = points.get(it["id"])
            it["view_offset_ms"] = p["position_ms"] if p else 0
            it["progress"] = p["position_ms"] / p["duration_ms"] if p else 0
            if p and not it.get("duration_ms"):
                it["duration_ms"] = p["duration_ms"]

    def items(self) -> list[dict[str, Any]]:
        """The videos left part-way, the latest first."""
        return [{**p["video"], "watched": False} for p in reversed(self._load().values()) if p["video"].get("title")]
