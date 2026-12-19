"""Franchises: every film of a series on one screen, in release order.

James, 2026-12-16: "movie collection hubs - all parts of a series gathered together in one
screen, in order of release ... All extras for all of them below ... Related Youtube content ...
A 'franchise playlist' where the next up/last you were watching is selected, already watched are
dimmed."

Which films make a series comes from Radarr: it knows every movie's TMDB collection, the films of
that collection it doesn't have included. Plex's own automatic collections are off on his server,
and they'd only know the films Plex has. Each film Plex has is matched by its TMDB id (the title
index) and shown as Plex has it: watched, part-watched, its extras. A film Plex doesn't have stays
in the line-up as a title key, so Enter shows what Get It would fetch.
"""

import asyncio
import contextlib
import datetime
import logging
import re
import time
from typing import Any

from .plex.client import _img, normalize_extra, normalize_item
from .titles import PlexIndex, TitleKey

log = logging.getLogger(__name__)

COLLECTIONS_TTL_S = 1800


def short_name(title: str) -> str:
    """"TRON Collection" -> "TRON": what the series is called on screen."""
    return re.sub(r"\s+(Collection|Film Series|Saga)$", "", title.strip(), flags=re.I) or title


def _tmdb_image(images: list[dict[str, Any]] | None, kind: str, w: int, h: int) -> str | None:
    for img in images or []:
        if img.get("coverType") == kind and (url := img.get("remoteUrl") or img.get("url")):
            size = "w500" if kind == "poster" else "w1280"
            if "image.tmdb.org" in url:
                url = url.replace("/t/p/original/", f"/t/p/{size}/")
            return _img(url, w, h)
    return None


def _released(film: dict[str, Any], this_year: int) -> bool:
    """A film that exists to watch, or at least has a year: "Untitled Sequel" (year 0) doesn't count."""
    year = int(film.get("year") or 0)
    return 0 < year <= this_year + 2


def pick_next(films: list[dict[str, Any]]) -> tuple[int | None, str]:
    """Which film the playlist starts on, and why. `films`: in order, each with `item` (Plex's,
    or None when Plex doesn't have it) and `last_viewed` (epoch s, 0 if never).

    - one part-watched: the last one he was in ("resume")
    - else the first unwatched one after the last he finished ("next"); a gap earlier on counts
      only once nothing after it is left
    - nothing watched yet: the first ("start"); everything watched: the first again ("again")
    """
    have = [i for i, f in enumerate(films) if f["item"] is not None]
    if not have:
        return None, "none"
    going = [i for i in have if films[i]["item"]["view_offset_ms"] > 0]
    if going:
        return max(going, key=lambda i: films[i]["last_viewed"]), "resume"
    seen = [i for i in have if films[i]["item"]["watched"]]
    if not seen:
        return have[0], "start"
    last = max(seen, key=lambda i: (films[i]["last_viewed"], i))
    unwatched = [i for i in have if not films[i]["item"]["watched"]]
    after = [i for i in unwatched if i > last]
    if after:
        return after[0], "next"
    if unwatched:
        return unwatched[0], "next"
    return have[0], "again"


class Franchises:
    """Radarr's collections, kept for COLLECTIONS_TTL_S, and the franchise page built from them."""

    def __init__(self, radarr: Any, server: Any, index: PlexIndex):
        self.radarr = radarr
        self.server = server
        self.index = index
        self.by_id: dict[str, dict[str, Any]] = {}  # collection tmdb id -> Radarr's collection
        self.by_movie: dict[str, str] = {}  # movie tmdb id -> collection tmdb id
        self.loaded_at = 0.0
        self._lock = asyncio.Lock()

    def invalidate(self) -> None:
        """The library changed: a new film may have joined a series (or started one)."""
        self.loaded_at = 0.0

    async def _ensure(self) -> None:
        async with self._lock:
            if self.loaded_at and time.monotonic() - self.loaded_at < COLLECTIONS_TTL_S:
                return
            collections = await self.radarr.collections()
            by_id, by_movie = {}, {}
            for c in collections:
                cid = str(c.get("tmdbId") or "")
                if not cid:
                    continue
                by_id[cid] = c
                for m in c.get("movies") or []:
                    if m.get("tmdbId"):
                        by_movie[str(m["tmdbId"])] = cid
            self.by_id, self.by_movie, self.loaded_at = by_id, by_movie, time.monotonic()
            log.info("franchises: %d series from Radarr", len(by_id))

    async def for_movie(self, tmdb_id: str) -> dict[str, Any] | None:
        """The series a movie belongs to, for its title page's button: None when it isn't part of
        one with at least two films out."""
        await self._ensure()
        cid = self.by_movie.get(str(tmdb_id))
        c = self.by_id.get(cid or "")
        if not c:
            return None
        this_year = datetime.date.today().year
        films = [m for m in c.get("movies") or [] if _released(m, this_year)]
        if len(films) < 2:
            return None
        return {"id": cid, "title": short_name(c.get("title") or ""), "count": len(films)}

    async def list(self) -> list[dict[str, Any]]:
        """Every series Plex has at least two films of, A to Z: the Movies library's Franchises view."""
        await self._ensure()
        await self.index.ensure()
        this_year = datetime.date.today().year
        out = []
        for cid, c in self.by_id.items():
            films = [m for m in c.get("movies") or [] if _released(m, this_year)]
            have = [m for m in films if f"movie:tmdb:{m['tmdbId']}" in self.index.by_id]
            if len(have) < 2:
                continue
            years = sorted(int(m["year"]) for m in films)
            name = short_name(c.get("title") or "")
            span = str(years[0]) if years[0] == years[-1] else f"{years[0]}–{years[-1]}"
            out.append({
                "source": "reclinarr", "id": cid, "type": "franchise", "title": name,
                "subtitle": f"{len(films)} films · {span}", "summary": c.get("overview") or "", "year": years[0],
                "poster": _tmdb_image(c.get("images"), "poster", 300, 450),
                "still": None, "backdrop": _tmdb_image(c.get("images"), "fanart", 1920, 1080),
                "duration_ms": 0, "view_offset_ms": 0, "progress": 0, "watched": False,
                # the poster's badge: films in the series, and how many of them Plex has
                "child_count": len(films), "leaf_count": len(have),
            })
        return sorted(out, key=lambda x: re.sub(r"^(the|a|an)\s+", "", x["title"].lower()))

    async def page(self, cid: str) -> dict[str, Any] | None:
        await self._ensure()
        c = self.by_id.get(str(cid))
        if not c:
            return None
        this_year = datetime.date.today().year
        films = sorted((m for m in c.get("movies") or [] if _released(m, this_year)),
                       key=lambda m: (int(m.get("year") or 0), m.get("sortTitle") or ""))

        async def plex_meta(m: dict[str, Any]) -> dict[str, Any] | None:
            rk = await self.index.find(TitleKey("movie", "tmdb", str(m["tmdbId"])))
            if not rk:
                return None
            with contextlib.suppress(Exception):
                return await self.server.metadata(rk, includeExtras=1)
            return None

        metas = await asyncio.gather(*(plex_meta(m) for m in films))
        line: list[dict[str, Any]] = []
        for m, meta in zip(films, metas):
            if meta:
                item = normalize_item(meta)
                line.append({"item": item, "last_viewed": int(meta.get("lastViewedAt") or 0),
                             "extras": [normalize_extra(x) for x in ((meta.get("Extras") or {}).get("Metadata") or [])
                                        if x.get("ratingKey")]})
            else:
                line.append({"item": None, "last_viewed": 0, "extras": [], "radarr": m})
        # Same year, Plex's release dates break the tie (Radarr's sortTitle is a guess)
        line.sort(key=lambda f: (int((f["item"] or {}).get("year") or (f.get("radarr") or {}).get("year") or 0),
                                 (f["item"] or {}).get("aired") or "9999"))
        nxt, why = pick_next(line)

        out_films = []
        for f in line:
            if f["item"] is not None:
                out_films.append({**f["item"], "missing": False})
                continue
            m = f["radarr"]
            out_films.append({
                "source": "reclinarr", "id": f"movie:tmdb:{m['tmdbId']}", "type": "movie",
                "title": m.get("title") or "", "subtitle": str(m.get("year") or ""), "summary": m.get("overview") or "",
                "year": m.get("year"), "poster": _tmdb_image(m.get("images"), "poster", 300, 450),
                "still": _tmdb_image(m.get("images"), "fanart", 480, 270), "backdrop": None,
                "duration_ms": int(m.get("runtime") or 0) * 60_000, "view_offset_ms": 0, "progress": 0,
                "watched": False, "missing": True,
            })
        have = [f for f in out_films if not f["missing"]]
        years = [int(f["year"]) for f in out_films if f.get("year")]
        backdrop = _tmdb_image(c.get("images"), "fanart", 1920, 1080)
        if not backdrop and nxt is not None:
            backdrop = out_films[nxt].get("backdrop")
        return {
            "id": str(cid),
            "title": short_name(c.get("title") or ""),
            "summary": c.get("overview") or "",
            "poster": _tmdb_image(c.get("images"), "poster", 300, 450),
            "backdrop": backdrop,
            "years": [min(years), max(years)] if years else None,
            "films": out_films,
            "in_library": len(have),
            "watched": sum(1 for f in have if f["watched"]),
            "next": nxt,
            "next_reason": why,
            "extras": [{"film_id": f["item"]["id"], "film": f["item"]["title"], "items": f["extras"]}
                       for f in line if f["item"] is not None and f["extras"]],
        }
