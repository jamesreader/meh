"""MEH.'s own Watch later list. YouTube's Watch later can't be added to by any app (Google closed it
in 2016), so "Watch later" on the couch lands here, newest first, and shows as a row on YouTube's tab."""

import time
from typing import Any

MAX = 200
KEEP = ("source", "id", "type", "title", "subtitle", "summary", "poster", "still", "backdrop", "duration_ms",
        "channel", "channel_id")


class WatchLater:
    def __init__(self, store: Any):
        self.store = store

    def items(self) -> list[dict[str, Any]]:
        return [{**v, "view_offset_ms": 0, "progress": 0, "watched": False} for v in self.store.get("youtube_later") or []]

    def has(self, video_id: str) -> bool:
        return any(v["id"] == video_id for v in self.store.get("youtube_later") or [])

    def add(self, video: dict[str, Any]) -> None:
        keep = {k: video.get(k) for k in KEEP} | {"source": "youtube", "type": "video", "saved_at": int(time.time())}
        rest = [v for v in self.store.get("youtube_later") or [] if v["id"] != keep["id"]]
        self.store.update(youtube_later=[keep, *rest][:MAX])

    def remove(self, video_id: str) -> None:
        self.store.update(youtube_later=[v for v in self.store.get("youtube_later") or [] if v["id"] != video_id])
