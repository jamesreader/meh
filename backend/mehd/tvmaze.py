"""TVmaze (api.tvmaze.com): a free TV database, no key. Its episode summaries are sometimes fuller
than Plex's ("Michael accidentally burns his foot on his George Foreman Grill" where Plex says he
"overreacts to an injury"), which helps the voice agent pick the episode a scene is in.

Only the show's TVDB or IMDb id goes out. Kept per show on disk for a week; a stale copy is used
when TVmaze can't be reached.
"""
from __future__ import annotations

import html
import json
import logging
import re
import time
from pathlib import Path
from typing import Any

import httpx

log = logging.getLogger(__name__)

BASE = "https://api.tvmaze.com"
KEEP_S = 7 * 86400


def plain(summary: str | None) -> str:
    return html.unescape(re.sub(r"<[^>]+>", "", summary or "")).strip()


def ids(meta: dict[str, Any]) -> dict[str, str]:
    """A Plex show's outside ids, for TVmaze's lookup: {"thetvdb": ..., "imdb": ...}."""
    out: dict[str, str] = {}
    for g in meta.get("Guid", []) or []:
        scheme, _, value = str(g.get("id", "")).partition("://")
        if scheme == "tvdb":
            out["thetvdb"] = value
        elif scheme == "imdb":
            out["imdb"] = value
    return out


class TVmaze:
    def __init__(self, http: httpx.AsyncClient, cache_dir: Path, base: str = BASE):
        self.http, self.cache_dir, self.base = http, cache_dir, base.rstrip("/")

    async def _get(self, path: str, **params: Any) -> Any:
        r = await self.http.get(f"{self.base}{path}", params=params or None, timeout=15, follow_redirects=True,
                                headers={"User-Agent": "MEH. media center"})
        r.raise_for_status()
        return r.json()

    async def episodes(self, meta: dict[str, Any]) -> list[dict[str, Any]]:
        """A Plex show's episodes as TVmaze has them: [{season, number, name, summary}] (summary
        plain text), or [] when it can't say."""
        known = ids(meta)
        if not known:
            return []
        key = "tvdb-" + known["thetvdb"] if "thetvdb" in known else "imdb-" + known["imdb"]
        path = self.cache_dir / f"{key}.json"
        kept = None
        try:
            kept = json.loads(path.read_text())
            if time.time() - kept["at"] < KEEP_S:
                return kept["episodes"]
        except (OSError, ValueError, KeyError):
            pass
        try:
            show = None
            for scheme, value in sorted(known.items(), key=lambda kv: kv[0] != "thetvdb"):
                try:
                    show = await self._get("/lookup/shows", **{scheme: value})
                    break
                except httpx.HTTPStatusError as e:
                    if e.response.status_code != 404:
                        raise
            if not show:
                return []
            eps = [{"season": e.get("season"), "number": e.get("number"), "name": e.get("name") or "",
                    "summary": plain(e.get("summary"))}
                   for e in await self._get(f"/shows/{show['id']}/episodes")]
        except (httpx.HTTPError, ValueError, KeyError) as e:
            log.info("tvmaze: no episodes for %s (%s)", meta.get("title"), e)
            return kept["episodes"] if kept else []
        self.cache_dir.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps({"at": time.time(), "episodes": eps}))
        return eps


def norm_title(t: str) -> str:
    return re.sub(r"[^a-z0-9]+", " ", re.sub(r"\(\d+\)|part \d+", "", t.lower())).strip()


def summaries(plex_episodes: list[dict[str, Any]], guide: list[dict[str, Any]]) -> dict[str, str]:
    """TVmaze's summary for each Plex episode (by ratingKey), matched by title first (Plex may join
    a double episode into one, so numbers drift), then by season and number."""
    by_title = {norm_title(g["name"]): g for g in guide if g.get("name")}
    titles = {norm_title(str(e.get("title") or "")) for e in plex_episodes}
    # by number only for one no Plex title claims ("Dinner Party" is S4E13 there, S4E9 here)
    by_number = {(g.get("season"), g.get("number")): g for g in guide if norm_title(g.get("name") or "") not in titles}
    out: dict[str, str] = {}
    for e in plex_episodes:
        g = by_title.get(norm_title(str(e.get("title") or ""))) or by_number.get((e.get("parentIndex"), e.get("index")))
        if g and g.get("summary"):
            out[str(e.get("ratingKey"))] = g["summary"]
    return out
