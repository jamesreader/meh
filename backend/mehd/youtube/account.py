"""James's Google account, for YouTube's write side: like, subscribe/unsubscribe, his playlists.

Signed in to TV-style (mehd/google.py), with the YouTube Data API on in his Google Cloud project.

What Google's API can't do (Watch later, history, the home feed: closed to apps since 2016) comes
from yt-dlp with his browser cookies instead; see client.py.
"""

import asyncio
import re
from typing import Any

from ..google import GoogleSignIn, NotSignedIn
from .client import still

API = "https://www.googleapis.com/youtube/v3"

__all__ = ["GoogleAccount", "NotSignedIn"]


class GoogleAccount(GoogleSignIn):
    SCOPE = "https://www.googleapis.com/auth/youtube"
    NAME_KEY = "channel_title"

    async def whoami(self) -> str | None:
        me = await self.api("GET", "/channels", params={"part": "snippet", "mine": "true"})
        items = me.get("items") or []
        return items[0]["snippet"]["title"] if items else None

    async def api(self, method: str, path: str, **kw: Any) -> dict[str, Any]:
        r = await self.request(method, f"{API}{path}", **kw)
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
