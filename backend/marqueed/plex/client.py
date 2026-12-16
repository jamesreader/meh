"""Thin async Plex client: plex.tv PIN linking, server discovery, library reads, playback reporting.

Plex's API is plain HTTP + JSON (send Accept: application/json). We keep this small and
explicit rather than pulling in python-plexapi (sync, heavy). The token never leaves the
daemon: the UI gets normalized items and image URLs that point back at our own proxy.
"""

import asyncio
from dataclasses import dataclass, field
from typing import Any
from urllib.parse import quote

import httpx

from .. import __version__

PLEX_TV = "https://plex.tv"
LIBRARY_ID = "com.plexapp.plugins.library"


@dataclass(frozen=True)
class ClientIdentity:
    client_id: str
    device_name: str
    product: str = "Marquee"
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

    async def identity_info(self) -> dict[str, Any]:
        return await self._get("/identity")

    async def home_hubs(self, count: int = 20) -> list[dict[str, Any]]:
        mc = await self._get("/hubs", count=count, includeLibraryPlaylists=0)
        return [normalize_hub(h) for h in mc.get("Hub", []) if h.get("Metadata")]

    async def sections(self) -> list[dict[str, Any]]:
        mc = await self._get("/library/sections")
        return [
            {"id": d["key"], "title": d.get("title", ""), "type": d.get("type", "")}
            for d in mc.get("Directory", [])
        ]

    async def section_items(self, section_id: str, start: int = 0, size: int = 60,
                            sort: str = "titleSort") -> dict[str, Any]:
        mc = await self._get(
            f"/library/sections/{quote(section_id)}/all",
            sort=sort,
            **{"X-Plex-Container-Start": start, "X-Plex-Container-Size": size},
        )
        return {
            "total": int(mc.get("totalSize", mc.get("size", 0))),
            "items": [normalize_item(m) for m in mc.get("Metadata", [])],
        }

    async def metadata(self, rating_key: str) -> dict[str, Any] | None:
        mc = await self._get(f"/library/metadata/{quote(rating_key)}", includeMarkers=1)
        items = mc.get("Metadata", [])
        return items[0] if items else None

    async def children(self, rating_key: str) -> list[dict[str, Any]]:
        mc = await self._get(f"/library/metadata/{quote(rating_key)}/children")
        return [normalize_item(m) for m in mc.get("Metadata", [])]

    async def search(self, query: str, limit: int = 12) -> list[dict[str, Any]]:
        mc = await self._get("/hubs/search", query=query, limit=limit)
        return [normalize_hub(h) for h in mc.get("Hub", []) if h.get("Metadata")]

    async def image(self, path: str, width: int, height: int) -> httpx.Response:
        """Server-side scaled artwork; the caller streams it to the UI."""
        r = await self.http.get(
            f"{self.base_url}/photo/:/transcode",
            params={"width": width, "height": height, "minSize": 1, "upscale": 1, "url": path},
            headers=self.identity.headers(self.token),
        )
        r.raise_for_status()
        return r

    def part_url(self, part_key: str) -> str:
        """Direct-play URL for mpv. Contains the token: hand it only to the local player."""
        return f"{self.base_url}{part_key}?X-Plex-Token={quote(self.token)}"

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
        token = await account.check_pin(pin.id)
        if token:
            return token
        await asyncio.sleep(interval)
    return None


# ---- normalization: Plex metadata -> what the UI renders ------------------------------------

IMAGE_PREFIXES = ("/library/metadata/", "/library/collections/", "/:/resources/")


def is_allowed_image_path(path: str) -> bool:
    return path.startswith(IMAGE_PREFIXES) and "://" not in path and ".." not in path


def _img(path: str | None, w: int, h: int) -> str | None:
    if not path:
        return None
    return f"/api/plex/image?w={w}&h={h}&path={quote(path, safe='')}"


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
        "still": _img(m.get("thumb"), 480, 270) if episode else None,
        "backdrop": _img(backdrop, 1920, 1080),
        "duration_ms": duration,
        "view_offset_ms": offset,
        "progress": round(offset / duration, 4) if duration and offset else 0,
        "watched": int(m.get("viewCount", 0) or 0) > 0,
        "leaf_count": m.get("leafCount"),
        "viewed_leaf_count": m.get("viewedLeafCount"),
    }


def normalize_hub(h: dict[str, Any]) -> dict[str, Any]:
    return {
        "id": h.get("hubIdentifier") or h.get("key", ""),
        "title": h.get("title", ""),
        "items": [normalize_item(m) for m in h.get("Metadata", [])],
    }


def first_part(meta: dict[str, Any]) -> dict[str, Any] | None:
    for media in meta.get("Media", []):
        for part in media.get("Part", []):
            if part.get("key"):
                return part
    return None
