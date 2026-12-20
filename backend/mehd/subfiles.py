"""Subtitles built into a video, copied out to a file beside it, so scene and quote search can read
them: Plex won't hand over a subtitle that's inside the file (501), only one beside it.

Runs only on the box that can read Plex's files (the media host), and only with
MEH_SUBTITLE_FILES=1 there. For each episode and movie with an English (or unlabelled) text
subtitle built in and no text subtitle file beside it, ffmpeg copies the track to "<name>.en.srt",
one file at a time at low priority, and Plex is asked to look at the item again. Shows first, then
movies, the ones watched most lately first. Both read the same disks, so it waits while Plex is
streaming anything (and stops a copy under way when streaming starts), and an MKV is read at
50 MB/s at most: a MEH. box playing straight from Plex doesn't show up as a Plex stream. What's done or failed is kept in
state/subtitle-files.json; the library is looked over again every 6 hours for new arrivals.
"""
from __future__ import annotations

import asyncio
import contextlib
import json
import logging
import os
import shutil
import time
from pathlib import Path
from typing import Any

from .scenes import TEXT_CODECS, english_text_file, parse_subtitles

log = logging.getLogger(__name__)

AGAIN_S = 6 * 3600
BUSY_WAIT_S = 300
WATCH_S = 30
MIN_CUES = 20
STOPPED = "failed: ffmpeg 255"  # what a copy cut short by a restart was once kept as
RATE = 50 * 1024 * 1024  # bytes a second read from an MKV, leaving room for a 4K stream from the same disks
CHUNK = 4 * 1024 * 1024


def built_in(meta: dict[str, Any]) -> list[tuple[str, int]]:
    """(file, stream index) for each part with an English or unlabelled text subtitle built in,
    when no text subtitle file is beside it yet. A forced track (only the foreign bits) won't do."""
    if english_text_file(meta):
        return []
    out = []
    for media in meta.get("Media", []):
        for part in media.get("Part", []):
            tracks = [st for st in part.get("Stream", [])
                      if st.get("streamType") == 3 and not st.get("key") and st.get("index") is not None
                      and str(st.get("codec") or "").lower() in TEXT_CODECS
                      and st.get("languageCode") in ("eng", None) and not st.get("forced")]
            tracks.sort(key=lambda st: (st.get("languageCode") != "eng", "sdh" in str(st.get("title") or "").lower()))
            if tracks and part.get("file"):
                out.append((part["file"], int(tracks[0]["index"])))
    return out


def beside(video: str) -> Path:
    return Path(video).with_suffix(".en.srt")


class SubtitleFiles:
    def __init__(self, d: Any, state_path: Path, ffmpeg: str = "ffmpeg", rate: float = RATE):
        self.d, self.path, self.ffmpeg, self.rate = d, state_path, ffmpeg, rate
        self.done: dict[str, str] = {}  # video file -> what happened ("copied", "failed: ...")
        self.now: str | None = None
        self.pending = 0
        self._task: asyncio.Task | None = None
        with contextlib.suppress(OSError, ValueError):
            # a copy cut short by a restart isn't a failure: it's tried again
            self.done = {k: v for k, v in json.loads(self.path.read_text()).items() if not v.startswith(STOPPED)}

    def start(self) -> None:
        if shutil.which(self.ffmpeg):
            self._task = asyncio.create_task(self._loop(), name="subtitle-files")
        else:
            log.warning("subtitle files: no ffmpeg here")

    async def close(self) -> None:
        if self._task:
            self._task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await self._task

    def status(self) -> dict[str, Any]:
        copied = sum(1 for v in self.done.values() if v == "copied")
        return {"copied": copied, "failed": len(self.done) - copied, "waiting": self.pending, "now": self.now}

    def _keep(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.path.with_suffix(".tmp")
        tmp.write_text(json.dumps(self.done, indent=0))
        os.replace(tmp, self.path)

    async def _loop(self) -> None:
        await asyncio.sleep(60)  # let the box settle after a start
        while True:
            try:
                await self.pass_once()
            except asyncio.CancelledError:
                raise
            except Exception:
                log.exception("subtitle files: pass failed")
            await asyncio.sleep(AGAIN_S)

    async def _items(self) -> list[str]:
        """Rating keys of every episode, then every movie; the ones watched most lately first."""
        server = self.d.server
        keys: list[str] = []
        sections = sorted(await server.sections(), key=lambda s: s["type"] != "show")
        for s in sections:
            show = s["type"] == "show"
            mc = await server._get(f"/library/sections/{s['id']}/all", type=2 if show else 1, sort="lastViewedAt:desc")
            for m in mc.get("Metadata", []):
                if show:
                    keys += [str(e["ratingKey"]) for e in await server.all_leaves(str(m["ratingKey"]))]
                else:
                    keys.append(str(m["ratingKey"]))
        return keys

    async def _streaming(self) -> bool:
        """Plex is streaming to some app, or this box is playing something."""
        session = getattr(self.d, "session", None)
        if session is not None and not getattr(session, "ended", True):
            return True
        with contextlib.suppress(Exception):
            mc = await self.d.server._get("/status/sessions")
            return int(mc.get("size") or 0) > 0
        return False

    @staticmethod
    async def _feed(video: str, stdin: asyncio.StreamWriter, rate: float) -> None:
        """The file into ffmpeg at `rate` bytes a second at most."""
        started, sent = time.monotonic(), 0
        f = await asyncio.to_thread(open, video, "rb")
        try:
            while chunk := await asyncio.to_thread(f.read, CHUNK):
                stdin.write(chunk)
                await stdin.drain()
                sent += len(chunk)
                ahead = sent / rate - (time.monotonic() - started)
                if ahead > 0:
                    await asyncio.sleep(ahead)
        except (BrokenPipeError, ConnectionResetError):
            pass  # ffmpeg stopped reading (it failed, or was stopped)
        finally:
            f.close()
            with contextlib.suppress(Exception):
                stdin.close()

    async def pass_once(self) -> int:
        """One look over the library; returns how many files were written."""
        if self.d.server is None:
            return 0
        keys = await self._items()
        work: list[tuple[str, str, int]] = []
        for rk in keys:
            with contextlib.suppress(Exception):
                meta = await self.d.server.metadata(rk) or {}
                for video, index in built_in(meta):
                    if video not in self.done and os.path.exists(video):
                        work.append((rk, video, index))
        self.pending = len(work)
        log.info("subtitle files: %d to copy out of %d items", len(work), len(keys))
        written = 0
        for rk, video, index in work:
            while await self._streaming():
                await asyncio.sleep(BUSY_WAIT_S)
            self.now = Path(video).name
            result = await self.copy(video, index)
            self.now = None
            if result == "busy":
                continue  # Plex started streaming mid-copy: next pass picks it up
            self.done[video] = result
            self._keep()
            self.pending -= 1
            if result == "copied":
                written += 1
                with contextlib.suppress(Exception):
                    await self.d.server.refresh_item(rk)
            else:
                log.info("subtitle files: %s: %s", Path(video).name, result)
        return written

    async def copy(self, video: str, index: int) -> str:
        """Copies one built-in track to "<name>.en.srt" beside the video: "copied", "busy" when
        Plex started streaming meanwhile, or "failed: why"."""
        dest = beside(video)
        if dest.exists():
            return "copied"
        tmp = self.path.parent / "subtitle-copy.srt"
        tmp.parent.mkdir(parents=True, exist_ok=True)
        tmp.unlink(missing_ok=True)
        limit = 3600.0
        # An MKV can be read front to back from a pipe, so it's fed at a capped rate; anything else
        # (an MP4 may keep its index at the end) is read by ffmpeg itself.
        piped = video.lower().endswith(".mkv")
        cmd = [self.ffmpeg, "-v", "error", "-y", "-threads", "1", *(["-i", "pipe:0"] if piped else ["-nostdin", "-i", video]),
               "-map", f"0:{index}", "-c:s", "srt", str(tmp)]
        if shutil.which("ionice"):
            cmd = ["ionice", "-c3", *cmd]
        if shutil.which("nice"):
            cmd = ["nice", "-n", "15", *cmd]
        proc = await asyncio.create_subprocess_exec(*cmd, stdout=asyncio.subprocess.DEVNULL,
                                                    stderr=asyncio.subprocess.PIPE,
                                                    stdin=asyncio.subprocess.PIPE if piped else asyncio.subprocess.DEVNULL)
        feeder = asyncio.ensure_future(self._feed(video, proc.stdin, self.rate)) if piped and proc.stdin else None
        with contextlib.suppress(OSError):
            limit = os.path.getsize(video) / self.rate * 2 + 300
        started = time.monotonic()
        waiter = asyncio.ensure_future(proc.wait())
        try:
            while True:
                done, _ = await asyncio.wait({waiter}, timeout=WATCH_S)
                if done:
                    break
                if await self._streaming():
                    return "busy"
                if time.monotonic() - started > limit:
                    return "failed: took too long"
        finally:
            if proc.returncode is None:
                proc.kill()
                with contextlib.suppress(Exception):
                    await proc.wait()
            if feeder:
                feeder.cancel()
                with contextlib.suppress(asyncio.CancelledError, Exception):
                    await feeder
            if proc.returncode != 0:
                tmp.unlink(missing_ok=True)
        err = (await proc.stderr.read()).decode(errors="replace").strip() if proc.stderr else ""
        if proc.returncode == 255 or (proc.returncode or 0) < 0:
            return "busy"  # stopped by a signal (mehd restarting): tried again on the next pass
        if proc.returncode != 0:
            return f"failed: ffmpeg {proc.returncode}: {err[-200:]}"
        try:
            text = tmp.read_text(encoding="utf-8", errors="replace")
        except OSError as e:
            return f"failed: {e}"
        if len(parse_subtitles(text)) < MIN_CUES:
            tmp.unlink(missing_ok=True)
            return "failed: hardly any lines"
        part = dest.with_name(dest.name + ".part")
        try:
            shutil.copyfile(tmp, part)
            os.replace(part, dest)
        except OSError as e:
            part.unlink(missing_ok=True)
            return f"failed: {e}"
        finally:
            tmp.unlink(missing_ok=True)
        return "copied"
