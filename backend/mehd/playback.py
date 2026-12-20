"""One playback of one Plex item in mpv, with progress reported back to Plex.

Plex is the source of truth for watch state: we send timeline updates every 10 s (and on
pause/stop) so Continue Watching matches every other Plex app, and scrobble at the end.
Subtitles default on (see tracks.py): sidecar files Plex knows about (Bazarr's .srt files)
are added to mpv, then the default subtitle is chosen explicitly once the file is loaded.
"""

import asyncio
import contextlib
import logging
import uuid
from collections.abc import Awaitable, Callable
from typing import Any

from . import tracks as tr
from .display import RefreshMatcher
from .player import Mpv
from .plex import PlexServer, media_facts, normalize_item, normalize_markers, part_streams

log = logging.getLogger(__name__)

Emit = Callable[[dict[str, Any]], Awaitable[None]]
OnMessage = Callable[[list[str]], Awaitable[None]]

REPORT_EVERY_S = 10
SKIP_LEAD_MS = 1000  # Skip shows a second early, and not for the last second of the marker
WATCHED_AT = 0.90  # fraction of the runtime that counts as watched
OBS_TIME, OBS_PAUSE, OBS_SEEK, OBS_CACHE = 101, 102, 103, 104
MOVING_S = 0.25  # time-pos this far past where it started: the picture is moving (no playback-restart seen)

# Settings → Audio → Passthrough: the formats sent to the TV untouched (it decodes them). PipeWire's
# HDMI sink on lilfucker advertises AC3 and E-AC3; DTS would need the TV to take it.
SPDIF = {"off": "", "dd": "ac3", "ddp": "ac3,eac3"}
CHANNELS = {"auto": "auto-safe", "stereo": "stereo", "5.1": "5.1", "7.1": "7.1"}


class Cancelled(Exception):
    """The play was stopped (Back, or another play) before it got going."""


class PlaybackSession:
    reports = True  # Plex hears about this playback (timeline, scrobble); a YouTube video doesn't

    def __init__(self, mpv: Mpv, server: PlexServer, emit: Emit, on_message: OnMessage | None = None,
                 sub_langs: tuple[str, ...] = tr.DEFAULT_SUB_LANGS, auto_next: bool = True,
                 display: RefreshMatcher | None = None, passthrough: str = "off", channels: str = "auto"):
        self.mpv = mpv
        self.server = server
        self.emit = emit
        self.on_message = on_message
        self.sub_langs = sub_langs
        self.rating_key = ""
        self.title = ""
        self.item: dict[str, Any] = {}
        self.duration_ms = 0
        self.position_ms = 0
        self.paused = False
        self.ended = False
        self.loaded = False
        self.part_id: int | None = None
        self.streams: list[dict[str, Any]] = []
        self._entry_id: int | None = None
        self._reporter: asyncio.Task | None = None
        self._setup: asyncio.Task | None = None
        self._messages: set[asyncio.Task] = set()
        self.thumbs = False
        self.markers: list[dict[str, Any]] = []
        self.auto_next = auto_next
        self.next: dict[str, Any] | None = None  # the episode after this one
        self.previous: dict[str, Any] | None = None  # and before it: the player's Previous
        self.handed_on = False  # ended for the player's Next or Previous: another starts right away
        self.finished = False  # played to the end (or Skip past the final credits)
        self._next_task: asyncio.Task | None = None
        self.display = display  # refresh-rate matching, when Settings has it on
        self.passthrough = passthrough
        self.channels = channels
        self.transcode: str | None = None  # Plex transcode session, once direct play has failed
        self._settling = False  # paused by us while the TV switches rate: not the viewer's pause
        # The loading screen: up until the first real frame (mpv's playback-restart), and again
        # while a seek or the network holds the picture still.
        self.ready = False
        self.error: str | None = None  # why mpv gave up on the file, for the UI's message
        self._seeking = False
        self._cache = False
        self._stalled = False
        self._first_pos: float | None = None
        # An upgrade landing mid-movie (swap_if_replaced): the old file's playlist entries, whose
        # end-file is the swap's and not the end of the movie, and the tracks to carry over.
        self._replaced: set[int] = set()
        self._swapping = False
        self._keep: dict[str, Any] | None = None

    def snapshot(self) -> dict[str, Any]:
        return {
            "id": self.rating_key,
            "title": self.title,
            "item": self.item,
            "position_ms": self.position_ms,
            "duration_ms": self.duration_ms,
            "paused": self.paused,
            "ended": self.ended,
            "thumbs": self.thumbs,  # Plex has preview thumbnails for this file
            "markers": self.markers,  # intro and credits, for Skip
            "next": self.next,
            "previous": self.previous,
            # ending, and the next episode starts right after: the UI keeps the player up
            "continuing": self.continuing,
            "handed_on": self.handed_on,
            "transcoding": self.transcode is not None,
            "loading": not self.ready and not self.ended,  # no picture yet: the UI shows its loading screen
            "error": self.error,
        }

    @property
    def continuing(self) -> bool:
        return self.ended and (self.handed_on or (self.finished and self.auto_next and self.next is not None))

    async def start(self, rating_key: str, resume: bool = True, at_ms: int | None = None,
                    keep: dict[str, Any] | None = None) -> None:
        """Play it: from Plex's resume point (`resume`), or from `at_ms`, with `keep`'s tracks
        (kept_tracks: after a deploy, what was on before)."""
        # checkFiles: the version whose file is really there (an upgrade may have just replaced one)
        meta = await self.server.metadata(rating_key, checkFiles=1)
        part, streams = part_streams(meta) if meta else (None, [])
        if meta and not part and meta.get("Media"):
            meta, part, streams = await self._await_replacement(rating_key)
        if not meta or not part:
            raise LookupError(f"no playable media for {rating_key}")
        self.rating_key = rating_key
        self.item = normalize_item(meta)
        self.part_id = part.get("id")
        self.thumbs = part.get("indexes") == "sd"
        self.streams = streams
        self.markers = normalize_markers(meta)
        if meta.get("type") == "episode":
            self.title = f"{meta.get('grandparentTitle', '')} · S{meta.get('parentIndex')}E{meta.get('index')} · {meta.get('title', '')}"
        else:
            self.title = meta.get("title", "")
        self.duration_ms = int(meta.get("duration", 0) or part.get("duration", 0) or 0)
        offset_ms = int(meta.get("viewOffset", 0) or 0) if resume and meta.get("type") != "clip" else 0
        if at_ms is not None:
            offset_ms = at_ms
        self.position_ms = offset_ms
        self._keep = keep
        self._check()
        await self.emit({"type": "playback", "state": "loading", **self.snapshot()})

        self.mpv.on_event(self._on_event)
        await self.mpv.start()
        await self.observe()
        # Subtitles on by default, before our own pick lands too (James reads them even when he can hear fine).
        await self.mpv.set("sid", "auto")
        await self.mpv.set("sub-visibility", True)
        # One press plays (James). mpv's pause outlives the file: pausing the last video, or the
        # Plex flip pausing it, would otherwise load this one paused at the resume point.
        await self.mpv.set("pause", False)
        self.paused = False
        # MEH. draws its own controls over the video: none of mpv's text or bars (subtitles stay)
        with contextlib.suppress(Exception):
            await self.mpv.set("osd-level", 0)
            await self.mpv.set("audio-spdif", SPDIF.get(self.passthrough, ""))
            await self.mpv.set("audio-channels", CHANNELS.get(self.channels, "auto-safe"))
        self._check()
        res = await self.mpv.load(self.server.part_url(part["key"]), offset_ms / 1000 or None, self.title)
        if isinstance(res, dict) and isinstance(res.get("playlist_entry_id"), int):
            self._entry_id = res["playlist_entry_id"]
        self._check()
        self._reporter = asyncio.create_task(self._report_loop(), name=f"plex-timeline-{rating_key}")
        if meta.get("type") == "episode":
            self._next_task = asyncio.create_task(self._find_next(meta), name=f"next-{rating_key}")
        await self.emit({"type": "playback", "state": "started", **self.snapshot()})

    # Pressing Play the moment an upgrade lands: Radarr has deleted the old file and Plex hasn't
    # seen the new one yet. Ask Plex to look again and wait for it (the loading screen is up).
    UPGRADE_WAIT_S = 20.0
    UPGRADE_POLL_S = 2.0

    async def _await_replacement(self, rating_key: str) -> tuple[dict[str, Any] | None, dict[str, Any] | None, list[dict[str, Any]]]:
        log.info("%s: its file is gone (being replaced?): asking Plex to look again", rating_key)
        with contextlib.suppress(Exception):
            await self.server.refresh_item(rating_key)
        loop = asyncio.get_running_loop()
        deadline = loop.time() + self.UPGRADE_WAIT_S
        meta: dict[str, Any] | None = None
        while loop.time() < deadline:
            await asyncio.sleep(self.UPGRADE_POLL_S)
            self._check()
            meta = await self.server.metadata(rating_key, checkFiles=1)
            part, streams = part_streams(meta) if meta else (None, [])
            if part:
                log.info("%s: the new file is there", rating_key)
                return meta, part, streams
        return meta, None, []

    def _check(self) -> None:
        """Between the steps of start(): Back (or another play) ended this one meanwhile."""
        if self.ended:
            raise Cancelled(self.rating_key)

    async def observe(self) -> None:
        await self.mpv.observe(OBS_TIME, "time-pos")
        await self.mpv.observe(OBS_PAUSE, "pause")
        await self.mpv.observe(OBS_SEEK, "seeking")
        await self.mpv.observe(OBS_CACHE, "paused-for-cache")

    async def _moving(self) -> None:
        """The picture moves: the first frame of the file, or the end of a seek or a stall."""
        if self.ended or (self.ready and not self._stalled):
            return
        self.ready = True
        self._stalled = False
        await self.emit({"type": "playback", "state": "ready", **self.snapshot()})

    async def _stall(self) -> None:
        stalled = self._seeking or self._cache
        if not self.ready or self.ended or stalled == self._stalled:
            return  # before the first frame it's still the loading screen
        if stalled:
            self._stalled = True
            await self.emit({"type": "playback", "state": "buffering", "why": "seek" if self._seeking else "cache",
                             **self.snapshot()})
        else:
            await self._moving()

    async def _find_next(self, meta: dict[str, Any]) -> None:
        try:
            self.previous, self.next = await self.server.episodes_beside(meta)
        except Exception as e:
            log.warning("couldn't find the next episode: %s", e)
            return
        if not self.ended and self.ready:  # the player's Previous and Next (not started yet: it says so then)
            await self.emit({"type": "playback", "state": "paused" if self.paused else "playing", **self.snapshot()})

    # ---- mpv events --------------------------------------------------------------------------

    def _ours(self, msg: dict[str, Any]) -> bool:
        """end-file/file-loaded for this session's file, not a late event from the previous one."""
        eid = msg.get("playlist_entry_id")
        if eid in self._replaced:
            return False
        return self._entry_id is None or eid is None or eid == self._entry_id

    async def _on_event(self, msg: dict[str, Any]) -> None:
        ev = msg.get("event")
        if ev == "playback-restart" and self.loaded:
            await self._moving()
        elif ev == "property-change":
            if msg.get("id") == OBS_TIME and isinstance(msg.get("data"), (int, float)):
                self.position_ms = int(msg["data"] * 1000)
                if not self.ready and self.loaded and not (self._seeking or self._cache):
                    if self._first_pos is None:
                        self._first_pos = msg["data"]
                    elif msg["data"] - self._first_pos >= MOVING_S:
                        await self._moving()
            elif msg.get("id") in (OBS_SEEK, OBS_CACHE) and isinstance(msg.get("data"), bool):
                if msg["id"] == OBS_SEEK:
                    self._seeking = msg["data"]
                else:
                    self._cache = msg["data"]
                self._first_pos = None  # the start's own seek: time-pos jumps without a picture
                await self._stall()
            elif msg.get("id") == OBS_PAUSE and isinstance(msg.get("data"), bool) and not self._settling:
                if msg["data"] != self.paused:
                    self.paused = msg["data"]
                    await self._report("paused" if self.paused else "playing")
                    await self.emit({"type": "playback", "state": "paused" if self.paused else "playing",
                                     **self.snapshot()})
        elif ev == "file-loaded" and self._ours(msg) and not self.loaded:
            self.loaded = True
            # Don't block mpv's event reader on our own commands: set tracks up in a task.
            self._setup = asyncio.create_task(self.setup_tracks(), name=f"tracks-{self.rating_key}")
        elif ev == "end-file" and self._ours(msg) and msg.get("reason") == "error" and not self.loaded \
                and self.transcode is None and self.reports and self.item.get("type") != "clip":
            # mpv couldn't open the file as it is: ask Plex to convert it, from the same spot
            log.warning("direct play failed (%s): falling back to Plex's transcoder", msg.get("file_error"))
            task = asyncio.create_task(self._transcode(), name=f"transcode-{self.rating_key}")
            self._messages.add(task)
            task.add_done_callback(self._messages.discard)
        elif ev == "end-file" and self._ours(msg) and self._cut_short(msg):
            # the file went away under us, most likely an upgrade replacing it: carry on in the new
            # one if Plex has it, else end as we would have
            task = asyncio.create_task(self._rescue(msg), name=f"rescue-{self.rating_key}")
            self._messages.add(task)
            task.add_done_callback(self._messages.discard)
        elif ev == "end-file" and self._ours(msg):
            await self._end_file(msg)
        elif ev == "ipc-closed":
            await self.end(stop_player=False)
        elif ev == "client-message" and self.on_message:
            args = [str(a) for a in msg.get("args") or []]
            if args[:1] == ["meh"]:
                # In a task: the handler may command mpv (Back stops it), and mpv's replies arrive
                # on the reader that is running this handler.
                task = asyncio.create_task(self.on_message(args[1:]), name=f"mpv-message-{args[1:2]}")
                self._messages.add(task)
                task.add_done_callback(self._messages.discard)

    async def _end_file(self, msg: dict[str, Any]) -> None:
        if msg.get("reason") == "error":
            self.error = str(msg.get("file_error") or "it didn't open")
        await self.end(stop_player=False, finished=msg.get("reason") == "eof")

    # ---- an upgrade landing mid-movie ----------------------------------------------------------
    # James, 2026-12-19: "that mid-movie stream swap ... build that". Radarr replaces the file the
    # moment a better copy is in, and deletes the old one (its recycle bin is off): the player loses
    # its file mid-movie. Plex's change notice (Daemon.on_library_change) brings us here first; a
    # file that ends early (_cut_short) is the fallback when that notice is late or missing.

    def _cut_short(self, msg: dict[str, Any]) -> bool:
        """An end-file that isn't the end of the movie: an error or an early EOF, mid-file."""
        if not self.loaded or not self.reports or self.item.get("type") == "clip" or self.transcode:
            return False
        if msg.get("reason") not in ("error", "eof"):
            return False
        return bool(self.duration_ms) and self.position_ms < WATCHED_AT * self.duration_ms

    async def _rescue(self, msg: dict[str, Any]) -> None:
        try:
            meta = await self.server.metadata(self.rating_key, checkFiles=1)
            part, _ = part_streams(meta) if meta else (None, [])
            if part is None and meta and meta.get("Media"):
                # every copy gone, nothing new yet: Plex may not have looked (no notice reached it)
                await self.emit({"type": "playback", "state": "buffering", "why": "upgrade", **self.snapshot()})
                meta, part, _ = await self._await_replacement(self.rating_key)
            # our own file still there: a real error (the network, the file), not an upgrade
            if meta and part and part.get("id") != self.part_id and not self.ended:
                await self._swap(meta)
                return
        except Exception as e:
            log.warning("%s: no replacement for the file that went away: %s", self.rating_key, e)
        await self._end_file(msg)

    async def swap_if_replaced(self) -> bool:
        """Plex's library changed: if the file playing has a better copy now (or was replaced by
        one), carry on in it from the same second, same tracks. True if it swapped."""
        if self.ended or not self.loaded or not self.reports or self.item.get("type") == "clip" or self._swapping:
            return False
        try:
            meta = await self.server.metadata(self.rating_key, checkFiles=1)
            part, _ = part_streams(meta) if meta else (None, [])
            if not part or part.get("id") == self.part_id or self.ended or self._swapping:
                return False
            await self._swap(meta)
            return True
        except Exception as e:
            log.warning("%s: couldn't switch to the new copy: %s", self.rating_key, e)
            return False

    async def _swap(self, meta: dict[str, Any]) -> None:
        part, streams = part_streams(meta)
        assert part is not None
        self._swapping = True
        try:
            self._keep = await self.kept_tracks()  # the tracks being watched, to pick again in the new file
            if self._entry_id is not None:
                self._replaced.add(self._entry_id)
            old = self.part_id
            self.part_id = part.get("id")
            self.streams = streams
            self.thumbs = part.get("indexes") == "sd"
            self.markers = normalize_markers(meta) or self.markers
            self.loaded = False
            self._first_pos = None
            self._stalled = True  # the picture holds until the new file moves (_moving says ready)
            if self.transcode:  # the converted stream was of the old file
                with contextlib.suppress(Exception):
                    await self.server.stop_transcode(self.transcode)
                self.transcode = None
            await self.emit({"type": "playback", "state": "buffering", "why": "upgrade", **self.snapshot()})
            res = await self.mpv.load(self.server.part_url(part["key"]), self.position_ms / 1000 or None, self.title)
            if isinstance(res, dict) and isinstance(res.get("playlist_entry_id"), int):
                self._entry_id = res["playlist_entry_id"]
            facts = media_facts(meta) or {}
            note = f"Now in {facts['resolution']}." if facts.get("resolution") else "Now playing the better copy."
            log.info("%s: upgraded mid-play, part %s -> %s at %d ms", self.rating_key, old, self.part_id, self.position_ms)
            await self.emit({"type": "playback", "state": "upgraded", "note": note, **self.snapshot()})
        finally:
            self._swapping = False

    async def _transcode(self) -> None:
        self.transcode = uuid.uuid4().hex
        try:
            url = self.server.transcode_url(self.rating_key, self.transcode, self.position_ms / 1000)
            # Plex's HLS starts at the offset already: mpv plays it from its own zero
            res = await self.mpv.load(url, None, self.title)
            if isinstance(res, dict) and isinstance(res.get("playlist_entry_id"), int):
                self._entry_id = res["playlist_entry_id"]
            await self.emit({"type": "playback", "state": "transcoding", **self.snapshot()})
        except Exception as e:
            log.warning("transcode fallback failed: %s", e)
            await self.end(stop_player=False)

    async def match_display(self) -> None:
        """The TV to the video's frame rate (Settings → Match frame rate). Playback waits while
        the TV re-syncs, so the first seconds aren't lost to a black screen."""
        if not self.display:
            return
        try:
            fps = await self.mpv.get("container-fps")
            if not isinstance(fps, (int, float)):
                return
            was_paused = self.paused
            self._settling = True
            try:
                if not was_paused:
                    await self.mpv.set("pause", True)
                if await self.display.match(float(fps)):
                    await asyncio.sleep(self.display.settle_s)
            finally:
                if not was_paused:
                    await self.mpv.set("pause", False)
                self._settling = False
        except Exception as e:
            log.warning("refresh-rate matching failed: %s", e)

    # ---- tracks ------------------------------------------------------------------------------

    async def setup_tracks(self) -> None:
        """Add Plex's sidecar subtitles, then pick the default subtitle (on) and audio."""
        await self.match_display()
        try:
            for s in self.streams:
                if s["kind"] == "subtitle" and s["external"] and s["key"]:
                    with contextlib.suppress(Exception):
                        await self.mpv.command("sub-add", self.server.stream_url(s["key"]), "auto",
                                               s["label"], s.get("language_code") or "")
            t = await self.tracks()
            sel_sub = next((s["id"] for s in self.streams if s["kind"] == "subtitle" and s["selected"]), None)
            sel_aud = next((s["id"] for s in self.streams if s["kind"] == "audio" and s["selected"]), None)
            sub = tr.pick_subtitle(t["subtitle"], self.sub_langs, sel_sub)
            if sub:
                await self.mpv.set("sid", sub["id"])
                await self.mpv.set("sub-visibility", True)
            aud = tr.pick_audio(t["audio"], sel_aud)
            if aud:
                await self.mpv.set("aid", aud["id"])
            if self._keep is not None:  # mid-movie upgrade: what was on before, where the new file has it
                keep, self._keep = self._keep, None
                a = next((x for x in t["audio"] if keep["audio"] and x["language"] == keep["audio"]), None)
                if a:
                    await self.mpv.set("aid", a["id"])
                if keep["subtitle"] is None:
                    await self.mpv.set("sid", "no")
                elif s := next((x for x in t["subtitle"] if [x["language"], x["forced"]] == list(keep["subtitle"])), None):
                    await self.mpv.set("sid", s["id"])
                    await self.mpv.set("sub-visibility", True)
            await self.emit({"type": "tracks", "id": self.rating_key, **(await self.tracks())})
        except Exception as e:
            log.warning("track setup failed: %s", e)

    async def kept_tracks(self) -> dict[str, Any] | None:
        """The audio and subtitles on now, by language (and forced), to pick again in another file
        or after a restart: setup_tracks applies them as `_keep`."""
        try:
            t = await self.tracks()
        except Exception:
            return None
        aud = next((a for a in t["audio"] if a["selected"]), None)
        sub = next((s for s in t["subtitle"] if s["selected"]), None)
        return {"audio": aud["language"] if aud else None,
                "subtitle": [sub["language"], sub["forced"]] if sub else None}

    async def tracks(self) -> dict[str, list[dict[str, Any]]]:
        track_list = await self.mpv.get("track-list") or []
        return tr.merge(track_list, self.streams)

    async def set_track(self, kind: str, track_id: int | None) -> None:
        """Switch audio or subtitle (None = subtitles off) and remember it in Plex."""
        if kind == "audio":
            if track_id is None:
                raise ValueError("audio can't be turned off")
            await self.mpv.set("aid", track_id)
        elif kind == "subtitle":
            await self.mpv.set("sid", track_id if track_id is not None else "no")
            if track_id is not None:
                await self.mpv.set("sub-visibility", True)
        else:
            raise ValueError(f"unknown track kind {kind!r}")
        if self.part_id is None:
            return
        chosen = next((t for t in (await self.tracks())[kind] if t["id"] == track_id), None)
        plex_id = chosen["plex_id"] if chosen else (0 if kind == "subtitle" and track_id is None else None)
        if plex_id is None:
            return
        try:
            if kind == "audio":
                await self.server.select_streams(self.part_id, audio=plex_id)
            else:
                await self.server.select_streams(self.part_id, subtitle=plex_id)
        except Exception as e:
            log.warning("couldn't save the track choice in Plex: %s", e)

    # ---- skip intro / credits ----------------------------------------------------------------

    def current_marker(self) -> dict[str, Any] | None:
        pos = self.position_ms
        return next((m for m in self.markers if m["start_ms"] - SKIP_LEAD_MS <= pos < m["end_ms"] - SKIP_LEAD_MS), None)

    async def skip(self) -> bool:
        """Past the intro or credits we're in. Credits that run to the end end the video: it
        counts as watched, as it would at the end of the file."""
        m = self.current_marker()
        if not m:
            return False
        if m["final"] or m["end_ms"] >= self.duration_ms - SKIP_LEAD_MS:
            await self.mpv.seek(100, "absolute-percent")
        else:
            await self.mpv.seek(m["end_ms"] / 1000, "absolute")
        return True

    # ---- reporting ---------------------------------------------------------------------------

    async def _report(self, state: str) -> None:
        if not self.duration_ms or not self.reports:
            return
        try:
            await self.server.report_timeline(self.rating_key, state, self.position_ms, self.duration_ms)
        except Exception as e:
            log.warning("timeline report failed: %s", e)

    async def _report_loop(self) -> None:
        while not self.ended:
            await asyncio.sleep(REPORT_EVERY_S)
            if not self.paused:
                await self._report("playing")

    async def end(self, stop_player: bool = True, finished: bool = False) -> None:
        if self.ended:
            return
        self.ended = True
        self.finished = finished
        if finished and self.auto_next and self._next_task and not self._next_task.done():
            with contextlib.suppress(Exception):  # still looking the next episode up: give it a moment
                await asyncio.wait_for(asyncio.shield(self._next_task), 3)
        # Tell the UI first, so it is back on the screen it came from before mpv's window closes.
        await self.emit({"type": "playback", "state": "stopping", **self.snapshot()})
        for task in (self._reporter, self._setup, self._next_task):
            if task and not task.done():
                task.cancel()
                with contextlib.suppress(asyncio.CancelledError):
                    await task
        opened = self.loaded or self._entry_id is not None  # not stopped on the loading screen
        if opened:  # stopped before mpv had the file: Plex keeps its resume point as it was
            await self._report("stopped")
        if self.transcode:
            with contextlib.suppress(Exception):
                await self.server.stop_transcode(self.transcode)
        is_extra = self.item.get("type") == "clip"  # trailers and featurettes don't get watch state
        if self.reports and opened and not is_extra and (finished or (self.duration_ms and self.position_ms >= WATCHED_AT * self.duration_ms)):
            with contextlib.suppress(Exception):
                await self.server.scrobble(self.rating_key)
        self.mpv.off_event(self._on_event)
        if stop_player and self.mpv.connected:
            with contextlib.suppress(Exception):
                for obs in (OBS_TIME, OBS_PAUSE, OBS_SEEK, OBS_CACHE):
                    await self.mpv.command("unobserve_property", obs)
                await self.mpv.stop()
        await self.emit({"type": "playback", "state": "ended", **self.snapshot()})
