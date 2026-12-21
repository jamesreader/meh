"""Playing a YouTube video: the same player as Plex's (MEH.'s controls, Back, Skip), fed by mpv's
ytdl hook, with nothing reported to Plex. SponsorBlock's segments become Skip markers: with
Settings → SponsorBlock on "Skip button" they show the Skip pill; on "Skip automatically" the
sponsor, self-promotion and "subscribe!" bits go by on their own."""

import asyncio
import contextlib
import logging
from typing import Any

import httpx

from ..playback import OBS_TIME, PlaybackSession
from .client import YTDL_FALLBACK, YTDL_FORMAT, cookies, watch_url, ytdlp_path
from .queue import RowQueue
from .resume import ResumePoints
from .trailers import TrailerPark

log = logging.getLogger(__name__)

SPONSORBLOCK = "https://sponsor.ajay.app/api/skipSegments"
CATEGORIES = ["sponsor", "selfpromo", "interaction", "intro", "outro"]
AUTO_SKIP = {"sponsor", "selfpromo", "interaction"}
MARKER_TYPE = {"intro": "intro", "outro": "credits"}  # everything else shows as "Skip sponsor"


async def sponsor_segments(http: httpx.AsyncClient, video_id: str) -> list[dict[str, Any]]:
    """SponsorBlock's crowd-sourced segments for a video, as markers (none is fine: 404)."""
    r = await http.get(SPONSORBLOCK, params={"videoID": video_id, "categories": str(CATEGORIES).replace("'", '"')})
    if r.status_code == 404:
        return []
    r.raise_for_status()
    out = []
    for s in r.json():
        start, end = s.get("segment") or (0, 0)
        if end - start < 1:
            continue
        out.append({"type": MARKER_TYPE.get(s.get("category"), "sponsor"), "category": s.get("category"),
                    "start_ms": int(start * 1000), "end_ms": int(end * 1000), "final": False})
    return sorted(out, key=lambda m: m["start_ms"])


class YouTubeSession(PlaybackSession):
    reports = False

    def __init__(self, *args: Any, http: httpx.AsyncClient, sponsorblock: str = "button",
                 queue: Any = None, resume_points: ResumePoints | None = None, **kw: Any):
        super().__init__(*args, **kw)
        self.http = http
        self.sponsorblock = sponsorblock  # "off", "button", "auto"
        self.queue = queue  # Trailer Park, or the row it was started from: what plays next
        self.resume_points = resume_points  # None: always from the start (trailers, ambience)
        self._skipped: set[int] = set()
        self._sb_task: asyncio.Task | None = None
        self._retried = False

    def snapshot(self) -> dict[str, Any]:
        snap = super().snapshot()
        if isinstance(self.queue, TrailerPark):
            snap["trailer_park"] = self.queue.view()
        return snap

    async def start(self, video_id: str, resume: bool = False, video: dict[str, Any] | None = None,  # type: ignore[override]
                    at_ms: int | None = None) -> None:
        self.rating_key = video_id
        self._retried = False
        self.item = video or {"source": "youtube", "id": video_id, "type": "video", "title": "", "subtitle": ""}
        self.title = self.item.get("title") or video_id
        self.duration_ms = int(self.item.get("duration_ms") or 0)
        self.next = self.queue.peek() if self.queue is not None else None
        self.previous = self.queue.peek(-1) if isinstance(self.queue, RowQueue) else None
        self._check()
        await self.emit({"type": "playback", "state": "loading", **self.snapshot()})
        self.mpv.on_event(self._on_event)
        await self.mpv.start()
        await self.observe()
        await self.mpv.set("pause", False)
        self.paused = False
        with contextlib.suppress(Exception):
            await self.mpv.set("osd-level", 0)
            await self.mpv.set("sid", "no")  # YouTube's own captions stay off unless picked
            await self.mpv.set("ytdl-format", YTDL_FORMAT)
            opts = f"ytdl_hook-ytdl_path={ytdlp_path()}"
            await self.mpv.set("script-opts", opts)
            # signed in by cookies: his own Premium streams, and what he watches lands in his YouTube history
            await self.mpv.set("ytdl-raw-options", f"cookies={cookies()},mark-watched=" if cookies() else "")
            await self.mpv.set("audio-spdif", "")
        self._check()
        if at_ms:
            self.position_ms = at_ms
        res = await self.mpv.load(watch_url(video_id), at_ms / 1000 if at_ms else None, self.title)
        if isinstance(res, dict) and isinstance(res.get("playlist_entry_id"), int):
            self._entry_id = res["playlist_entry_id"]
        self._check()
        if self.resume_points is not None:
            self._reporter = asyncio.create_task(self._report_loop(), name=f"youtube-resume-{video_id}")
        if self.sponsorblock != "off":
            self._sb_task = asyncio.create_task(self._load_segments(), name=f"sponsorblock-{video_id}")
        await self.emit({"type": "playback", "state": "started", **self.snapshot()})

    async def _load_segments(self) -> None:
        try:
            self.markers = await sponsor_segments(self.http, self.rating_key)
        except Exception as e:
            log.info("no SponsorBlock segments for %s: %s", self.rating_key, e)
            return
        if self.markers:
            await self.emit({"type": "playback", "state": "paused" if self.paused else "playing", **self.snapshot()})

    async def _on_event(self, msg: dict[str, Any]) -> None:
        if (msg.get("event") == "end-file" and msg.get("reason") == "error" and not self.loaded
                and not self._retried and self._ours(msg)):
            # YouTube refused a stream (a 403 on one client's URLs): once more, HLS streams only
            self._retried = True
            log.warning("YouTube %s didn't open (%s): trying its HLS streams", self.rating_key,
                        msg.get("file_error"))
            task = asyncio.create_task(self._retry(), name=f"youtube-retry-{self.rating_key}")
            self._messages.add(task)
            task.add_done_callback(self._messages.discard)
            return
        await super()._on_event(msg)
        if msg.get("event") == "file-loaded" and not self.duration_ms:
            with contextlib.suppress(Exception):
                d = await self.mpv.get("duration")
                if isinstance(d, (int, float)):
                    self.duration_ms = int(d * 1000)
        if self.sponsorblock == "auto" and msg.get("id") == OBS_TIME and isinstance(msg.get("data"), (int, float)):
            pos = int(msg["data"] * 1000)
            for i, m in enumerate(self.markers):
                if m.get("category") in AUTO_SKIP and i not in self._skipped and m["start_ms"] <= pos < m["end_ms"] - 500:
                    self._skipped.add(i)
                    task = asyncio.create_task(self.mpv.seek(m["end_ms"] / 1000, "absolute"), name="sponsorblock-skip")
                    self._messages.add(task)
                    task.add_done_callback(self._messages.discard)

    async def _retry(self) -> None:
        try:
            await self.mpv.set("ytdl-format", YTDL_FALLBACK)
            at = self.position_ms / 1000 if self.position_ms else None  # where start() asked for
            res = await self.mpv.load(watch_url(self.rating_key), at, self.title)
            if isinstance(res, dict) and isinstance(res.get("playlist_entry_id"), int):
                self._entry_id = res["playlist_entry_id"]
        except Exception as e:
            log.warning("YouTube %s retry failed: %s", self.rating_key, e)
            await self.end(stop_player=False)

    async def _report(self, state: str) -> None:
        """What Plex gets for its videos, kept on the box: where this one is."""
        if self.resume_points is not None and self.ready and self.duration_ms:
            self.resume_points.note(self.item, self.position_ms, self.duration_ms, finished=self.finished,
                                    playing=state == "playing")

    async def setup_tracks(self) -> None:
        # no Plex sidecars and no subtitle default for YouTube: just tell the UI what mpv has
        with contextlib.suppress(Exception):
            await self.emit({"type": "tracks", "id": self.rating_key, **(await self.tracks())})

    async def end(self, stop_player: bool = True, finished: bool = False) -> None:
        if self._sb_task and not self._sb_task.done():
            self._sb_task.cancel()
        await super().end(stop_player, finished)
