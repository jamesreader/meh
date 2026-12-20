"""The row a YouTube video was started from, as its queue (James, 2026-12-19: "next and previous
buttons in the player ... YouTube should be able to play another video right after the current
one ends. Like YouTube on the web does. With a toggle to turn auto play on or off").

Kara's fireplaces, his Subscriptions, a playlist: Next plays the card after this one in that row,
Previous the one before, and with autoplay on the next one starts when this one ends.
"""

import re
from typing import Any

VIDEO_ID = re.compile(r"^[A-Za-z0-9_-]{11}$")
MOST = 200


class RowQueue:
    def __init__(self, items: list[dict[str, Any]], current_id: str):
        self.items = [v for v in items[:MOST] if isinstance(v, dict) and v.get("source") == "youtube"
                      and VIDEO_ID.match(str(v.get("id", "")))]
        ids = [v["id"] for v in self.items]
        self.at = ids.index(current_id) if current_id in ids else -1  # not in the row: next is its first

    def peek(self, step: int = 1) -> dict[str, Any] | None:
        i = self.at + step
        return self.items[i] if 0 <= i < len(self.items) else None

    def move(self, step: int) -> dict[str, Any] | None:
        """The video `step` away (it's now the one playing). None: the row ends that way."""
        item = self.peek(step)
        if item is not None:
            self.at += step
        return item

    async def advance(self) -> dict[str, Any] | None:  # as TrailerPark's, for autoplay
        return self.move(1)
