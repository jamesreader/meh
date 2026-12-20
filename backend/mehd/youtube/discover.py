"""More of YouTube on its tab (James, 2026-12-19: "I need more rows, more variety, more
recommendations. YouTube is blah right now. It is not adequate.").

- "Because you watched …": YouTube's own "up next" for the last few things in his History.
- "Popular in …": what's popular on YouTube by category (Google sign-in, one unit a row).

Shorts are left out (his home feed was mostly under a minute), so is what he's already watched,
and no video shows up in two of these rows. The rows are kept for KEEP_S and made again in the
background, so the tab never waits on them twice.
"""

import asyncio
import contextlib
import logging
import re
import time
from collections.abc import Awaitable, Callable
from typing import Any

import httpx

from .account import iso_seconds
from .client import normalize_video
from .posted import parse as parse_posted

log = logging.getLogger(__name__)

NEXT_URL = "https://www.youtube.com/youtubei/v1/next?prettyPrint=false"
WEB = {"clientName": "WEB", "clientVersion": "2.20251201.01.00", "hl": "en", "gl": "US"}
UA = "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0 Safari/537.36"
SHORT_MAX_S = 180
# YouTube's categories worth a row on a TV, in the order they come
POPULAR = [("28", "Popular in science & tech"), ("20", "Popular in gaming"), ("25", "Popular in news"),
           ("1", "Popular in film & animation"), ("10", "Popular in music"), ("17", "Popular in sports"),
           ("2", "Popular in cars"), ("26", "Popular in how-to"), ("23", "Popular in comedy")]
SEEDS, LATER_SEEDS = 4, 2  # "Because you watched" rows (History), "More like" rows (Watch later)
CLIP_MIN_S = 90  # his home feed is full of half-minute clips that aren't Shorts either: not on a TV
AMBIENCE_S = 2 * 3600  # a fireplace or rain video: one such row is plenty
ROW = 20
KEEP_S = 60 * 60  # about 40 API units each time, of 10,000 a day
FIRST_WAIT_S = 8.0  # the first time: wait this long, then show the tab and finish in the background


def _seconds(text: str) -> int:
    """'1:30:11' -> 5411."""
    if not re.fullmatch(r"\d+(:\d\d){1,2}", text or ""):
        return 0
    n = 0
    for part in text.split(":"):
        n = n * 60 + int(part)
    return n


def _views(text: str) -> int | None:
    m = re.fullmatch(r"([\d.]+)([KMB]?)", (text or "").strip())
    if not m:
        return None
    return int(float(m.group(1)) * {"": 1, "K": 1e3, "M": 1e6, "B": 1e9}[m.group(2)])


def _walk(o: Any):
    if isinstance(o, dict):
        yield o
        for v in o.values():
            yield from _walk(v)
    elif isinstance(o, list):
        for v in o:
            yield from _walk(v)


def lockups(data: dict[str, Any]) -> list[dict[str, Any]]:
    """The videos in a watch page's "up next" (YouTube's lockup view models), as yt-dlp-shaped entries."""
    side = (((data.get("contents") or {}).get("twoColumnWatchNextResults") or {}).get("secondaryResults") or {})
    out = []
    for lv in (o["lockupViewModel"] for o in _walk(side) if isinstance(o.get("lockupViewModel"), dict)):
        if lv.get("contentType") != "LOCKUP_CONTENT_TYPE_VIDEO" or not re.fullmatch(r"[A-Za-z0-9_-]{11}", str(lv.get("contentId", ""))):
            continue
        meta = (lv.get("metadata") or {}).get("lockupMetadataViewModel") or {}
        rows = (((meta.get("metadata") or {}).get("contentMetadataViewModel") or {}).get("metadataRows") or [])
        parts = [[(p.get("text") or {}).get("content") or "" for p in r.get("metadataParts") or []] for r in rows]
        badges = [b["thumbnailBadgeViewModel"].get("text") or "" for b in _walk(lv.get("contentImage") or {})
                  if isinstance(b.get("thumbnailBadgeViewModel"), dict)]
        channel_id = next((o["browseEndpoint"].get("browseId") for o in _walk(meta.get("image") or {})
                           if isinstance(o.get("browseEndpoint"), dict)), None)
        out.append({"id": lv["contentId"], "title": ((meta.get("title") or {}).get("content") or ""),
                    "channel": (parts[0][0] if parts and parts[0] else ""), "channel_id": channel_id,
                    "duration": next((_seconds(b) for b in badges if _seconds(b)), 0),
                    "view_count": _views(parts[1][0]) if len(parts) > 1 and parts[1] else None})
    return out


async def related(http: httpx.AsyncClient, video_id: str) -> list[dict[str, Any]]:
    """What YouTube puts "up next" beside a video (no sign-in, no quota)."""
    r = await http.post(NEXT_URL, json={"context": {"client": WEB}, "videoId": video_id},
                        headers={"User-Agent": UA}, timeout=10)
    r.raise_for_status()
    return [normalize_video(e) for e in lockups(r.json())]


async def popular(google: Any, category: str, pages: int = 4) -> list[dict[str, Any]]:
    """What's popular on YouTube in a category, Shorts and live streams left out (most of it is
    Shorts now: a few pages of 50, one API unit each, for a row)."""
    items, token = [], None
    for _ in range(pages):
        d = await google.api("GET", "/videos", params={"part": "snippet,contentDetails,statistics", "chart": "mostPopular",
                                                      "regionCode": "US", "videoCategoryId": category, "maxResults": 50,
                                                      **({"pageToken": token} if token else {})})
        items += d.get("items") or []
        token = d.get("nextPageToken")
        if not token:
            break
    out = []
    for it in items:
        sn, secs = it.get("snippet") or {}, iso_seconds((it.get("contentDetails") or {}).get("duration") or "")
        if secs <= SHORT_MAX_S or sn.get("liveBroadcastContent") not in (None, "none"):
            continue
        views = (it.get("statistics") or {}).get("viewCount")
        out.append(normalize_video({"id": it["id"], "title": sn.get("title"), "channel": sn.get("channelTitle"),
                                    "channel_id": sn.get("channelId"), "duration": secs,
                                    "view_count": int(views) if views else None,
                                    "timestamp": parse_posted(sn.get("publishedAt") or "")}))
    return out


def _short_title(t: str, most: int = 42) -> str:
    return t if len(t) <= most else t[:most].rsplit(" ", 1)[0].rstrip(" -:|,") + "…"


class Discover:
    """The tab's extra rows, kept and made again in the background."""

    def __init__(self, http: httpx.AsyncClient, google: Any, no_shorts: Callable[[list[dict[str, Any]]], Awaitable[list[dict[str, Any]]]],
                 clock: Callable[[], float] = time.monotonic):
        self.http, self.google, self.no_shorts, self.clock = http, google, no_shorts, clock
        self._kept: tuple[float, list[dict[str, Any]]] | None = None
        self._making: asyncio.Task | None = None

    async def rows(self, history: list[dict[str, Any]], later: list[dict[str, Any]], skip: set[str]) -> list[dict[str, Any]]:
        """`history`: his History, newest first, and `later`, his Watch later (the seeds); `skip`:
        ids not to show (already in another row)."""
        fresh = self._kept and self.clock() - self._kept[0] < KEEP_S
        if not fresh and (self._making is None or self._making.done()):
            self._making = asyncio.create_task(self._make(history, later, skip), name="youtube-discover")
        if self._kept:
            return self._kept[1]  # an older copy now; the new one next time
        with contextlib.suppress(asyncio.TimeoutError):
            await asyncio.wait_for(asyncio.shield(self._making), FIRST_WAIT_S)
        return self._kept[1] if self._kept else []

    async def _make(self, history: list[dict[str, Any]], later: list[dict[str, Any]], skip: set[str]) -> None:
        try:
            rows = await self.make(history, later, skip)
        except Exception as e:  # noqa: BLE001 - the tab goes on without them
            log.warning("YouTube discover rows: %s", e)
            return
        if rows or not self._kept:
            self._kept = (self.clock(), rows)

    async def make(self, history: list[dict[str, Any]], later: list[dict[str, Any]], skip: set[str]) -> list[dict[str, Any]]:
        watched = {v["id"] for v in history}
        seeds: list[tuple[str, dict[str, Any]]] = []
        channels: set[Any] = set()
        ambience = False
        for why, videos, most in (("Because you watched", history, SEEDS), ("More like", later, LATER_SEEDS)):
            n = 0
            for v in videos:  # the last few, a channel once, no Shorts or lists' videos, one fireplace
                secs = (v.get("duration_ms") or 0) / 1000
                if n == most:
                    break
                if v["id"] in skip or v.get("channel") in channels or secs <= SHORT_MAX_S or (ambience and secs >= AMBIENCE_S):
                    continue
                seeds.append((why, v))
                channels.add(v.get("channel"))
                ambience = ambience or secs >= AMBIENCE_S
                n += 1
        got = await asyncio.gather(*(related(self.http, v["id"]) for _, v in seeds),
                                   *(popular(self.google, c) for c, _ in POPULAR) if self.google.signed_in else (),
                                   return_exceptions=True)
        for g in got:
            if isinstance(g, BaseException):
                log.info("YouTube discover: %s", g)
        lists = [g if isinstance(g, list) else [] for g in got]
        because = lists[:len(seeds)]
        pop = lists[len(seeds):]
        because = await asyncio.gather(*(self.no_shorts([v for v in vs if not 0 < v["duration_ms"] < CLIP_MIN_S * 1000])
                                         for vs in because))
        seen = set(skip) | watched
        out_because, out_pop = [], []

        def fresh(vs: list[dict[str, Any]]) -> list[dict[str, Any]]:
            kept = [v for v in vs if v["id"] not in seen][:ROW]
            seen.update(v["id"] for v in kept)
            return kept

        for (why, v), vs in zip(seeds, because):
            if len(kept := fresh(vs)) >= 4:
                out_because.append({"id": f"yt.because.{v['id']}", "title": f"{why} {_short_title(v['title'])}", "items": kept})
        for (cat, title), vs in zip(POPULAR, pop):
            if len(kept := fresh(vs)) >= 4:
                out_pop.append({"id": f"yt.popular.{cat}", "title": title, "items": kept})
        # one of each in turn: his own taste, then the wider world
        out = []
        for i in range(max(len(out_because), len(out_pop))):
            out += out_because[i:i + 1] + out_pop[i:i + 1]
        return out
