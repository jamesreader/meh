"""Send a movie to someone's Google Drive folder (James, 2026-12-20: "I want to connect meh so I can
hit a button on a movie I'm watching and have it start uploading the file to that folder").

Drive is signed in to TV-style (mehd/google.py) with the one Drive scope Google allows a TV:
drive.file, which only ever sees what MEH. made itself. So MEH. makes its own folder once; it can
be renamed, shared, or moved into any other folder and MEH. still finds it by its id.

The file goes straight from Plex to Drive in Google's resumable chunks, nothing kept on this box.
One at a time, in the order they were asked for; where each is is kept in state_dir/sends.json, so
a restart (a deploy) carries on from the last chunk Google has.
"""

import asyncio
import contextlib
import logging
import mimetypes
import re
import time
from collections.abc import AsyncIterator
from pathlib import Path
from typing import Any

import httpx

from .google import GoogleSignIn, NotSignedIn
from .state import StateStore

log = logging.getLogger(__name__)

FILES = "https://www.googleapis.com/drive/v3/files"
ABOUT = "https://www.googleapis.com/drive/v3/about"
UPLOAD = "https://www.googleapis.com/upload/drive/v3/files"
FOLDER = "application/vnd.google-apps.folder"
MARK = {"key": "meh", "value": "sends"}  # on MEH.'s folder, so the other box finds the same one
CHUNK = 16 * 1024 * 1024  # a multiple of 256 KiB, as Google wants
PIECE = 64 * 1024  # how finely a chunk is paced
TELL_EVERY_S = 2.0
RETRY_S = (2, 5, 15, 30, 60)  # then every 60 s
GIVE_UP = 60  # tries in a row with nothing getting through: about an hour
KEEP = 50  # finished ones remembered


class SendError(Exception):
    """Why it can't be sent, in words for the TV."""


def _reason(r: httpx.Response) -> str:
    with contextlib.suppress(ValueError, AttributeError, TypeError, LookupError):
        e = r.json()["error"]
        return " ".join(str(x.get("reason")) for x in e.get("errors") or []) + " " + str(e.get("message") or "")
    return ""


def _check(r: httpx.Response) -> httpx.Response:
    """Google's refusals that trying again won't fix, as a SendError; the rest as httpx raises them."""
    if r.status_code == 403:
        why = _reason(r)
        if "accessNotConfigured" in why or "has not been used" in why:
            log.warning("Google Drive: %s", why)
            raise SendError("The Google Drive API isn't turned on for MEH.'s Google project yet.")
        if "storageQuota" in why:
            raise SendError("Google Drive is full.")
    r.raise_for_status()
    return r


class Drive(GoogleSignIn):
    SCOPE = "https://www.googleapis.com/auth/drive.file"

    async def _json(self, method: str, url: str, **kw: Any) -> dict[str, Any]:
        r = _check(await self.request(method, url, **kw))
        return r.json() if r.content else {}

    async def whoami(self) -> str | None:
        me = (await self._json("GET", ABOUT, params={"fields": "user(displayName,emailAddress)"})).get("user") or {}
        return me.get("emailAddress") or me.get("displayName")

    async def free(self) -> int | None:
        """Bytes left; None: no limit."""
        q = (await self._json("GET", ABOUT, params={"fields": "storageQuota(limit,usage)"})).get("storageQuota") or {}
        return int(q["limit"]) - int(q.get("usage") or 0) if q.get("limit") else None

    async def exists(self, file_id: str) -> bool:
        r = await self.request("GET", f"{FILES}/{file_id}", params={"fields": "id,trashed"})
        if r.status_code == 404:
            return False
        return not _check(r).json().get("trashed")

    async def folder(self, name: str) -> str:
        """MEH.'s folder in Drive: the one it made before (here or on another box), else a new one."""
        have = (self._load() or {}).get("folder")
        if have and await self.exists(have):
            return have
        found = (await self._json("GET", FILES, params={
            "q": f"mimeType='{FOLDER}' and trashed=false and appProperties has "
                 f"{{ key='{MARK['key']}' and value='{MARK['value']}' }}", "fields": "files(id)"})).get("files") or []
        fid = found[0]["id"] if found else (await self._json("POST", FILES, params={"fields": "id"}, json={
            "name": name, "mimeType": FOLDER, "appProperties": {MARK["key"]: MARK["value"]}}))["id"]
        self._save({**(self._load() or {}), "folder": fid})
        return fid

    async def open_upload(self, name: str, size: int, folder: str) -> str:
        """Start a resumable upload: the address its chunks go to (good for a week)."""
        mime = mimetypes.guess_type(name)[0] or "application/octet-stream"
        r = _check(await self.request("POST", UPLOAD, params={"uploadType": "resumable", "fields": "id"},
                                      headers={"X-Upload-Content-Type": mime, "X-Upload-Content-Length": str(size)},
                                      json={"name": name, "parents": [folder]}))
        return r.headers["location"]

    async def put(self, uri: str, total: int, start: int = 0, length: int = 0,
                  body: AsyncIterator[bytes] | None = None) -> tuple[int, str | None]:
        """One chunk, or (no body) just ask: how many bytes Google has, and the file's id once it has
        them all. LookupError: the upload has expired."""
        span = f"bytes {start}-{start + length - 1}/{total}" if body is not None else f"bytes */{total}"
        r = await self.request("PUT", uri, headers={"Content-Range": span, "Content-Length": str(length)},
                               content=body if body is not None else b"", timeout=httpx.Timeout(60, write=120, read=120))
        if r.status_code == 308:
            m = re.fullmatch(r"bytes=0-(\d+)", r.headers.get("range", ""))
            return (int(m.group(1)) + 1 if m else 0), None
        if r.status_code in (404, 410):
            raise LookupError("the upload has expired")
        return total, _check(r).json().get("id")


def file_name(meta: dict[str, Any], part: dict[str, Any]) -> str:
    """"Superman (2025).mkv", whatever the file is called on disk."""
    ext = Path(part.get("file") or "").suffix or f".{part.get('container') or 'mkv'}"
    year = f" ({meta['year']})" if meta.get("year") else ""
    return re.sub(r'[\\/:*?"<>|]+', "-", str(meta.get("title") or "Movie")).strip() + year + ext


def gb(n: float) -> str:
    return f"{n / 1e9:.1f} GB"


class Sender:
    """The movies being sent. `d` is the Daemon: its Plex server, its HTTP client, its events."""

    def __init__(self, d: Any, drive: Drive, state_dir: Path, to: str, folder: str, mbps: float | None = None):
        self.d, self.drive, self.to, self.folder_name = d, drive, to, folder
        self.rate = mbps * 1e6 / 8 if mbps else None  # bytes a second, so the house can still use the internet
        self.store = StateStore(state_dir, "sends.json")
        self.items: dict[str, dict[str, Any]] = {i["id"]: i for i in self.store.get("items") or []}
        self.speed = 0.0  # bytes a second, lately
        self._task: asyncio.Task | None = None
        self._told = 0.0

    # ---- what the UI sees --------------------------------------------------------------------

    @staticmethod
    def waiting(it: dict[str, Any]) -> bool:
        return it["state"] in ("waiting", "sending")

    def view(self) -> dict[str, Any]:
        def one(it: dict[str, Any]) -> dict[str, Any]:
            left = int((it["size"] - it["sent"]) / self.speed) if it["state"] == "sending" and self.speed else None
            return {"id": it["id"], "title": it["title"], "state": it["state"], "size": it["size"],
                    "progress": it["sent"] / it["size"] if it["size"] else 0, "left_s": left, "error": it.get("error")}
        return {"available": self.drive.configured, "connected": self.drive.signed_in, "to": self.to,
                "folder": self.folder_name, "account": (self.drive.profile() or {}).get("name"),
                "linking": self.drive.pending is not None, "items": [one(it) for it in self.items.values()]}

    async def _tell(self, done: dict[str, Any] | None = None) -> None:
        self._told = time.monotonic()
        await self.d.events.broadcast({"type": "send", "done": done and {
            "title": done["title"], "state": done["state"], "error": done.get("error")}, **self.view()})

    def _save(self) -> None:
        old = [i for i, it in self.items.items() if not self.waiting(it)]
        for i in old[:-KEEP]:
            del self.items[i]
        self.store.update(items=list(self.items.values()))

    # ---- asking ------------------------------------------------------------------------------

    def start(self) -> None:
        """Carry on with what's waiting (mehd just started, or something was just added)."""
        if self.drive.signed_in and any(self.waiting(it) for it in self.items.values()) and (
                self._task is None or self._task.done()):
            self._task = asyncio.create_task(self._run(), name="drive-sends")

    async def close(self) -> None:
        if self._task and not self._task.done():
            self._task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await self._task

    async def send(self, rating_key: str) -> dict[str, Any]:
        """Queue a movie. Already on its way, or already in the folder: it stays as it is."""
        if not self.drive.signed_in:
            raise NotSignedIn()
        have = self.items.get(rating_key)
        if have and (self.waiting(have) or (have["state"] == "sent" and await self.drive.exists(have["file_id"]))):
            return have
        meta = await self.d.server.metadata(rating_key)
        if not meta or meta.get("type") != "movie":
            raise SendError("Only movies can be sent.")
        part = next((p for m in meta.get("Media") or [] for p in m.get("Part") or [] if p.get("key") and p.get("size")), None)
        if part is None:
            raise SendError("Plex has no file for this one.")
        size = int(part["size"])
        free = await self.drive.free()
        ahead = sum(it["size"] - it["sent"] for it in self.items.values() if self.waiting(it))
        if free is not None and free < size + ahead:
            raise SendError(f"Not enough room in Google Drive: this is {gb(size)} and {gb(max(0, free - ahead))} is free.")
        self.items.pop(rating_key, None)  # last in line
        it = self.items[rating_key] = {"id": rating_key, "title": meta.get("title") or "Movie", "name": file_name(meta, part),
                                       "size": size, "part": part["key"], "sent": 0, "state": "waiting", "uri": None}
        log.info("sending %s (%s) to Google Drive", it["name"], gb(size))
        self._save()
        self.start()
        await self._tell()
        return it

    async def cancel(self, rating_key: str) -> bool:
        it = self.items.get(rating_key)
        if not it or not self.waiting(it):
            return False
        await self.close()
        del self.items[rating_key]
        if it.get("uri"):  # an unfinished upload never shows in Drive; this frees it now, not in a week
            with contextlib.suppress(Exception):
                await self.drive.request("DELETE", it["uri"], headers={"Content-Length": "0"})
        self._save()
        self.start()
        await self._tell()
        return True

    # ---- sending -----------------------------------------------------------------------------

    async def _run(self) -> None:
        while it := next((i for i in self.items.values() if self.waiting(i)), None):
            it["state"] = "sending"
            self.speed = 0.0
            try:
                it["file_id"] = await self._upload(it)
                it.update(state="sent", sent=it["size"], uri=None)
                log.info("sent %s to Google Drive", it["name"])
            except NotSignedIn:  # revoked: it waits for the next sign-in
                it["state"] = "waiting"
                self._save()
                await self._tell({**it, "state": "failed", "error": "Google Drive needs signing in to again."})
                return
            except Exception as e:  # noqa: BLE001 - this one fails, the rest still go
                log.warning("couldn't send %s: %s", it["name"], e)
                it.update(state="failed", error=str(e) if isinstance(e, SendError) else "The upload kept failing.", uri=None)
            self._save()
            await self._tell(it)

    async def _upload(self, it: dict[str, Any]) -> str:
        fails = 0
        asked = False  # does Google agree on how much it has?
        known = 0  # how much Google had when it last said
        while True:
            try:
                if not it.get("uri"):
                    it["uri"] = await self.drive.open_upload(it["name"], it["size"], await self.drive.folder(self.folder_name))
                    it["sent"], asked = 0, True
                    self._save()
                if asked:
                    n = min(CHUNK, it["size"] - it["sent"])
                    start, data = it["sent"], await self._read(it, it["sent"], n)
                    have, done = await self.drive.put(it["uri"], it["size"], start, n, self._paced(it, start, data))
                else:  # after a restart or a break: go on from what Google has
                    have, done = await self.drive.put(it["uri"], it["size"])
                    asked = True
                if have > known or done:  # more of it is there: the connection works
                    fails = 0
                it["sent"] = known = have
                self._save()
                if done:
                    return done
            except (NotSignedIn, SendError):
                raise
            except LookupError:
                it["uri"] = None
            except httpx.HTTPError as e:
                fails += 1
                if fails >= GIVE_UP:
                    raise
                log.info("sending %s: %s %s; trying again", it["name"], type(e).__name__, str(e)[:120])
                self.speed, asked = 0.0, False
                await asyncio.sleep(RETRY_S[min(fails, len(RETRY_S)) - 1])

    async def _read(self, it: dict[str, Any], start: int, length: int) -> bytes:
        """`length` bytes of the movie from Plex."""
        r = await self.d.server.read_part(it["part"], start, length)
        total = r.headers.get("content-range", "").rpartition("/")[2]
        if r.status_code == 404 or (r.status_code == 206 and total != str(it["size"])):
            raise SendError("The file changed while it was being sent. Send it again.")
        if r.status_code != 206 or len(r.content) != length:
            raise httpx.ReadError(f"Plex answered {r.status_code}, {len(r.content)} bytes of {length}")
        return r.content

    async def _paced(self, it: dict[str, Any], start: int, data: bytes) -> AsyncIterator[bytes]:
        """The chunk in pieces, at no more than the set pace, telling the UI as it goes."""
        began = time.monotonic()
        for out in range(0, len(data), PIECE):
            if self.rate and (early := out / self.rate - (time.monotonic() - began)) > 0:
                await asyncio.sleep(early)
            yield data[out:out + PIECE]
            done = min(out + PIECE, len(data))
            it["sent"] = start + done
            took = time.monotonic() - began
            if took > 1:
                self.speed = done / took
            if time.monotonic() - self._told >= TELL_EVERY_S:
                await self._tell()
