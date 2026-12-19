"""YouTube through yt-dlp: search, channels and feeds, as MEH. items; playback goes to mpv's ytdl hook.

No API key and no quota: yt-dlp reads YouTube the way a browser does. Without an account that's
search, channels and trailers. With James's cookies (~/.config/meh/youtube-cookies.txt, exported
from a browser signed in to YouTube) it's his own YouTube too: the home feed, subscriptions,
Watch later and history, and Premium's better streams.
"""

import asyncio
import json
import logging
import os
import shlex
import shutil
import sys
import tempfile
import time
from collections.abc import Awaitable, Callable
from pathlib import Path
from typing import Any

import httpx
from urllib.parse import quote_plus

log = logging.getLogger(__name__)

# Renoir (lilfucker's APU) decodes VP9 and HEVC in hardware but not AV1: never pick AV1.
# No AV1 (the Ryzen iGPU can't decode it). Audio from the HLS manifest first: since 2026-12 the TV
# client's https audio (251 and friends) answers 403 for some videos, even to yt-dlp's own headers,
# and mpv then fails the whole file. The HLS audio (233/234) comes from the same client as the HLS
# video that does play. Measured on lilfucker: 3 of 8 new trailers failed before, 0 after.
YTDL_FORMAT = ("bv*[vcodec!^=av01][height<=2160]+ba[protocol^=m3u8]"
               "/bv*[vcodec!^=av01][height<=2160]+ba/b[vcodec!^=av01]/b")
# A second try when a video still won't open: video and audio both from the HLS manifest.
YTDL_FALLBACK = "bv*[protocol^=m3u8][vcodec!^=av01]+ba[protocol^=m3u8]/b[vcodec!^=av01]/b"
CACHE_S = 600
COOKIES = Path.home() / ".config" / "meh" / "youtube-cookies.txt"

# yt-dlp's names for the signed-in feeds (they need cookies)
FEEDS = {"home": ":ytrec", "subscriptions": ":ytsubs", "later": ":ytwatchlater", "history": ":ythistory"}

Extract = Callable[[str, int], Awaitable[dict[str, Any]]]
Owners = Callable[[list[str]], Awaitable[dict[str, str]]]  # video ids -> their channels' names


def _wrapper_dir() -> Path:
    base = os.environ.get("XDG_RUNTIME_DIR") or tempfile.gettempdir()
    return Path(base) / "meh"


def ytdlp_path() -> str:
    """An executable yt-dlp for mehd and for mpv's ytdl hook: the one that ships with mehd (vendored
    and upgraded on every deploy, with deno for YouTube's JS challenges) through a small wrapper,
    since mpv may run outside mehd's PYTHONPATH (the shell's libmpv); else the system's."""
    try:
        import yt_dlp
    except ImportError:
        return shutil.which("yt-dlp") or "yt-dlp"
    site = Path(yt_dlp.__file__).resolve().parent.parent
    try:
        from deno import find_deno_bin
        js = f" --js-runtimes deno:{shlex.quote(find_deno_bin())}"
    except (ImportError, FileNotFoundError):
        js = ""
    script = (f"#!/bin/sh\nPYTHONPATH={shlex.quote(str(site))} exec {shlex.quote(sys.executable)} -m yt_dlp"
              f" --no-update{js} \"$@\"\n")
    path = _wrapper_dir() / "yt-dlp"
    if not path.exists() or path.read_text() != script:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(script)
        path.chmod(0o755)
    return str(path)


def cookies() -> Path | None:
    return COOKIES if COOKIES.is_file() else None


async def _extract(url: str, limit: int) -> dict[str, Any]:
    args = [ytdlp_path(), "-J", "--flat-playlist", "--no-warnings", "--playlist-end", str(limit)]
    if c := cookies():
        args += ["--cookies", str(c)]
    proc = await asyncio.create_subprocess_exec(*args, url, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE)
    out, err = await proc.communicate()
    if proc.returncode:
        raise RuntimeError(f"yt-dlp {url}: {err.decode(errors='replace').strip()[-300:]}")
    return json.loads(out)


def still(video_id: str) -> str:
    """A video's 16:9 picture, 1280×720: every video MEH. shows gets this one (2026-12-19: the 4:3
    hqdefault put black bars in the backdrop). The few with nothing that big fall back to the
    320×180 one in the UI (ytpic.ts)."""
    return f"https://i.ytimg.com/vi/{video_id}/hq720.jpg"


def small(video_id: str) -> str:
    """The 320×180 picture every video has (the UI's fallback, ytpic.ts, picks the same)."""
    return f"https://i.ytimg.com/vi/{video_id}/mqdefault.jpg"


def _thumb(e: dict[str, Any]) -> str:
    """The video's own 16:9 picture: maxresdefault when yt-dlp lists it, else hq720 (still).

    Only those two are 16:9 as plain URLs. yt-dlp's other "16:9" ones are crops of a 4:3 picture
    (hqdefault.jpg?sqp=…) or ones YouTube is A/B testing (hq720_custom_2.jpg?…), and both load
    only with a signed query that expires: without it, black bars or YouTube's grey placeholder.
    """
    names = {(t.get("url") or "").split("?")[0].rsplit("/", 1)[-1] for t in e.get("thumbnails") or []}
    if "maxresdefault.jpg" in names:
        return f"https://i.ytimg.com/vi/{e['id']}/maxresdefault.jpg"
    return still(e["id"])


# what Watch later and History keep for a video that's gone: nothing to play or show
GONE = {"[Deleted video]", "[Private video]"}


def _views(n: int | None) -> str | None:
    if not n:
        return None
    for div, unit in ((1e9, "B"), (1e6, "M"), (1e3, "K")):
        if n >= div:
            return f"{n / div:.1f}".rstrip("0").rstrip(".") + f"{unit} views"
    return f"{n} views"


def _age(ts: float | None) -> str | None:
    if not ts:
        return None
    days = (time.time() - ts) / 86400
    for size, unit in ((365, "year"), (30, "month"), (7, "week"), (1, "day")):
        if days >= size:
            n = int(days // size)
            return f"{n} {unit}{'s' if n > 1 else ''} ago"
    return "today"


def normalize_video(e: dict[str, Any]) -> dict[str, Any]:
    """A YouTube video as a MEH. item (the UI's MediaItem)."""
    duration = int((e.get("duration") or 0) * 1000)
    channel = e.get("channel") or e.get("uploader") or ""
    return {
        "source": "youtube",
        "id": e["id"],
        "type": "video",
        "title": e.get("title") or "",
        "subtitle": " · ".join(x for x in (channel, _views(e.get("view_count")), _age(e.get("timestamp"))) if x),
        "summary": (e.get("description") or "")[:400],
        "poster": None,
        "still": _thumb(e),
        "backdrop": _thumb(e),
        "duration_ms": duration,
        "view_offset_ms": 0,
        "progress": 0,
        "watched": False,
        "channel": channel,
        "channel_id": e.get("channel_id"),
        "verified": bool(e.get("channel_is_verified")),
        "timestamp": e.get("timestamp"),
    }


def watch_url(video_id: str) -> str:
    return f"https://www.youtube.com/watch?v={video_id}"


async def _oembed(ids: list[str]) -> dict[str, str]:
    """Who posted each video, from YouTube's oEmbed (no key, no quota): {video id: channel name}."""
    async def one(c: httpx.AsyncClient, vid: str) -> tuple[str, str]:
        try:
            r = await c.get("https://www.youtube.com/oembed", params={"url": watch_url(vid), "format": "json"})
            return vid, (r.json().get("author_name") or "") if r.status_code == 200 else ""
        except (httpx.HTTPError, ValueError):
            return vid, ""
    async with httpx.AsyncClient(timeout=6, limits=httpx.Limits(max_connections=8)) as c:
        return {vid: name for vid, name in await asyncio.gather(*(one(c, v) for v in ids)) if name}


class YouTube:
    def __init__(self, extract: Extract = _extract, owners: Owners = _oembed):
        self.extract = extract
        self.owners = owners
        self._cache: dict[str, tuple[float, list[dict[str, Any]]]] = {}
        self._owner: dict[str, str] = {}  # video id -> channel name; a video's channel never changes

    async def _with_channels(self, items: list[dict[str, Any]]) -> None:
        """His History comes without channel names (yt-dlp has none for it): look them up."""
        missing = [it for it in items if not it["channel"]]
        if not missing:
            return
        ask = [it["id"] for it in missing if it["id"] not in self._owner]
        if ask:
            self._owner.update(await self.owners(ask))
        for it in missing:
            if name := self._owner.get(it["id"]):
                it["channel"] = name
                it["subtitle"] = " · ".join(x for x in (name, it["subtitle"]) if x)

    async def _list(self, url: str, limit: int) -> list[dict[str, Any]]:
        key = f"{url}|{limit}"
        hit = self._cache.get(key)
        if hit and time.monotonic() - hit[0] < CACHE_S:
            return hit[1]
        data = await self.extract(url, limit)
        items = [normalize_video(e) for e in data.get("entries") or []
                 if e.get("id") and e.get("live_status") not in ("is_live", "is_upcoming")
                 and (e.get("ie_key") in (None, "Youtube") and len(str(e["id"])) == 11)
                 and e.get("title") not in GONE]
        await self._with_channels(items)
        if items:  # an empty list is usually his feeds with stale cookies: ask again next time, not in CACHE_S
            self._cache[key] = (time.monotonic(), items)
        return items

    async def search(self, query: str, limit: int = 20, newest: bool = False) -> list[dict[str, Any]]:
        if newest:  # YouTube's own "sort by upload date" (yt-dlp dropped ytsearchdate)
            return await self._list(f"https://www.youtube.com/results?search_query={quote_plus(query)}&sp=CAI%3D", limit)
        return await self._list(f"ytsearch{limit}:{query}", limit)

    async def channel(self, channel_id: str, limit: int = 30) -> list[dict[str, Any]]:
        return await self._list(f"https://www.youtube.com/channel/{channel_id}/videos", limit)

    async def playlist(self, playlist_id: str, limit: int = 100) -> list[dict[str, Any]]:
        return await self._list(f"https://www.youtube.com/playlist?list={playlist_id}", limit)

    @property
    def signed_in(self) -> bool:
        return cookies() is not None

    async def feed(self, name: str, limit: int = 30) -> list[dict[str, Any]]:
        """James's own YouTube (needs the cookies file): home, subscriptions, later, history."""
        if not self.signed_in:
            raise PermissionError("YouTube isn't signed in")
        return await self._list(FEEDS[name], limit)

    async def for_title(self, title: str, year: int | None, kind: str = "movie") -> list[dict[str, Any]]:
        """Trailers first, then reviews, for a title page's On YouTube row."""
        what = f"{title} {year or ''}".strip()
        trailers, reviews = await asyncio.gather(
            self.search(f"{what} {'official trailer' if kind == 'movie' else 'season trailer'}", 8),
            self.search(f"{what} review", 6), return_exceptions=True)
        out: list[dict[str, Any]] = []
        seen: set[str] = set()
        words = [w for w in title.lower().replace(":", " ").split() if len(w) > 2][:3]
        for group in (trailers, reviews):
            if isinstance(group, BaseException):
                log.warning("YouTube search for %s failed: %s", what, group)
                continue
            for v in group:
                # keep videos that are about this title (its name in theirs), not the search's drift
                if v["id"] in seen or (words and not any(w in v["title"].lower() for w in words)):
                    continue
                seen.add(v["id"])
                out.append(v)
        return out

    async def for_person(self, name: str) -> list[dict[str, Any]]:
        """Interviews and talk-show spots with someone, for their person page: videos with their name
        in the title, longer than a clip and shorter than a film."""
        found = await self.search(f"{name} interview", 24)
        last = name.lower().split()[-1] if name.split() else ""
        return [v for v in found if last and last in v["title"].lower() and 60_000 <= v["duration_ms"] <= 3_600_000][:16]
