"""Radarr and Sonarr over their v3 APIs: look titles up, add them, and watch them arrive.

Both key on external IDs (Radarr on TMDB, Sonarr on TVDB), which is how MEH. matches what they
have to what Plex has. Prowlarr stays behind them: Reclinarr never searches indexers itself.
"""

from typing import Any

import httpx

# Sonarr's monitor choices for Get It on a show (PLAN: Everything / Latest season / Just new episodes)
TV_MONITOR = {"all": "all", "latest": "latestSeason", "future": "future"}


class ArrError(Exception):
    pass


class Arr:
    """What Radarr and Sonarr share: an API key header, JSON, v3 paths."""

    kind = ""  # "movie" (Radarr) or "show" (Sonarr)
    scheme = ""  # the external id it keys on

    def __init__(self, http: httpx.AsyncClient, base_url: str, api_key: str):
        self.http = http
        self.base_url = base_url.rstrip("/")
        self.api_key = api_key

    async def _req(self, method: str, path: str, **kw: Any) -> Any:
        r = await self.http.request(method, f"{self.base_url}/api/v3{path}", headers={"X-Api-Key": self.api_key}, **kw)
        if r.status_code >= 400:
            raise ArrError(f"{type(self).__name__} {method} {path}: {r.status_code} {r.text[:200]}")
        return r.json() if r.content else None

    async def profiles(self) -> list[dict[str, Any]]:
        return [{"id": p["id"], "name": p["name"], "upgrades": bool(p.get("upgradeAllowed"))}
                for p in await self._req("GET", "/qualityprofile")]

    async def command(self, name: str, **body: Any) -> dict[str, Any]:
        """Start one of Radarr/Sonarr's commands (MoviesSearch, ...): it runs on their side."""
        return await self._req("POST", "/command", json={"name": name, **body})

    async def root_folders(self) -> list[dict[str, Any]]:
        return [{"id": f["id"], "path": f["path"], "free_bytes": f.get("freeSpace")}
                for f in await self._req("GET", "/rootfolder")]

    async def queue(self) -> list[dict[str, Any]]:
        """What's downloading, one entry per title: progress 0-1 and an ETA from the download client.
        `stuck`: the downloads that finished but Radarr/Sonarr won't file (the wrong movie, say);
        they sit in the queue at 100 % until someone does something."""
        include = "includeMovie" if self.kind == "movie" else "includeSeries"
        page = await self._req("GET", "/queue", params={include: "true", "pageSize": 200})
        out: dict[int, dict[str, Any]] = {}
        for r in page.get("records", []):
            item_id = r.get("movieId") if self.kind == "movie" else r.get("seriesId")
            if item_id is None:
                continue
            q = out.setdefault(item_id, {"id": item_id, "size": 0, "left": 0, "eta": None, "status": r.get("status"),
                                         "stuck": [], "moving": 0})
            q["size"] += r.get("size") or 0
            q["left"] += r.get("sizeleft") or 0
            if _stuck(r):
                q["stuck"].append({"queue_id": r["id"], "download": r.get("downloadId") or r["id"], "release": r.get("title") or "",
                                   "episode": r.get("episodeId")})
            else:
                q["moving"] += 1
            eta = r.get("estimatedCompletionTime")
            if eta and (q["eta"] is None or eta > q["eta"]):
                q["eta"] = eta
        for q in out.values():
            q["progress"] = round(1 - q["left"] / q["size"], 3) if q["size"] else 0.0
        return list(out.values())

    async def _search(self, item_id: int, stuck: list[dict[str, Any]]) -> None:
        raise NotImplementedError

    async def try_another(self, item_id: int, stuck: list[dict[str, Any]]) -> None:
        """Throw away downloads it won't file, never take those releases again, and look for others."""
        for queue_id in {s["download"]: s["queue_id"] for s in stuck}.values():  # a season pack is one download
            await self._req("DELETE", f"/queue/{queue_id}", params={"removeFromClient": "true", "blocklist": "true",
                                                                    "skipRedownload": "true"})
        await self._search(item_id, stuck)


def _stuck(r: dict[str, Any]) -> bool:
    """Downloaded, and waiting for a person: Radarr/Sonarr can't or won't import it."""
    state = r.get("trackedDownloadState")
    return state == "importBlocked" or (state == "importPending" and r.get("trackedDownloadStatus") in ("warning", "error"))


class Radarr(Arr):
    kind, scheme = "movie", "tmdb"

    async def _search(self, item_id: int, stuck: list[dict[str, Any]]) -> None:
        await self.command("MoviesSearch", movieIds=[item_id])

    async def lookup(self, term: str) -> list[dict[str, Any]]:
        return await self._req("GET", "/movie/lookup", params={"term": term})

    async def have(self, tmdb_id: str) -> dict[str, Any] | None:
        """Radarr's own record of the movie (its file and that file's quality), if it has it."""
        have = await self._req("GET", "/movie", params={"tmdbId": tmdb_id})
        return have[0] if have else None

    async def by_id(self, tmdb_id: str) -> dict[str, Any] | None:
        """Radarr's own record if it has the movie, else what TMDB says about it."""
        if have := await self.have(tmdb_id):
            return have
        try:
            return await self._req("GET", "/movie/lookup/tmdb", params={"tmdbId": tmdb_id})
        except ArrError:
            return None

    async def library(self) -> list[dict[str, Any]]:
        """Every movie Radarr has: for Match check, what each folder really is."""
        return await self._req("GET", "/movie")

    async def add(self, found: dict[str, Any], profile_id: int, root: str) -> dict[str, Any]:
        body = {**found, "qualityProfileId": profile_id, "rootFolderPath": root, "monitored": True,
                "minimumAvailability": "released", "addOptions": {"searchForMovie": True}}
        body.pop("id", None)
        return await self._req("POST", "/movie", json=body)

    async def update(self, movie: dict[str, Any]) -> dict[str, Any]:
        """Save Radarr's record of a movie (all of it, as `have` gave it, with the changes)."""
        return await self._req("PUT", f"/movie/{movie['id']}", json=movie)

    async def collections(self) -> list[dict[str, Any]]:
        """Every TMDB collection (film series) Radarr knows of, each with all its films."""
        return await self._req("GET", "/collection") or []

    async def remove(self, item_id: int) -> None:
        """Undo a Get It: out of Radarr again, nothing on disk touched."""
        await self._req("DELETE", f"/movie/{item_id}", params={"deleteFiles": "false", "addImportExclusion": "false"})


class Sonarr(Arr):
    kind, scheme = "show", "tvdb"

    async def _search(self, item_id: int, stuck: list[dict[str, Any]]) -> None:
        if episodes := sorted({s["episode"] for s in stuck if s["episode"]}):
            await self.command("EpisodeSearch", episodeIds=episodes)
        else:
            await self.command("SeriesSearch", seriesId=item_id)

    async def lookup(self, term: str) -> list[dict[str, Any]]:
        return await self._req("GET", "/series/lookup", params={"term": term})

    async def library(self) -> list[dict[str, Any]]:
        """Every series Sonarr has."""
        return await self._req("GET", "/series")

    async def have(self, tvdb_id: str) -> dict[str, Any] | None:
        """Sonarr's own record of the series, if it has it."""
        have = await self._req("GET", "/series", params={"tvdbId": tvdb_id})
        return have[0] if have else None

    async def episodes(self, series_id: int) -> list[dict[str, Any]]:
        return await self._req("GET", "/episode", params={"seriesId": series_id})

    async def by_id(self, tvdb_id: str) -> dict[str, Any] | None:
        have = await self._req("GET", "/series", params={"tvdbId": tvdb_id})
        if have:
            return have[0]
        found = await self._req("GET", "/series/lookup", params={"term": f"tvdb:{tvdb_id}"})
        return found[0] if found else None

    async def add(self, found: dict[str, Any], profile_id: int, root: str, monitor: str = "all") -> dict[str, Any]:
        body = {**found, "qualityProfileId": profile_id, "rootFolderPath": root, "monitored": True,
                "seasonFolder": True,
                "addOptions": {"monitor": TV_MONITOR.get(monitor, "all"), "searchForMissingEpisodes": monitor != "future",
                               "searchForCutoffUnmetEpisodes": False}}
        body.pop("id", None)
        return await self._req("POST", "/series", json=body)

    async def remove(self, item_id: int) -> None:
        await self._req("DELETE", f"/series/{item_id}", params={"deleteFiles": "false", "addImportListExclusion": "false"})
