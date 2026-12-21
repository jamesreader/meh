"""Thin async Plex client: plex.tv PIN linking, server discovery, library reads, playback reporting.

Plex's API is plain HTTP + JSON (send Accept: application/json). We keep this small and
explicit rather than pulling in python-plexapi (sync, heavy). The token never leaves the
daemon: the UI gets normalized items and image URLs that point back at our own proxy.
"""

import asyncio
import contextlib
from dataclasses import dataclass, field
from pathlib import PurePath
from typing import Any
from urllib.parse import parse_qsl, quote, unquote, urlencode, urlsplit, urlunsplit

import httpx

from .. import __version__
from ..titles import key_for

PLEX_TV = "https://plex.tv"
DISCOVER = "https://discover.provider.plex.tv"
LIBRARY_ID = "com.plexapp.plugins.library"
CAST_SHOWN = 100  # everyone, near enough (Superman's Metamorpho is 57th of 92)


@dataclass(frozen=True)
class ClientIdentity:
    client_id: str
    device_name: str
    product: str = "MEH"
    version: str = __version__
    platform: str = "Linux"

    def headers(self, token: str | None = None) -> dict[str, str]:
        h = {
            "Accept": "application/json",
            "X-Plex-Product": self.product,
            "X-Plex-Version": self.version,
            "X-Plex-Client-Identifier": self.client_id,
            "X-Plex-Platform": self.platform,
            "X-Plex-Device": self.platform,
            "X-Plex-Device-Name": self.device_name,
        }
        if token:
            h["X-Plex-Token"] = token
        return h


class PinExpired(Exception):
    pass


@dataclass(frozen=True)
class Pin:
    id: int
    code: str
    expires_at: str | None


@dataclass(frozen=True)
class Connection:
    uri: str
    local: bool
    relay: bool


@dataclass(frozen=True)
class ServerResource:
    name: str
    client_identifier: str
    access_token: str
    owned: bool
    connections: tuple[Connection, ...] = field(default_factory=tuple)

    def ordered_connections(self) -> list[Connection]:
        """Local direct first, then remote direct, then Plex relay (slow, bandwidth-capped)."""
        return sorted(self.connections, key=lambda c: (c.relay, not c.local))


class PlexAccount:
    """plex.tv side: PIN linking (the plex.tv/link code flow) and server discovery."""

    def __init__(self, http: httpx.AsyncClient, identity: ClientIdentity):
        self.http = http
        self.identity = identity

    async def create_pin(self) -> Pin:
        r = await self.http.post(
            f"{PLEX_TV}/api/v2/pins", data={"strong": "false"}, headers=self.identity.headers()
        )
        r.raise_for_status()
        d = r.json()
        return Pin(id=int(d["id"]), code=str(d["code"]), expires_at=d.get("expiresAt"))

    async def check_pin(self, pin_id: int) -> str | None:
        """Returns the auth token once the user has entered the code at plex.tv/link."""
        r = await self.http.get(f"{PLEX_TV}/api/v2/pins/{pin_id}", headers=self.identity.headers())
        if r.status_code == 404:  # plex.tv forgets a pin once it expires (15 min for 4-character codes)
            raise PinExpired(pin_id)
        r.raise_for_status()
        return r.json().get("authToken") or None

    async def servers(self, token: str) -> list[ServerResource]:
        r = await self.http.get(
            f"{PLEX_TV}/api/v2/resources",
            params={"includeHttps": "1", "includeRelay": "1"},
            headers=self.identity.headers(token),
        )
        r.raise_for_status()
        out = []
        for dev in r.json():
            if "server" not in (dev.get("provides") or "").split(","):
                continue
            conns = tuple(
                Connection(uri=c["uri"], local=bool(c.get("local")), relay=bool(c.get("relay")))
                for c in dev.get("connections") or []
            )
            out.append(
                ServerResource(
                    name=dev.get("name", "?"),
                    client_identifier=dev.get("clientIdentifier", ""),
                    access_token=dev.get("accessToken") or token,
                    owned=bool(dev.get("owned")),
                    connections=conns,
                )
            )
        return out

    async def person_bio(self, token: str, tag_key: str) -> dict[str, Any] | None:
        """Biography from Plex's Discover service (what Plex's own apps show on a person page)."""
        r = await self.http.get(f"{DISCOVER}/library/people/{quote(tag_key)}", headers=self.identity.headers(token))
        if r.status_code != 200:
            return None
        m = next(iter(r.json().get("MediaContainer", {}).get("Metadata") or []), None)
        if not m:
            return None
        return {
            "bio": (m.get("summary") or "").replace("\xa0", " ").strip() or None,
            "born": m.get("bornAt"),
            "birthplace": m.get("birthPlace"),
            "died": m.get("diedAt"),
            "known_for": m.get("knownFor"),
        }

    async def pick_connection(self, server: ServerResource, timeout: float = 3.0) -> str | None:
        """First connection whose /identity answers, in preference order."""
        for conn in server.ordered_connections():
            try:
                r = await self.http.get(
                    f"{conn.uri}/identity",
                    headers=self.identity.headers(server.access_token),
                    timeout=timeout,
                )
                if r.status_code == 200:
                    return conn.uri
            except httpx.HTTPError:
                continue
        return None


class PlexServer:
    """One Plex Media Server: library reads, image proxying, playback reporting."""

    def __init__(self, http: httpx.AsyncClient, base_url: str, token: str, identity: ClientIdentity):
        self.http = http
        self.base_url = base_url.rstrip("/")
        self.token = token
        self.identity = identity
        self.hub_keys: dict[str, str] = {}  # Home row id -> the Plex hub it pages through

    async def _get(self, path: str, **params: Any) -> dict[str, Any]:
        r = await self.http.get(
            f"{self.base_url}{path}", params=params, headers=self.identity.headers(self.token)
        )
        r.raise_for_status()
        if not r.content:
            return {}
        try:
            return r.json().get("MediaContainer", {})
        except ValueError:  # a few endpoints (timeline, scrobble) may answer with XML or nothing
            return {}

    async def _put(self, path: str, **params: Any) -> None:
        r = await self.http.put(
            f"{self.base_url}{path}", params=params, headers=self.identity.headers(self.token)
        )
        r.raise_for_status()

    async def identity_info(self) -> dict[str, Any]:
        return await self._get("/identity")

    async def home_hubs(self, count: int = 20) -> list[dict[str, Any]]:
        mc = await self._get("/hubs", count=count, includeLibraryPlaylists=0)
        raw = [h for h in mc.get("Hub", []) if h.get("Metadata")]
        self.hub_keys.update({h.get("hubIdentifier") or h["key"]: h["key"] for h in raw if str(h.get("key", "")).startswith("/hubs/")})
        rows = organize_home([normalize_hub(h) for h in raw])
        if count >= 20 and any(r.get("more") for r in rows if r["id"] in KEPT_WHOLE):
            whole = {r["id"]: r for r in await self._continue_rows()}
            rows = [whole.get(r["id"], r) if r["id"] in KEPT_WHOLE else r for r in rows]
        return rows

    async def _continue_rows(self) -> list[dict[str, Any]]:
        """Continue Watching and On Deck in full. MEH. splits Plex's two lists its own way
        (organize_home), so they can't be paged; they're short (tens, not thousands)."""
        async def fetch(hid: str, path: str) -> dict[str, Any] | None:
            with contextlib.suppress(httpx.HTTPError):
                mc = await self._get(path, **{"X-Plex-Container-Start": 0, "X-Plex-Container-Size": HOME_ROW_MAX})
                return {"id": hid, "title": "", "items": [normalize_item(m) for m in mc.get("Metadata", [])]}
            return None
        hubs = await asyncio.gather(fetch("home.continue", "/hubs/home/continueWatching"), fetch("home.ondeck", "/hubs/home/onDeck"))
        return [{**r, "more": False} for r in organize_home([h for h in hubs if h])]

    async def home_row(self, row_id: str, start: int, size: int) -> dict[str, Any] | None:
        """More of a Home row, for when focus nears its end. None: not a row we page."""
        if row_id in KEPT_WHOLE:
            row = next((r for r in await self._continue_rows() if r["id"] == row_id), {"items": []})
            return {"items": row["items"][start:start + size], "more": False}
        if row_id not in self.hub_keys:
            await self.home_hubs(count=1)  # e.g. mehd restarted since Home loaded
        key = self.hub_keys.get(row_id)
        if not key:
            return None
        path, _, query = key.partition("?")
        mc = await self._get(path, **dict(parse_qsl(query)), **{"X-Plex-Container-Start": start, "X-Plex-Container-Size": size})
        items = [normalize_item(m) for m in mc.get("Metadata", [])]
        total = int(mc.get("totalSize") or 0)
        return {"items": [it for it in items if it["type"] in VIDEO_TYPES],
                "more": bool(items) and (start + len(items) < total if total else len(items) == size)}

    async def sections(self) -> list[dict[str, Any]]:
        """Video libraries only (movies and shows): music and photos aren't MEH.'s job."""
        mc = await self._get("/library/sections")
        return [
            {"id": str(d["key"]), "title": d.get("title", ""), "type": d.get("type", "")}
            for d in mc.get("Directory", [])
            if d.get("type") in ("movie", "show")
        ]

    async def section_guids(self, section_id: str) -> list[dict[str, Any]]:
        """Every item of a library with its external IDs (Guid), for the title index."""
        mc = await self._get(f"/library/sections/{quote(str(section_id))}/all", includeGuids=1)
        return mc.get("Metadata", [])

    async def stream_text(self, key: str) -> str:
        """A subtitle file beside a movie, as Plex lists it (Stream key /library/streams/N). One
        built into the file isn't served (501)."""
        r = await self.http.get(f"{self.base_url}{key}", headers=self.identity.headers(self.token), timeout=30)
        r.raise_for_status()
        return r.content.decode("utf-8-sig", errors="replace")

    async def refresh_item(self, rating_key: str) -> None:
        """Ask Plex to look at one item's files again (one an upgrade just replaced)."""
        r = await self.http.put(f"{self.base_url}/library/metadata/{quote(str(rating_key))}/refresh",
                                headers=self.identity.headers(self.token))
        r.raise_for_status()

    async def refresh_section(self, section_id: str) -> None:
        """Ask Plex to scan a library now (an import just landed in it)."""
        r = await self.http.get(f"{self.base_url}/library/sections/{quote(str(section_id))}/refresh",
                                headers=self.identity.headers(self.token))
        r.raise_for_status()

    async def section_items(self, section_id: str, start: int = 0, size: int = 60, sort: str = "titleSort",
                            desc: bool = False, unwatched: bool = False,
                            group: str | None = None, value: str | None = None) -> dict[str, Any]:
        """A page of a library, sorted and filtered like Plex's own library view. `group`/`value`
        narrows to one group (genre=185, decade=2020, contentRating=16+), as section_groups names them."""
        params: dict[str, Any] = {"sort": f"{sort}:desc" if desc else sort,
                                  "X-Plex-Container-Start": start, "X-Plex-Container-Size": size}
        if unwatched:
            params["unwatched"] = 1
        if group and value is not None:
            params[group] = value
        mc = await self._get(f"/library/sections/{quote(section_id)}/all", **params)
        return {
            "total": int(mc.get("totalSize", mc.get("size", 0))),
            "items": [normalize_item(m) for m in mc.get("Metadata", [])],
        }

    async def section_sorts(self, section_id: str) -> list[dict[str, str]]:
        """The library's sort orders, as Plex offers them (Title, Date Added, Release Date...).
        Random is left out: it reshuffles on every page."""
        mc = await self._get(f"/library/sections/{quote(section_id)}/sorts")
        return [{"key": d["key"], "title": d.get("title") or d["key"]}
                for d in mc.get("Directory", []) if d.get("key") and d["key"] != "random"]

    async def section_letters(self, section_id: str, unwatched: bool = False) -> list[dict[str, Any]]:
        """How many titles start with each character, in title order: the A-Z jump bar's offsets."""
        params = {"unwatched": 1} if unwatched else {}
        mc = await self._get(f"/library/sections/{quote(section_id)}/firstCharacter", **params)
        return [{"key": unquote(str(d["key"])), "title": d.get("title") or unquote(str(d["key"])),
                 "count": int(d.get("size", 0))}
                for d in mc.get("Directory", []) if d.get("key") is not None and int(d.get("size", 0)) > 0]

    async def section_groups(self, section_id: str, attr: str) -> list[dict[str, str]]:
        """The values of one attribute in a library (every genre, decade, rating...), each a group.
        Plex hands some keys over URL-encoded ("16%2B"); decoded here so they go back as one value."""
        mc = await self._get(f"/library/sections/{quote(section_id)}/{quote(attr)}")
        return [{"id": unquote(str(d["key"])), "title": d.get("title") or unquote(str(d["key"]))}
                for d in mc.get("Directory", []) if d.get("key") is not None]

    async def metadata(self, rating_key: str, **extra: Any) -> dict[str, Any] | None:
        mc = await self._get(f"/library/metadata/{quote(rating_key)}", includeMarkers=1, **extra)
        items = mc.get("Metadata", [])
        return items[0] if items else None

    async def detail(self, rating_key: str) -> dict[str, Any] | None:
        """Everything the title page shows: metadata, media facts, tracks, and a show's next episode."""
        # checkFiles: describe the file that's there (after an upgrade, the new one)
        meta = await self.metadata(rating_key, includeOnDeck=1, includeExtras=1, includeGuids=1, checkFiles=1)
        if not meta:
            return None
        d = normalize_detail(meta)
        key = key_for(meta)
        d["key"] = str(key) if key else None  # the title's external-id key (movie:tmdb:603)
        if d["type"] == "show" and not d["on_deck"]:
            # Plex has no next episode for a show you've seen all of: Play starts it over, as Plex's does
            with contextlib.suppress(httpx.HTTPError):
                mc = await self._get(f"/library/metadata/{quote(rating_key)}/allLeaves",
                                     **{"X-Plex-Container-Start": 0, "X-Plex-Container-Size": 1})
                first = mc.get("Metadata") or []
                d["on_deck"] = normalize_item(first[0]) if first else None
        return d

    async def artwork(self, rating_key: str, kind: str) -> list[dict[str, Any]]:
        """The posters (kind "poster") or backgrounds ("art") Plex's agents offer for a title."""
        mc = await self._get(f"/library/metadata/{quote(rating_key)}/{ART_KINDS[kind]}")
        return [a for m in mc.get("Metadata", []) if (a := normalize_artwork(m, kind))]

    async def set_artwork(self, rating_key: str, kind: str, art_id: str) -> None:
        await self._put(f"/library/metadata/{quote(rating_key)}/{kind}", url=art_id)

    async def matches(self, rating_key: str, title: str = "", year: int | None = None) -> dict[str, Any] | None:
        """What Plex's agent finds for a title, best guesses first. None if it isn't a movie or show."""
        meta = await self.metadata(rating_key)
        if not meta or meta.get("type") not in ("movie", "show"):
            return None
        sections = (await self._get("/library/sections")).get("Directory", [])
        agent = next((d.get("agent") for d in sections if str(d.get("key")) == str(meta.get("librarySectionID"))), None)
        params: dict[str, Any] = {"manual": 1, "title": title or meta.get("title", "")}
        if agent:
            params["agent"] = agent
        if year:
            params["year"] = year
        mc = await self._get(f"/library/metadata/{quote(rating_key)}/matches", **params)
        current = meta.get("guid")
        found = [normalize_match(m, current) for m in mc.get("SearchResult", []) if m.get("guid")]
        return {"current": current, "items": rank_matches(found, params["title"], year)}

    async def fix_match(self, rating_key: str, guid: str, name: str, year: int | None,
                        wait: float = 10.0, every: float = 0.5) -> bool:
        """Rematch, then wait (a little) for Plex to switch over. True once it reports the new guid."""
        params: dict[str, Any] = {"guid": guid, "name": name}
        if year:
            params["year"] = year
        await self._put(f"/library/metadata/{quote(rating_key)}/match", **params)
        for _ in range(max(1, int(wait / every))):
            meta = await self.metadata(rating_key)
            if meta and meta.get("guid") == guid:
                return True
            await asyncio.sleep(every)
        return False

    async def all_leaves(self, show_key: str) -> list[dict[str, Any]]:
        """Every episode of a show in order, raw (parentIndex, index, viewCount, viewOffset...)."""
        mc = await self._get(f"/library/metadata/{quote(show_key)}/allLeaves")
        return list(mc.get("Metadata") or [])

    async def next_episode(self, meta: dict[str, Any]) -> dict[str, Any] | None:
        """The episode after this one in the show's order, across seasons (None after the last)."""
        return (await self.episodes_beside(meta))[1]

    async def episodes_beside(self, meta: dict[str, Any]) -> tuple[dict[str, Any] | None, dict[str, Any] | None]:
        """The episodes before and after this one in the show's order, across seasons."""
        show = meta.get("grandparentRatingKey")
        if meta.get("type") != "episode" or not show:
            return None, None
        mc = await self._get(f"/library/metadata/{quote(str(show))}/allLeaves")
        eps = mc.get("Metadata", [])
        keys = [str(e.get("ratingKey")) for e in eps]
        here = str(meta.get("ratingKey"))
        if here not in keys:
            return None, None
        i = keys.index(here)
        return (normalize_item(eps[i - 1]) if i > 0 else None,
                normalize_item(eps[i + 1]) if i + 1 < len(eps) else None)

    async def children(self, rating_key: str) -> list[dict[str, Any]]:
        mc = await self._get(f"/library/metadata/{quote(rating_key)}/children")
        return [normalize_item(m) for m in mc.get("Metadata", [])]

    async def related(self, rating_key: str) -> list[dict[str, Any]]:
        """Plex's "More like this" hubs for a title (similar titles, more from the director...)."""
        mc = await self._get(f"/library/metadata/{quote(rating_key)}/related", count=20)
        return [normalize_hub(h) for h in mc.get("Hub", []) if h.get("Metadata")]

    async def person(self, person_id: str) -> dict[str, Any] | None:
        """A cast member as the library knows them: name, photo, and Plex's global id (tagKey)."""
        mc = await self._get(f"/library/people/{quote(person_id)}")
        d = next(iter(mc.get("Directory") or []), None)
        if not d:
            return None
        thumb = d.get("thumb")
        return {
            "id": person_id,
            "name": d.get("tag", ""),
            "tag_key": d.get("tagKey"),
            "photo": _img(thumb, 600, 600) if thumb and is_allowed_image_path(thumb) else None,
        }

    async def person_items(self, person_id: str) -> list[dict[str, Any]]:
        """Everything in the library with this person, movies and shows, newest first."""
        mc = await self._get(f"/library/people/{quote(person_id)}/media")
        items = [normalize_item(m) for m in mc.get("Metadata", []) if m.get("type") in VIDEO_TYPES]
        return sorted(items, key=lambda i: i.get("year") or 0, reverse=True)

    async def search(self, query: str, limit: int = 12, section: str | None = None) -> dict[str, Any]:
        """Movies, shows and episodes as rows, plus the people whose names match (each a person page).
        Music and photos are left out: not MEH.'s job. `section`: only what's in that library (a
        library's own Search, 2026-12-19). Plex's search ignores its sectionId, so the results are
        filtered here, by the library each one is in."""
        mc = await self._get("/hubs/search", query=query, limit=limit)
        hubs, people, seen = [], [], set()
        for h in mc.get("Hub", []):
            kind = h.get("type") or h.get("hubIdentifier")
            found = h.get("Metadata") or []
            if section is not None:
                found = [m for m in found if str(m.get("librarySectionID")) == str(section)]
            if kind in ("movie", "show", "episode") and found:
                hubs.append(normalize_hub({**h, "Metadata": found}))
            elif kind in ("actor", "director"):
                for d in h.get("Directory", []):
                    if d.get("tag") and d.get("id") is not None and d["id"] not in seen:
                        seen.add(d["id"])
                        people.append(normalize_person(d))
        order = {"movie": 0, "show": 1, "episode": 2}
        hubs.sort(key=lambda hub: order.get(hub["id"], 3))
        return {"hubs": hubs, "people": people}

    async def image(self, path: str, width: int, height: int) -> httpx.Response:
        """Server-side scaled artwork; the caller streams it to the UI."""
        r = await self.http.get(
            f"{self.base_url}/photo/:/transcode",
            params={"width": width, "height": height, "minSize": 1, "upscale": 1, "url": path},
            headers=self.identity.headers(self.token),
        )
        r.raise_for_status()
        return r

    async def preview_thumb(self, part_id: int, at_ms: int) -> httpx.Response | None:
        """The video preview thumbnail nearest `at_ms`, from the index Plex generates per file
        ("Generate video preview thumbnails"). None when this file has none."""
        r = await self.http.get(f"{self.base_url}/library/parts/{int(part_id)}/indexes/sd/{int(at_ms)}",
                                headers=self.identity.headers(self.token))
        if r.status_code == 404:
            return None
        r.raise_for_status()
        return r

    async def read_part(self, part_key: str, start: int, length: int) -> httpx.Response:
        """`length` bytes of a media file, all at once: Plex hangs up on a reader that's slower than
        it likes for 10 s or so."""
        return await self.http.get(f"{self.base_url}{part_key}", timeout=60, headers={
            **self.identity.headers(self.token), "Range": f"bytes={start}-{start + length - 1}"})

    def part_url(self, part_key: str) -> str:
        """Direct-play URL for mpv. Contains the token: hand it only to the local player."""
        if part_key.startswith(("http://", "https://")):  # e.g. a Plex-hosted trailer: already a full URL
            return part_key
        sep = "&" if "?" in part_key else "?"
        return f"{self.base_url}{part_key}{sep}X-Plex-Token={quote(self.token)}"

    def transcode_url(self, rating_key: str, session: str, offset_s: float = 0, max_kbps: int = 20000,
                      resolution: str = "1920x1080") -> str:
        """HLS from Plex's transcoder, for a file mpv can't play directly. Video is converted
        (to H.264 at most `resolution`), audio copied where it can be. Token inside: player only.
        Plex's child playlists and segments are tied to `session`, not the token."""
        params = {
            "path": f"/library/metadata/{rating_key}", "mediaIndex": 0, "partIndex": 0, "protocol": "hls",
            "fastSeek": 1, "directPlay": 0, "directStream": 1, "directStreamAudio": 1, "videoQuality": 100,
            "maxVideoBitrate": max_kbps, "videoResolution": resolution, "subtitles": "none",
            "offset": int(offset_s), "session": session, "X-Plex-Session-Identifier": session,
            "X-Plex-Client-Identifier": self.identity.client_id, "X-Plex-Product": self.identity.product,
            # Plex picks its conversion profile by platform: Chrome's is the plain H.264/AAC one
            "X-Plex-Platform": "Chrome", "X-Plex-Device": self.identity.platform, "X-Plex-Token": self.token,
        }
        return f"{self.base_url}/video/:/transcode/universal/start.m3u8?{urlencode(params)}"

    async def stop_transcode(self, session: str) -> None:
        await self.http.get(f"{self.base_url}/video/:/transcode/universal/stop", params={"session": session},
                            headers=self.identity.headers(self.token))

    def stream_url(self, stream_key: str) -> str:
        """URL of a sidecar subtitle (e.g. a Bazarr .srt) for mpv's sub-add. Token inside: player only."""
        return f"{self.base_url}{stream_key}?X-Plex-Token={quote(self.token)}"

    async def select_streams(self, part_id: int | str, *, audio: int | None = None,
                             subtitle: int | None = None) -> None:
        """Remember a track choice in Plex (subtitle 0 = none), so every Plex app picks it next time."""
        params: dict[str, Any] = {"allParts": 1}
        if audio is not None:
            params["audioStreamID"] = audio
        if subtitle is not None:
            params["subtitleStreamID"] = subtitle
        r = await self.http.put(
            f"{self.base_url}/library/parts/{quote(str(part_id))}",
            params=params,
            headers=self.identity.headers(self.token),
        )
        r.raise_for_status()

    async def set_watched(self, rating_key: str, watched: bool) -> None:
        await self._get("/:/scrobble" if watched else "/:/unscrobble", key=rating_key, identifier=LIBRARY_ID)

    async def report_timeline(self, rating_key: str, state: str, time_ms: int, duration_ms: int) -> None:
        await self._get(
            "/:/timeline",
            ratingKey=rating_key,
            key=f"/library/metadata/{rating_key}",
            state=state,
            time=time_ms,
            duration=duration_ms,
            identifier=LIBRARY_ID,
        )

    async def scrobble(self, rating_key: str) -> None:
        await self._get("/:/scrobble", key=rating_key, identifier=LIBRARY_ID)


async def poll_pin(account: PlexAccount, pin: Pin, interval: float = 2.0, attempts: int = 450) -> str | None:
    """Poll until linked (default ~15 min, the pin's lifetime). Returns the token or None."""
    for _ in range(attempts):
        try:
            token = await account.check_pin(pin.id)
        except PinExpired:
            return None
        if token:
            return token
        await asyncio.sleep(interval)
    return None


# ---- normalization: Plex metadata -> what the UI renders ------------------------------------

VIDEO_TYPES = ("movie", "show", "season", "episode")
HOME_ROW_MAX = 200  # Continue Watching / On Deck: the most of each list MEH. looks through
KEPT_WHOLE = ("meh.continue", "meh.ondeck")  # Home rows loaded in full rather than paged

IMAGE_PREFIXES = ("/library/metadata/", "/library/collections/", "/:/resources/")
# Cast photos are absolute URLs on Plex's (and TMDB's) image hosts; the server's transcoder fetches them.
IMAGE_HOSTS = ("https://metadata-static.plex.tv/", "https://image.tmdb.org/",
               # Plex's own resizer, which poster/background/match choices point at
               "https://images.plex.tv/photo?")


def is_allowed_image_path(path: str) -> bool:
    if path.startswith(IMAGE_HOSTS):
        return ".." not in path and "@" not in path.split("/", 3)[2]
    return path.startswith(IMAGE_PREFIXES) and "://" not in path and ".." not in path


def _img(path: str | None, w: int, h: int) -> str | None:
    if not path:
        return None
    return f"/api/plex/image?w={w}&h={h}&path={quote(path, safe='')}"


ART_KINDS = {"poster": "posters", "art": "arts"}
ART_SIZES = {"poster": (300, 450), "art": (480, 270)}


def _choice_image(url: str | None, w: int, h: int) -> str | None:
    """A poster/background/match choice's picture through our image proxy, or None."""
    if not url:
        return None
    if url.startswith("https://images.plex.tv/photo?"):
        # already sized by Plex's resizer: ask it for our size instead
        u = urlsplit(url)
        q = dict(parse_qsl(u.query))
        q.update(width=str(w), height=str(h))
        url = urlunsplit(u._replace(query=urlencode(q)))
    return _img(url, w, h) if is_allowed_image_path(url) else None


def normalize_artwork(m: dict[str, Any], kind: str) -> dict[str, Any] | None:
    w, h = ART_SIZES[kind]
    image = _choice_image(m.get("thumb"), w, h) or _choice_image(m.get("key"), w, h)
    if not m.get("ratingKey") or not image:
        return None
    return {"id": m["ratingKey"], "image": image, "selected": bool(m.get("selected")), "provider": m.get("provider")}


def normalize_match(m: dict[str, Any], current: str | None) -> dict[str, Any]:
    return {
        "guid": m["guid"],
        "title": m.get("name", ""),
        "year": m.get("year"),
        "summary": m.get("summary", ""),
        "image": _choice_image(m.get("thumb"), 200, 300),
        "current": m["guid"] == current,
    }


def rank_matches(found: list[dict[str, Any]], title: str, year: int | None) -> list[dict[str, Any]]:
    """Plex lists its guesses in no useful order: the current match first, then exact titles from
    the right year, then anything with a poster (real films have posters; joke entries rarely do)."""
    t = title.strip().casefold()

    def key(ix: tuple[int, dict[str, Any]]) -> tuple[Any, ...]:
        i, m = ix
        return (not m["current"], m["title"].casefold() != t, bool(year) and m["year"] != year, m["image"] is None, i)

    return [m for _, m in sorted(enumerate(found), key=key)]


def normalize_item(m: dict[str, Any]) -> dict[str, Any]:
    t = m.get("type", "")
    episode = t == "episode"
    title = m.get("title", "")
    if episode:
        subtitle = f"S{m.get('parentIndex', '?')} · E{m.get('index', '?')}  {title}"
        title = m.get("grandparentTitle", title)
        poster = m.get("grandparentThumb") or m.get("parentThumb") or m.get("thumb")
    elif t == "season":
        subtitle = m.get("parentTitle", "")
        poster = m.get("thumb") or m.get("parentThumb")
    else:
        subtitle = str(m.get("year", "")) if m.get("year") else ""
        poster = m.get("thumb")
    backdrop = m.get("art") or m.get("grandparentArt") or m.get("parentArt")
    duration = int(m.get("duration", 0) or 0)
    offset = int(m.get("viewOffset", 0) or 0)
    return {
        "source": "plex",
        "id": str(m.get("ratingKey", "")),
        "type": t,
        "title": title,
        "subtitle": subtitle,
        "summary": m.get("summary", ""),
        "year": m.get("year"),
        "poster": _img(poster, 300, 450),
        # 16:9 artwork for landscape cards: the episode's frame, else the title's background art
        "still": _img(m.get("thumb"), 480, 270) if episode else _img(m.get("art"), 480, 270),
        "backdrop": _img(backdrop, 1920, 1080),
        "duration_ms": duration,
        "view_offset_ms": offset,
        "progress": round(offset / duration, 4) if duration and offset else 0,
        # a show's or season's viewCount counts any episode watched; it's watched once all of them are
        "watched": (int(m.get("viewedLeafCount") or 0) >= int(m["leafCount"]) > 0) if m.get("leafCount") is not None
        else int(m.get("viewCount", 0) or 0) > 0,
        "leaf_count": m.get("leafCount"),
        "aired": m.get("originallyAvailableAt"),
        "viewed_leaf_count": m.get("viewedLeafCount"),
        "child_count": m.get("childCount"),
        "index": m.get("index"),
        "parent_index": m.get("parentIndex"),
        "episode_title": m.get("title", "") if episode else None,
        "parent_id": _key(m.get("parentRatingKey")),
        "grandparent_id": _key(m.get("grandparentRatingKey")),
        "content_rating": m.get("contentRating"),
    }


def _key(v: Any) -> str | None:
    return str(v) if v not in (None, "") else None


def _tags(m: dict[str, Any], field: str, limit: int = 8) -> list[str]:
    return [t["tag"] for t in (m.get(field) or [])[:limit] if t.get("tag")]


# Plex extras ("clip" items under a movie or show): local files in Featurettes/, Behind The Scenes/...
# folders, plus Plex's own trailers. Plex names the kind in `subtype` (newer) or `extraType` (number).
EXTRA_SUBTYPES = {
    "trailer": "Trailer", "deleted": "Deleted Scene", "interview": "Interview", "musicVideo": "Music Video",
    "behindTheScenes": "Behind the Scenes", "scene": "Scene", "featurette": "Featurette", "short": "Short",
    "sceneOrSample": "Scene", "other": "Extra",
}
EXTRA_TYPES = {1: "Trailer", 2: "Deleted Scene", 3: "Interview", 4: "Music Video", 5: "Behind the Scenes",
               6: "Scene", 7: "Music Video", 8: "Music Video", 9: "Concert", 10: "Featurette", 11: "Short"}


def normalize_person(r: dict[str, Any]) -> dict[str, Any]:
    """A cast member: the tag id is what the library filters on (actor=<id>)."""
    return {
        "id": _key(r.get("id")),
        "name": r["tag"],
        "role": r.get("role"),
        "photo": _img(r.get("thumb"), 300, 300) if r.get("thumb") and is_allowed_image_path(r["thumb"]) else None,
    }


def normalize_extra(m: dict[str, Any]) -> dict[str, Any]:
    item = normalize_item(m)
    kind = EXTRA_SUBTYPES.get(m.get("subtype", "")) or EXTRA_TYPES.get(int(m.get("extraType", 0) or 0), "Extra")
    item.update(type="clip", extra_kind=kind, subtitle=kind,
                still=_img(m.get("thumb"), 480, 270), poster=_img(m.get("thumb"), 480, 270))
    return item


RESOLUTIONS = {"4k": "4K", "2160": "4K", "1080": "1080p", "720": "720p", "576": "576p", "480": "480p", "sd": "SD"}


def _stream_label(st: dict[str, Any]) -> str:
    ext = (st.get("extendedDisplayTitle") or "").strip()
    if ext.startswith("(") and ext.endswith(")"):  # " (English AAC 5.1)": untitled track
        ext = (st.get("displayTitle") or "").strip() or ext[1:-1]
    return ext or (st.get("displayTitle") or "").strip() or st.get("language") or "Unknown"


def normalize_stream(st: dict[str, Any]) -> dict[str, Any]:
    """A Plex audio or subtitle stream, as the track pickers show it."""
    return {
        "id": int(st["id"]),
        "kind": "audio" if st.get("streamType") == 2 else "subtitle",
        "label": _stream_label(st),
        "language": st.get("languageTag") or st.get("languageCode") or st.get("language"),
        "language_code": st.get("languageCode"),
        "codec": st.get("codec"),
        "index": st.get("index"),  # position in the container (mpv's ff-index); None for sidecar files
        "key": st.get("key"),  # /library/streams/<id> for sidecar subtitles
        "external": st.get("index") is None and bool(st.get("key")),
        "forced": bool(st.get("forced")),
        "default": bool(st.get("default")),
        "selected": bool(st.get("selected")),
        "hearing_impaired": bool(st.get("hearingImpaired")),
        "channels": st.get("channels"),
    }


def part_streams(meta: dict[str, Any]) -> tuple[dict[str, Any] | None, list[dict[str, Any]]]:
    """The first playable part and its audio + subtitle streams."""
    part = first_part(meta)
    if not part:
        return None, []
    return part, [normalize_stream(s) for s in part.get("Stream", []) if s.get("streamType") in (2, 3) and s.get("id")]


MARKER_TYPES = ("intro", "credits")


def normalize_markers(meta: dict[str, Any]) -> list[dict[str, Any]]:
    """Plex's intro and credits markers (Plex Pass detection), in play order. `final`: the credits
    run to the end of the file."""
    out = []
    for m in meta.get("Marker") or []:
        start, end = m.get("startTimeOffset"), m.get("endTimeOffset")
        if m.get("type") in MARKER_TYPES and isinstance(start, int) and isinstance(end, int) and end > start:
            out.append({"type": m["type"], "start_ms": start, "end_ms": end, "final": bool(m.get("final"))})
    return sorted(out, key=lambda m: m["start_ms"])


def media_facts(meta: dict[str, Any]) -> dict[str, Any] | None:
    media, part = best_media(meta)
    if not media:
        return None
    part = part or {}
    video = next((s for s in part.get("Stream", []) if s.get("streamType") == 1), {})
    hdr = None
    if video.get("DOVIPresent"):
        hdr = "Dolby Vision"
    elif video.get("colorTrc") in ("smpte2084", "arib-std-b67"):
        hdr = "HDR"
    res = str(media.get("videoResolution", "")).lower()
    return {
        "resolution": RESOLUTIONS.get(res, res.upper() or None),
        "video_codec": (media.get("videoCodec") or "").upper() or None,
        "audio_codec": (media.get("audioCodec") or "").upper() or None,
        "audio_channels": media.get("audioChannels"),
        "hdr": hdr,
        "container": media.get("container"),
        "bitrate_kbps": media.get("bitrate"),
        "size_bytes": part.get("size"),
        "file": PurePath(part["file"]).name if part.get("file") else None,  # its release words (mehd/quality.py)
    }


def normalize_detail(m: dict[str, Any]) -> dict[str, Any]:
    item = normalize_item(m)
    part, streams = part_streams(m)
    # a show sends OnDeck.Metadata as a list, a season as one object
    on_deck = (m.get("OnDeck") or {}).get("Metadata") or []
    if isinstance(on_deck, dict):
        on_deck = [on_deck]
    item.update(
        tagline=m.get("tagline"),
        studio=m.get("studio"),
        originally_available=m.get("originallyAvailableAt"),
        rating=m.get("audienceRating") or m.get("rating"),
        genres=_tags(m, "Genre", 4),
        directors=_tags(m, "Director", 3),
        cast=[normalize_person(r) for r in (m.get("Role") or [])[:CAST_SHOWN] if r.get("tag")],
        media=media_facts(m),
        part_id=part.get("id") if part else None,
        audio_tracks=[s for s in streams if s["kind"] == "audio"],
        subtitle_tracks=[s for s in streams if s["kind"] == "subtitle"],
        on_deck=normalize_item(on_deck[0]) if on_deck else None,
        extras=[normalize_extra(x) for x in ((m.get("Extras") or {}).get("Metadata") or []) if x.get("ratingKey")],
        guid=m.get("guid"),
        poster_large=_img(m.get("thumb") if m.get("type") != "episode" else
                          (m.get("grandparentThumb") or m.get("thumb")), 600, 900),
    )
    return item


def normalize_hub(h: dict[str, Any]) -> dict[str, Any]:
    return {
        "id": h.get("hubIdentifier") or h.get("key", ""),
        "title": h.get("title", ""),
        "items": [normalize_item(m) for m in h.get("Metadata", [])],
        "more": bool(h.get("more")),
    }


def _is_continue(hid: str) -> bool:
    return hid in ("home.continue", "continueWatching") or hid.endswith(".continue")


def _is_ondeck(hid: str) -> bool:
    return hid in ("home.ondeck", "onDeck") or hid.endswith(".ondeck")


def _is_recent(hid: str) -> bool:
    return hid.endswith(".recent") or "recentlyadded" in hid.lower()


def organize_home(hubs: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Home is three kinds of row, in this order: Continue Watching, On Deck, Recently Added.

    Plex servers either send both "home.continue" and "home.ondeck", or (with the server's
    "Continue Watching" setting on) one merged "home.continue" holding in-progress items and
    next-up episodes. Either way MEH. shows in-progress items under Continue Watching and
    next-up episodes under On Deck. Other hubs (playlists, "Top in..."...) are left out.
    """
    started: list[dict[str, Any]] = []
    next_up: list[dict[str, Any]] = []
    seen: set[str] = set()
    for h in hubs:
        if _is_continue(h["id"]) or _is_ondeck(h["id"]):
            for it in h["items"]:
                if it["id"] in seen:
                    continue
                seen.add(it["id"])
                (started if it["view_offset_ms"] > 0 else next_up).append(it)
    out = []
    # more of either row may be in either list
    more = any(h.get("more") for h in hubs if _is_continue(h["id"]) or _is_ondeck(h["id"]))
    if started:
        out.append({"id": "meh.continue", "title": "Continue Watching", "items": started, "more": more})
    if next_up:
        out.append({"id": "meh.ondeck", "title": "On Deck", "items": next_up, "more": more})
    for h in hubs:
        if _is_recent(h["id"]):
            items = [it for it in h["items"] if it["type"] in VIDEO_TYPES]
            if items:
                out.append({**h, "items": items})
    return out


RES_RANK = {"4k": 6, "2160": 6, "1440": 5, "1080": 4, "720": 3, "576": 2, "480": 1, "sd": 0}


def _gone(part: dict[str, Any]) -> bool:
    """Plex says the part's file isn't there (asked with checkFiles=1): replaced by an upgrade, or
    moved. Without checkFiles Plex doesn't say, and the part counts as there."""
    return part.get("exists") in (False, "0") or part.get("accessible") in (False, "0")


def best_media(meta: dict[str, Any]) -> tuple[dict[str, Any] | None, dict[str, Any] | None]:
    """The version to play and to describe: one whose file is there, the sharpest of them if
    there are several. An upgrade (Radarr's 4K replacing a 1080p) can show up as two versions for
    a moment, the old one already deleted; Plex's own order would play whichever it lists first."""
    best: tuple[int, dict[str, Any], dict[str, Any]] | None = None
    for media in meta.get("Media") or []:
        part = next((p for p in media.get("Part") or [] if p.get("key") and not _gone(p)), None)
        if part is None:
            continue
        rank = RES_RANK.get(str(media.get("videoResolution", "")).lower(), -1)
        if best is None or rank > best[0]:
            best = (rank, media, part)
    return (best[1], best[2]) if best else (None, None)


def first_part(meta: dict[str, Any]) -> dict[str, Any] | None:
    """The part to play (best_media's)."""
    return best_media(meta)[1]
