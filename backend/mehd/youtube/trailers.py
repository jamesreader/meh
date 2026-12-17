"""Trailer Park: lean back and let the trailers roll, one after another.

A channel is a YouTube search shaped to find real trailers (Coming soon: the newest first; a genre
or a decade: shuffled). Whatever's playing gets matched to a title, so one button can act on it:
Play if the library has it, Get It if Radarr can. Skip moves on, and nothing plays twice in a session.
"""

import asyncio
import logging
import random
import re
import time
from collections.abc import Awaitable, Callable
from typing import Any

log = logging.getLogger(__name__)

CHANNELS: list[dict[str, Any]] = [
    {"id": "coming-soon", "title": "Coming soon", "query": "official trailer", "newest": True},
    {"id": "horror", "title": "Horror", "query": "horror movie official trailer"},
    {"id": "sci-fi", "title": "Sci-fi", "query": "sci-fi movie official trailer"},
    {"id": "action", "title": "Action", "query": "action movie official trailer"},
    {"id": "comedy", "title": "Comedy", "query": "comedy movie official trailer"},
    {"id": "thriller", "title": "Thrillers", "query": "thriller movie official trailer"},
    {"id": "animation", "title": "Animation", "query": "animated movie official trailer"},
    {"id": "80s", "title": "The 80s", "query": "1980s movie original trailer", "era": True},
    {"id": "90s", "title": "The 90s", "query": "1990s movie original trailer", "era": True},
    {"id": "00s", "title": "The 2000s", "query": "2000s movie original trailer", "era": True},
]
CHANNEL = {c["id"]: c for c in CHANNELS}
FIRST_PAGE = 40  # trailers asked for at a time

NOT_A_TRAILER = re.compile(r"\b(reaction|reacts?|breakdown|explained|easter eggs|fan[- ]?made|concept|parody|"
                           r"\bai\b|recap|review|ending|every|top \d+|compilation|vs\.?|interview)\b", re.I)
IS_TRAILER = re.compile(r"\b(trailer|teaser)\b", re.I)


def is_trailer(v: dict[str, Any]) -> bool:
    secs = v["duration_ms"] / 1000
    return bool(IS_TRAILER.search(v["title"])) and not NOT_A_TRAILER.search(v["title"]) and 40 <= secs <= 400


def parse_title(text: str) -> tuple[str, int | None]:
    """"Dune: Part Three | Official Trailer" → ("Dune: Part Three", None); "THE THING (1982) Trailer"
    → ("THE THING", 1982). Good enough to look the movie up."""
    year = None
    if m := re.search(r"\((19|20)\d\d\)|\b(19[2-9]\d|20[0-4]\d)\b", text):
        year = int(re.sub(r"\D", "", m.group(0)))
    t = re.split(r"\s[|–—-]\s|\s\(|\[|\bofficial\b|\b(final |teaser |international |red band )?trailer\b|\bteaser\b",
                 text, maxsplit=1, flags=re.I)[0]
    t = re.sub(r"\b(19|20)\d\d\b|\b4k\b|\bhd\b", "", t, flags=re.I)
    return re.sub(r"\s+", " ", t).strip(" -:|"), year


def channel_query(c: dict[str, Any]) -> str:
    """The search a channel plays: genres get this year's trailers, eras and Coming soon don't."""
    return c["query"] if c.get("era") or c.get("newest") else f"{c['query']} {time.localtime().tm_year}"


Search = Callable[..., Awaitable[list[dict[str, Any]]]]
Match = Callable[[str, int | None], Awaitable[dict[str, Any] | None]]


class TrailerPark:
    def __init__(self, channel: str, search: Search, match: Match):
        self.channel = CHANNEL[channel]
        self.search = search
        self.match_fn = match
        self.queue: list[dict[str, Any]] = []
        self.played: set[str] = set()
        self.now: dict[str, Any] | None = None
        self.match: dict[str, Any] | None = None  # the playing trailer's title: {key, state, id, title, year}
        self.page = 0

    async def fill(self) -> None:
        """More trailers for the queue (another search page once one runs dry)."""
        c = self.channel
        self.page += 1
        size = FIRST_PAGE * self.page  # yt-dlp pages by asking for more
        found = await self.search(channel_query(c), size, newest=bool(c.get("newest")))
        seen = self.played | {v["id"] for v in self.queue}
        fresh = [v for v in found if is_trailer(v) and v["id"] not in seen]
        if not c.get("newest"):
            random.shuffle(fresh)
        self.queue.extend(fresh)

    def peek(self) -> dict[str, Any] | None:
        return self.queue[0] if self.queue else None

    async def advance(self) -> dict[str, Any] | None:
        """The next trailer (it's now playing), matched to its title. None: nothing left."""
        if len(self.queue) < 3:
            await self.fill()
        if not self.queue:
            return None
        self.now = self.queue.pop(0)
        self.played.add(self.now["id"])
        name, year = parse_title(self.now["title"])
        try:
            self.match = await self.match_fn(name, year) if name else None
        except Exception:
            self.match = None
        return self.now

    def view(self) -> dict[str, Any]:
        return {"channel": self.channel["id"], "channel_title": self.channel["title"], "match": self.match,
                "left": len(self.queue)}


async def _yes(url: str) -> bool:
    return True


class ParkThumbs:
    """A real trailer's thumbnail for each channel's tile (James: "actual thumbnails on the Trailer
    Park tiles"). It's from the very search the channel plays, asked the same way, so the YouTube
    cache has the first trailers ready when OK starts it. A few searches at a time; kept for hours."""

    KEEP_S = 6 * 3600
    RETRY_S = 600  # a search that failed or found nothing: try again after this

    def __init__(self, search: Search, exists: Callable[[str], Awaitable[bool]] | None = None, at_once: int = 2):
        self.search = search
        self.exists = exists or _yes
        self.found: dict[str, tuple[float, str | None]] = {}
        self._gate = asyncio.Semaphore(at_once)
        self._pending: dict[str, asyncio.Future[None]] = {}

    def _fresh(self, cid: str) -> bool:
        hit = self.found.get(cid)
        return bool(hit) and time.monotonic() - hit[0] < (self.KEEP_S if hit[1] else self.RETRY_S)

    async def find(self, cid: str) -> str | None:
        """The channel's thumbnail URL, None if there's none to show (yet). Asked again while a search
        is on its way, it waits for that one."""
        if not self._fresh(cid):
            if cid not in self._pending:
                self._pending[cid] = asyncio.ensure_future(self._look(cid))
                self._pending[cid].add_done_callback(lambda _: self._pending.pop(cid, None))
            await asyncio.shield(self._pending[cid])
        return self.found[cid][1]

    async def _look(self, cid: str) -> None:
        c = CHANNEL[cid]
        thumb = None
        async with self._gate:
            try:
                found = await self.search(channel_query(c), FIRST_PAGE, newest=bool(c.get("newest")))
                trailers = [v for v in found if is_trailer(v) and v.get("still")]
                if trailers:
                    v = trailers[0]
                    # search often lists only a small frame grab; the full 1280×720 one is nearly always there
                    big = f"https://i.ytimg.com/vi/{v['id']}/hq720.jpg"
                    thumb = v["still"] if "hq720" in v["still"] or "maxres" in v["still"] else (
                        big if await self.exists(big) else v["still"])
            except Exception as e:
                log.warning("Trailer Park %s: no thumbnail: %s", cid, e)
        self.found[cid] = (time.monotonic(), thumb)

    async def warm(self) -> None:
        """Find every channel's thumbnail that isn't known (the YouTube tab opening)."""
        await asyncio.gather(*(self.find(c["id"]) for c in CHANNELS if not self._fresh(c["id"])))
