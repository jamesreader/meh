"""His channels' newest videos from YouTube's own per-channel feeds, no cookies needed.

The cookie feeds (Subscriptions, Watch later, History) die whenever the exported cookies go
stale, which left the YouTube tab one row deep (James, 2026-12-18: "only has two rows... We can
do better than that"). Every channel has a public Atom feed of its last 15 uploads; with his
subscriptions from Google sign-in, that's a Subscriptions row and a row per favourite channel,
and it never needs signing in again.
"""
from __future__ import annotations

import asyncio
import logging
import time
import xml.etree.ElementTree as ET
from datetime import datetime
from typing import Any

import httpx

from .client import _age, _views

log = logging.getLogger(__name__)

FEED = "https://www.youtube.com/feeds/videos.xml?channel_id={}"
NS = {"a": "http://www.w3.org/2005/Atom", "yt": "http://www.youtube.com/xml/schemas/2015",
      "media": "http://search.yahoo.com/mrss/"}
CACHE_S = 1200  # a channel's feed, for 20 minutes
SHORT_MAX_S = 180  # Shorts run up to three minutes; anything longer is a video


def parse(xml: str | bytes) -> list[dict[str, Any]]:
    """A channel feed's videos as MEH. items (the shape of client.normalize_video), newest first."""
    root = ET.fromstring(xml)
    out = []
    for e in root.findall("a:entry", NS):
        vid = e.findtext("yt:videoId", namespaces=NS)
        if not vid:
            continue
        channel = (e.findtext("a:author/a:name", default="", namespaces=NS) or "").strip()
        cid = e.findtext("yt:channelId", namespaces=NS)
        if cid and not cid.startswith("UC"):
            cid = "UC" + cid
        published = e.findtext("a:published", namespaces=NS)
        ts = datetime.fromisoformat(published).timestamp() if published else None
        stats = e.find("media:group/media:community/media:statistics", NS)
        views = int(stats.get("views", 0)) if stats is not None else None
        still = f"https://i.ytimg.com/vi/{vid}/hqdefault.jpg"
        out.append({
            "source": "youtube", "id": vid, "type": "video",
            "title": e.findtext("a:title", default="", namespaces=NS),
            "subtitle": " · ".join(x for x in (channel, _views(views), _age(ts)) if x),
            "summary": (e.findtext("media:group/media:description", default="", namespaces=NS) or "")[:400],
            "poster": None, "still": still, "backdrop": still,
            "duration_ms": 0, "view_offset_ms": 0, "progress": 0, "watched": False,
            "channel": channel, "channel_id": cid, "verified": False, "timestamp": ts,
        })
    out.sort(key=lambda v: v["timestamp"] or 0, reverse=True)
    return out


class ChannelFeeds:
    """The channel feeds, cached, plus which of their videos are Shorts (a TV shows them badly)."""

    def __init__(self, http: httpx.AsyncClient, *, parallel: int = 8, clock=time.monotonic):
        self.http = http
        self.clock = clock
        self._feeds: dict[str, tuple[float, list[dict[str, Any]]]] = {}
        self._short: dict[str, bool] = {}
        self._gate = asyncio.Semaphore(parallel)

    async def channel(self, cid: str) -> list[dict[str, Any]]:
        hit = self._feeds.get(cid)
        if hit and self.clock() - hit[0] < CACHE_S:
            return hit[1]
        async with self._gate:
            try:
                r = await self.http.get(FEED.format(cid), timeout=10)
                r.raise_for_status()
                items = parse(r.content)
            except (httpx.HTTPError, ET.ParseError) as e:
                log.info("YouTube feed for %s: %s", cid, e)
                return hit[1] if hit else []  # an old copy beats a hole in the row
        self._feeds[cid] = (self.clock(), items)
        return items

    async def channels(self, cids: list[str]) -> dict[str, list[dict[str, Any]]]:
        got = await asyncio.gather(*(self.channel(c) for c in cids))
        return dict(zip(cids, got))

    async def _is_short(self, vid: str) -> bool:
        """YouTube answers /shorts/<id> itself for a Short and redirects to /watch for anything else."""
        if vid in self._short:
            return self._short[vid]
        async with self._gate:
            try:
                r = await self.http.head(f"https://www.youtube.com/shorts/{vid}", follow_redirects=False, timeout=8)
            except httpx.HTTPError:
                return False  # don't remember a guess
        self._short[vid] = r.status_code == 200
        return self._short[vid]

    async def no_shorts(self, items: list[dict[str, Any]], durations: dict[str, int] | None = None) -> list[dict[str, Any]]:
        """`items` without Shorts, or streams that are live or still to come (a length of 0). A
        known length over three minutes needs no asking."""
        durations = durations or {}
        items = [v for v in items if durations.get(v["id"]) != 0]
        for v in items:
            if durations.get(v["id"]):
                v["duration_ms"] = durations[v["id"]] * 1000
        unsure = [v for v in items if not (durations.get(v["id"], 0) > SHORT_MAX_S)]
        short = await asyncio.gather(*(self._is_short(v["id"]) for v in unsure))
        drop = {v["id"] for v, s in zip(unsure, short) if s}
        return [v for v in items if v["id"] not in drop]


def merged(feeds: dict[str, list[dict[str, Any]]], limit: int, max_age_days: float = 30) -> list[dict[str, Any]]:
    """Every channel's videos in one list, newest first: a Subscriptions feed."""
    since = time.time() - max_age_days * 86400
    every = [v for items in feeds.values() for v in items if (v["timestamp"] or 0) >= since]
    every.sort(key=lambda v: v["timestamp"] or 0, reverse=True)
    return every[:limit]


# His channels' feeds read for Subscriptions; rows for favourite channels (most watched first,
# posting within the month, with enough to fill a row); rows for his playlists
SUB_FEEDS, FAV_ROWS, FAV_RECENT_DAYS, FAV_MIN, PLAYLIST_ROWS = 40, 4, 30, 4, 6


async def channel_rows(google: Any, feeds: ChannelFeeds, channels: list[dict[str, Any]],
                       playlists: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Subscriptions from his channels' own feeds, a row per favourite channel, a row per playlist.
    `channels` in YouTube's relevance order (the ones he watches most first), from Google sign-in."""
    got = await feeds.channels([c["id"] for c in channels[:SUB_FEEDS]]) if channels else {}
    subs = merged(got, 40)
    favs = []
    for c in channels[:SUB_FEEDS]:
        vs = got.get(c["id"]) or []
        if merged({c["id"]: vs}, 1, max_age_days=FAV_RECENT_DAYS) and len(vs) >= FAV_MIN:
            favs.append((c, vs))
        if len(favs) == FAV_ROWS + 2:  # a spare or two, for rows that Shorts empty
            break
    lists = [p for p in playlists if p.get("count")][:PLAYLIST_ROWS]
    listed = await asyncio.gather(*(google.playlist_items(p["id"], 30) for p in lists), return_exceptions=True)
    listed = [vs if isinstance(vs, list) else [] for vs in listed]
    # No Shorts or live streams: lengths come in one API call per 50, a short one is checked with YouTube
    ids = list(dict.fromkeys(v["id"] for v in subs + [v for _, vs in favs for v in vs] + [v for vs in listed for v in vs]))
    durations: dict[str, int] = {}
    if ids and google.signed_in:
        try:
            durations = await google.durations(ids)
        except Exception as e:  # noqa: BLE001 - lengths are nice to have
            log.info("YouTube durations: %s", e)
    kept = await asyncio.gather(feeds.no_shorts(subs, durations), *(feeds.no_shorts(vs, durations) for _, vs in favs))
    out: list[dict[str, Any]] = []
    if kept[0]:
        out.append({"id": "yt.subs", "title": "Subscriptions", "items": kept[0][:30]})
    out += [{"id": f"yt.ch.{c['id']}", "title": c["title"], "items": vs}
            for (c, _), vs in zip(favs, kept[1:]) if len(vs) >= FAV_MIN][:FAV_ROWS]
    for p, vs in zip(lists, listed):
        for v in vs:  # his own picks: shown as they are, with their lengths
            v["duration_ms"] = durations.get(v["id"], 0) * 1000
        if vs:
            out.append({"id": f"yt.pl.{p['id']}", "title": p["title"], "items": vs})
    return out


async def warm(google: Any, feeds: ChannelFeeds) -> None:
    """Read his channels' feeds and sort out their Shorts ahead of the YouTube tab (the first time
    takes several seconds)."""
    if not google.signed_in:
        return
    try:
        channels = await google.subscriptions()
        await channel_rows(google, feeds, channels[:60], [])
    except Exception as e:  # noqa: BLE001 - it's only a head start
        log.info("YouTube warm-up: %s", e)
