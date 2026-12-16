"""One title, whatever the source: keys made of external IDs, and the Plex side of the lookup.

A title is keyed `movie:tmdb:<id>` or `show:tvdb:<id>` (PLAN, "The title page"). Plex items carry
those IDs as `Guid` entries (tmdb://, tvdb://, imdb://), and Radarr and Sonarr key on TMDB and
TVDB, so the same key finds a title in every source without trusting names.
"""

import asyncio
import logging
import re
import time
from dataclasses import dataclass
from typing import Any

log = logging.getLogger(__name__)

INDEX_TTL_S = 600  # the library changes slowly; arrivals refresh it themselves


@dataclass(frozen=True)
class TitleKey:
    kind: str  # "movie" or "show"
    scheme: str  # "tmdb", "tvdb" or "imdb"
    id: str

    def __str__(self) -> str:
        return f"{self.kind}:{self.scheme}:{self.id}"

    @classmethod
    def parse(cls, text: str) -> "TitleKey":
        m = re.fullmatch(r"(movie|show):(tmdb|tvdb|imdb):([A-Za-z0-9]+)", text)
        if not m:
            raise ValueError(f"not a title key: {text!r}")
        return cls(*m.groups())


def guids(meta: dict[str, Any]) -> dict[str, str]:
    """A Plex item's external IDs: {"tmdb": "603", "imdb": "tt0133093", ...}."""
    out: dict[str, str] = {}
    for g in meta.get("Guid") or []:
        if m := re.fullmatch(r"(tmdb|tvdb|imdb)://(.+)", str(g.get("id", ""))):
            out.setdefault(m[1], m[2])
    return out


def key_for(meta: dict[str, Any]) -> TitleKey | None:
    """The title key for a Plex movie or show (movies by TMDB, shows by TVDB, IMDb as a fallback)."""
    kind = meta.get("type")
    ids = guids(meta)
    if kind == "movie":
        for scheme in ("tmdb", "imdb"):
            if scheme in ids:
                return TitleKey("movie", scheme, ids[scheme])
    elif kind == "show":
        for scheme in ("tvdb", "tmdb", "imdb"):
            if scheme in ids:
                return TitleKey("show", scheme, ids[scheme])
    return None


class PlexIndex:
    """Which external IDs the Plex library has, and under which rating key. Built from one
    `includeGuids` listing per movie and show library (about a second for 2,000 movies) and
    kept for INDEX_TTL_S."""

    def __init__(self, server: Any):
        self.server = server
        self.by_id: dict[str, str] = {}  # "movie:tmdb:603" -> rating key
        self.titles: list[dict[str, Any]] = []  # every movie and show: id, kind, title, year (voice matches names here)
        self.built_at = 0.0
        self._lock = asyncio.Lock()

    async def refresh(self) -> None:
        by_id: dict[str, str] = {}
        titles: list[dict[str, Any]] = []
        for section in await self.server.sections():
            kind = section.get("type")
            if kind not in ("movie", "show"):
                continue
            for meta in await self.server.section_guids(section["id"]):
                rk = str(meta.get("ratingKey"))
                for scheme, value in guids(meta).items():
                    by_id.setdefault(f"{kind}:{scheme}:{value}", rk)
                titles.append({"id": rk, "kind": kind, "title": meta.get("title") or "", "year": meta.get("year"),
                               "added": meta.get("addedAt") or 0})
        self.by_id = by_id
        self.titles = titles
        self.built_at = time.monotonic()
        log.info("Plex index: %d external ids", len(by_id))

    async def ensure(self) -> None:
        async with self._lock:
            if not self.built_at or time.monotonic() - self.built_at > INDEX_TTL_S:
                await self.refresh()

    async def find(self, key: TitleKey, fresh: bool = False) -> str | None:
        """The Plex rating key for this title, or None if the library doesn't have it."""
        if fresh:
            async with self._lock:
                await self.refresh()
        else:
            await self.ensure()
        return self.by_id.get(str(key))
