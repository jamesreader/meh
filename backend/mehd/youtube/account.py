"""James's Google account, for YouTube's write side: like, subscribe/unsubscribe, his playlists.

TV-style sign-in (Google's device flow): MEH. shows "go to google.com/device and enter ABCD-EFGH",
James types it on his phone, and MEH. gets a refresh token. That needs an OAuth client of type
"TVs and Limited Input devices" from his own Google Cloud project, with the YouTube Data API on
(MEH_GOOGLE_CLIENT_ID / MEH_GOOGLE_CLIENT_SECRET in ~/.config/meh/env). The tokens stay in
state.json (0600) and never reach the UI.

What Google's API can't do (Watch later, history, the home feed: closed to apps since 2016) comes
from yt-dlp with his browser cookies instead; see client.py.
"""

import asyncio
import logging
import re
import time
from collections.abc import Awaitable, Callable
from typing import Any

import httpx

from .client import still

log = logging.getLogger(__name__)

DEVICE_URL = "https://oauth2.googleapis.com/device/code"
TOKEN_URL = "https://oauth2.googleapis.com/token"
API = "https://www.googleapis.com/youtube/v3"
SCOPE = "https://www.googleapis.com/auth/youtube"


class NotSignedIn(Exception):
    pass


class GoogleAccount:
    def __init__(self, http: httpx.AsyncClient, client_id: str | None, client_secret: str | None,
                 load: Callable[[], dict[str, Any] | None], save: Callable[[dict[str, Any] | None], None]):
        self.http = http
        self.client_id = client_id
        self.client_secret = client_secret
        self._load = load
        self._save = save
        self._access: tuple[str, float] | None = None
        self.pending: dict[str, Any] | None = None

    @property
    def configured(self) -> bool:
        return bool(self.client_id and self.client_secret)

    @property
    def signed_in(self) -> bool:
        return bool((self._load() or {}).get("refresh_token"))

    def profile(self) -> dict[str, Any] | None:
        tokens = self._load() or {}
        return {"name": tokens.get("channel_title")} if tokens.get("refresh_token") else None

    # ---- the device flow ---------------------------------------------------------------------

    async def start_link(self) -> dict[str, Any]:
        if not self.configured:
            raise RuntimeError("no Google OAuth client (MEH_GOOGLE_CLIENT_ID / MEH_GOOGLE_CLIENT_SECRET)")
        r = await self.http.post(DEVICE_URL, data={"client_id": self.client_id, "scope": SCOPE})
        r.raise_for_status()
        d = r.json()
        self.pending = {**d, "started": time.monotonic()}
        return {"code": d["user_code"], "url": d.get("verification_url") or d.get("verification_uri"),
                "expires_in": d.get("expires_in", 1800)}

    async def wait_for_link(self, on_done: Callable[[str], Awaitable[None]], sleep=asyncio.sleep) -> None:
        """Poll Google until James has entered the code (or it expires, or he says no)."""
        p = self.pending
        if not p:
            return
        interval = int(p.get("interval", 5))
        while self.pending is p and time.monotonic() - p["started"] < p.get("expires_in", 1800):
            await sleep(interval)
            r = await self.http.post(TOKEN_URL, data={
                "client_id": self.client_id, "client_secret": self.client_secret, "device_code": p["device_code"],
                "grant_type": "urn:ietf:params:oauth:grant-type:device_code"})
            d = r.json()
            err = d.get("error")
            if err == "authorization_pending":
                continue
            if err == "slow_down":
                interval += 5
                continue
            self.pending = None
            if err:
                await on_done("denied" if err == "access_denied" else "expired")
                return
            self._access = (d["access_token"], time.monotonic() + int(d.get("expires_in", 3600)) - 60)
            tokens = {"refresh_token": d.get("refresh_token")}
            self._save(tokens)
            try:
                me = await self.api("GET", "/channels", params={"part": "snippet", "mine": "true"})
                items = me.get("items") or []
                if items:
                    self._save({**tokens, "channel_title": items[0]["snippet"]["title"]})
            except Exception as e:
                log.info("signed in, but couldn't read the channel name: %s", e)
            await on_done("linked")
            return
        if self.pending is p:
            self.pending = None
            await on_done("expired")

    def sign_out(self) -> None:
        self.pending = None
        self._access = None
        self._save(None)

    # ---- the Data API ------------------------------------------------------------------------

    async def _token(self) -> str:
        if self._access and time.monotonic() < self._access[1]:
            return self._access[0]
        refresh = (self._load() or {}).get("refresh_token")
        if not refresh or not self.configured:
            raise NotSignedIn()
        r = await self.http.post(TOKEN_URL, data={"client_id": self.client_id, "client_secret": self.client_secret,
                                                  "refresh_token": refresh, "grant_type": "refresh_token"})
        if r.status_code in (400, 401):  # revoked: sign out rather than fail forever
            self._save(None)
            raise NotSignedIn()
        r.raise_for_status()
        d = r.json()
        self._access = (d["access_token"], time.monotonic() + int(d.get("expires_in", 3600)) - 60)
        return self._access[0]

    async def api(self, method: str, path: str, **kw: Any) -> dict[str, Any]:
        r = await self.http.request(method, f"{API}{path}", headers={"Authorization": f"Bearer {await self._token()}"}, **kw)
        r.raise_for_status()
        return r.json() if r.content else {}

    async def rating(self, video_id: str) -> str:
        d = await self.api("GET", "/videos/getRating", params={"id": video_id})
        return ((d.get("items") or [{}])[0]).get("rating", "none")

    async def rate(self, video_id: str, rating: str) -> None:
        await self.api("POST", "/videos/rate", params={"id": video_id, "rating": rating})

    async def subscription(self, channel_id: str) -> str | None:
        d = await self.api("GET", "/subscriptions", params={"part": "id", "mine": "true", "forChannelId": channel_id})
        items = d.get("items") or []
        return items[0]["id"] if items else None

    async def subscribe(self, channel_id: str, on: bool) -> None:
        sub = await self.subscription(channel_id)
        if on and not sub:
            await self.api("POST", "/subscriptions", params={"part": "snippet"}, json={
                "snippet": {"resourceId": {"kind": "youtube#channel", "channelId": channel_id}}})
        elif not on and sub:
            await self.api("DELETE", "/subscriptions", params={"id": sub})

    async def subscriptions(self) -> list[dict[str, Any]]:
        out: list[dict[str, Any]] = []
        token = None
        for _ in range(4):  # 200 channels is plenty for a TV
            d = await self.api("GET", "/subscriptions", params={"part": "snippet", "mine": "true", "maxResults": 50,
                                                                "order": "relevance", **({"pageToken": token} if token else {})})
            for it in d.get("items") or []:
                sn = it["snippet"]
                out.append({"id": sn["resourceId"]["channelId"], "title": sn["title"],
                            "thumb": ((sn.get("thumbnails") or {}).get("high") or {}).get("url")})
            token = d.get("nextPageToken")
            if not token:
                break
        return out

    async def playlists(self) -> list[dict[str, Any]]:
        d = await self.api("GET", "/playlists", params={"part": "snippet,contentDetails", "mine": "true", "maxResults": 50})
        return [{"id": p["id"], "title": p["snippet"]["title"], "count": p["contentDetails"]["itemCount"]}
                for p in d.get("items") or []]

    async def playlist_items(self, playlist_id: str, limit: int = 30) -> list[dict[str, Any]]:
        """A playlist's videos as MEH. items, in his order. Private and deleted ones are left out."""
        d = await self.api("GET", "/playlistItems", params={"part": "snippet", "playlistId": playlist_id,
                                                            "maxResults": min(limit, 50)})
        out = []
        for it in d.get("items") or []:
            sn = it["snippet"]
            vid = (sn.get("resourceId") or {}).get("videoId")
            thumbs = sn.get("thumbnails") or {}
            if not vid or not thumbs:  # no thumbnails: "Private video" / "Deleted video"
                continue
            channel = sn.get("videoOwnerChannelTitle") or ""
            pic = still(vid)
            out.append({
                "source": "youtube", "id": vid, "type": "video", "title": sn.get("title") or "",
                "subtitle": channel, "summary": (sn.get("description") or "")[:400],
                "poster": None, "still": pic, "backdrop": pic,
                "duration_ms": 0, "view_offset_ms": 0, "progress": 0, "watched": False,
                "channel": channel, "channel_id": sn.get("videoOwnerChannelId"), "verified": False, "timestamp": None,
            })
        return out

    async def durations(self, video_ids: list[str]) -> dict[str, int]:
        """Each video's length in seconds (one API unit per 50)."""
        out: dict[str, int] = {}
        for i in range(0, len(video_ids), 50):
            d = await self.api("GET", "/videos", params={"part": "contentDetails", "id": ",".join(video_ids[i:i + 50]),
                                                         "maxResults": 50})
            for it in d.get("items") or []:
                out[it["id"]] = iso_seconds((it.get("contentDetails") or {}).get("duration") or "")
        return out

    async def posted(self, video_ids: list[str]) -> dict[str, float]:
        """When each video was posted, as Unix time (one API unit per 50)."""
        from .posted import parse
        pages = await asyncio.gather(*(
            self.api("GET", "/videos", params={"part": "snippet", "id": ",".join(video_ids[i:i + 50]),
                                              "maxResults": 50, "fields": "items(id,snippet/publishedAt)"})
            for i in range(0, len(video_ids), 50)))
        out: dict[str, float] = {}
        for d in pages:
            for it in d.get("items") or []:
                if ts := parse((it.get("snippet") or {}).get("publishedAt") or ""):
                    out[it["id"]] = ts
        return out

    async def save_to(self, playlist_id: str, video_id: str) -> None:
        await self.api("POST", "/playlistItems", params={"part": "snippet"}, json={
            "snippet": {"playlistId": playlist_id, "resourceId": {"kind": "youtube#video", "videoId": video_id}}})


def iso_seconds(d: str) -> int:
    """An ISO 8601 duration ("PT1H2M3S", "P1DT2H") in seconds; 0 if it isn't one."""
    m = re.fullmatch(r"P(?:(\d+)D)?(?:T(?:(\d+)H)?(?:(\d+)M)?(?:(\d+)S)?)?", d)
    if not m:
        return 0
    days, h, mins, sec = (int(x or 0) for x in m.groups())
    return ((days * 24 + h) * 60 + mins) * 60 + sec
