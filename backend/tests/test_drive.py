import asyncio
import json

import httpx
import pytest

from mehd import drive as drive_mod
from mehd.drive import Drive, Sender, SendError, file_name
from mehd.google import NotSignedIn

KB = 1024
SIZE = 5 * 256 * KB + 1000
MOVIE = bytes(i * 7 % 251 for i in range(SIZE))


class Google:
    """Drive's side: a folder, a resumable upload, and whatever goes wrong with it."""

    def __init__(self):
        self.files = {}
        self.uploads = {}
        self.quota = {"limit": str(10**12), "usage": "0"}
        self.trouble = []  # answers to give instead, first come first served
        self.puts = 0

    def __call__(self, req: httpx.Request) -> httpx.Response:
        host, path = req.url.host, req.url.path
        if host == "oauth2.googleapis.com":
            return httpx.Response(200, json={"access_token": "acc", "expires_in": 3600})
        if host == "plex":
            first, last = (int(x) for x in req.headers["range"][6:].split("-"))
            return httpx.Response(206, content=MOVIE[first:last + 1], headers={"content-range": f"bytes {first}-{last}/{SIZE}"})
        assert req.headers["authorization"] == "Bearer acc" and "Token" not in str(req.url)
        if path == "/drive/v3/about":
            return httpx.Response(200, json={"storageQuota": self.quota, "user": {"emailAddress": "me@example.com"}})
        if path == "/drive/v3/files" and req.method == "POST":
            fid = f"f{len(self.files)}"
            self.files[fid] = json.loads(req.content)
            return httpx.Response(200, json={"id": fid})
        if path == "/drive/v3/files":
            assert "appProperties has { key='meh' and value='sends' }" in req.url.params["q"]
            return httpx.Response(200, json={"files": [{"id": i} for i, f in self.files.items() if "appProperties" in f]})
        if path.startswith("/drive/v3/files/"):
            fid = path.rsplit("/", 1)[1]
            return httpx.Response(200, json={"id": fid, "trashed": False}) if fid in self.files else httpx.Response(404)
        if path == "/upload/drive/v3/files" and req.method == "POST":
            uid = f"u{len(self.uploads)}"
            self.uploads[uid] = {"meta": json.loads(req.content), "size": int(req.headers["x-upload-content-length"]), "got": b""}
            return httpx.Response(200, headers={"location": f"https://www.googleapis.com/upload/{uid}"})
        up = self.uploads.get(path.rsplit("/", 1)[1])
        if up is None:
            return httpx.Response(404)
        if req.method == "DELETE":
            return httpx.Response(499)
        span = req.headers["content-range"]
        assert "transfer-encoding" not in req.headers and int(req.headers["content-length"]) == len(req.content)
        if span.startswith("bytes */"):
            pass
        else:
            self.puts += 1
            if self.trouble:
                got, answer = self.trouble.pop(0)
                up["got"] += req.content[:got]
                return answer
            start = int(span[6:].split("-")[0])
            assert start == len(up["got"])
            up["got"] += req.content
        if len(up["got"]) == up["size"]:
            fid = f"f{len(self.files)}"
            self.files[fid] = up["meta"]
            return httpx.Response(200, json={"id": fid})
        return httpx.Response(308, headers={"range": f"bytes=0-{len(up['got']) - 1}"} if up["got"] else {})


class Box:
    """As much of the Daemon as the Sender uses."""

    def __init__(self, google, tmp_path, monkeypatch, saved=None):
        monkeypatch.setattr(drive_mod, "CHUNK", 256 * KB)
        monkeypatch.setattr(drive_mod, "RETRY_S", (0,))
        self.saved = saved if saved is not None else {"refresh_token": "ref"}
        self.said = []
        self.http = httpx.AsyncClient(transport=httpx.MockTransport(google))
        self.events = self.server = self
        self.sender = Sender(self, Drive(self.http, "cid", "sec", load=lambda: self.saved or None, save=self.save), tmp_path,
                             "Dad", "From MEH.")

    def save(self, t):
        self.saved = t or {}

    async def broadcast(self, e):
        self.said.append(e)

    async def metadata(self, key):
        kind = "episode" if key == "9" else "movie"
        return {"type": kind, "title": "Face/Off", "year": 1997,
                "Media": [{"Part": [{"key": f"/library/parts/{key}/file.mkv", "file": "/m/faceoff.x265.mkv", "size": SIZE}]}]}

    async def read_part(self, key, start, length):
        return await self.http.get(f"http://plex{key}", headers={"Range": f"bytes={start}-{start + length - 1}"})

    async def finish(self):
        await asyncio.wait_for(self.sender._task, 10)


@pytest.fixture
def google():
    return Google()


async def test_a_movie_goes_to_mehs_folder_whole(google, tmp_path, monkeypatch):
    b = Box(google, tmp_path, monkeypatch)
    await b.sender.send("1")
    assert b.sender.view()["items"][0]["state"] in ("waiting", "sending")
    await b.finish()
    up, = google.uploads.values()
    assert up["got"] == MOVIE and google.puts == 6
    folder, = [i for i, f in google.files.items() if f.get("name") == "From MEH."]
    assert up["meta"] == {"name": "Face-Off (1997).mkv", "parents": [folder]} and b.saved["folder"] == folder
    assert b.said[-1]["done"] == {"title": "Face/Off", "state": "sent", "error": None}
    assert b.sender.view()["items"][0]["progress"] == 1
    # asked again: it's there already; gone from Drive: it goes again
    await b.sender.send("1")
    assert len(google.uploads) == 1
    del google.files[b.sender.items["1"]["file_id"]]
    await b.sender.send("1")
    await b.finish()
    assert len(google.uploads) == 2 and len([f for f in google.files.values() if "appProperties" in f]) == 1


async def test_a_break_goes_on_from_what_google_has(google, tmp_path, monkeypatch):
    google.trouble = [(256 * KB, httpx.Response(503)), (100 * KB, httpx.Response(500))]  # got it, then half of one
    b = Box(google, tmp_path, monkeypatch)
    await b.sender.send("1")
    await b.finish()
    assert next(iter(google.uploads.values()))["got"] == MOVIE and b.sender.items["1"]["state"] == "sent"


async def test_a_restart_carries_on_and_an_expired_upload_starts_over(google, tmp_path, monkeypatch):
    google.uploads["u0"] = {"meta": {"name": "x"}, "size": SIZE, "got": MOVIE[:512 * KB]}
    items = [{"id": "1", "title": "A", "name": "A.mkv", "size": SIZE, "part": "/library/parts/1/file.mkv", "sent": 256 * KB,
              "state": "sending", "uri": "https://www.googleapis.com/upload/u0"},
             {"id": "2", "title": "B", "name": "B.mkv", "size": SIZE, "part": "/library/parts/2/file.mkv", "sent": 256 * KB,
              "state": "waiting", "uri": "https://www.googleapis.com/upload/gone"}]
    (tmp_path / "sends.json").write_text(json.dumps({"items": items}))
    b = Box(google, tmp_path, monkeypatch)
    b.sender.start()
    await b.finish()
    assert google.uploads["u0"]["got"] == MOVIE and google.puts == 4 + 6
    assert [i["state"] for i in b.sender.items.values()] == ["sent", "sent"]


async def test_what_cant_be_sent_says_why(google, tmp_path, monkeypatch):
    b = Box(google, tmp_path, monkeypatch)
    with pytest.raises(SendError, match="Only movies"):
        await b.sender.send("9")
    google.quota = {"limit": "2000000", "usage": "1500000"}
    with pytest.raises(SendError, match="Not enough room in Google Drive: this is 0.0 GB and 0.0 GB is free"):
        await b.sender.send("1")
    google.quota = {}
    google.trouble = [(0, httpx.Response(403, json={"error": {"errors": [{"reason": "storageQuotaExceeded"}], "message": "full"}}))]
    await b.sender.send("1")
    await b.finish()
    assert b.sender.items["1"]["error"] == "Google Drive is full." and b.said[-1]["done"]["state"] == "failed"
    b.saved = {}
    with pytest.raises(NotSignedIn):
        await b.sender.send("1")


async def test_cancel_stops_it_and_the_next_one_goes(google, tmp_path, monkeypatch):
    b = Box(google, tmp_path, monkeypatch)
    hold = asyncio.Event()
    read = b.sender._read

    async def slow(it, start, length):
        if it["id"] == "1":
            await hold.wait()
        return await read(it, start, length)

    b.sender._read = slow
    await b.sender.send("1")
    await b.sender.send("2")
    await asyncio.sleep(0.05)
    assert b.sender.items["1"]["state"] == "sending"
    assert await b.sender.cancel("1") and not await b.sender.cancel("1")
    await b.finish()
    assert list(b.sender.items) == ["2"] and b.sender.items["2"]["state"] == "sent"


async def test_a_slow_upload_reads_plex_at_full_speed_and_keeps_to_the_pace(google, tmp_path, monkeypatch):
    """Plex hangs up on a slow reader (2026-12-20): the pace is Google's side only."""
    b = Box(google, tmp_path, monkeypatch)
    b.sender.rate = 4e6
    began = asyncio.get_running_loop().time()
    await b.sender.send("1")
    await b.finish()
    assert asyncio.get_running_loop().time() - began > 0.6 * SIZE / 4e6
    assert next(iter(google.uploads.values()))["got"] == MOVIE


async def test_the_part_is_read_without_the_token_in_the_address():
    from mehd.plex.client import ClientIdentity, PlexServer

    seen = []

    def plex(req):
        seen.append(req)
        return httpx.Response(206, content=b"x" * 10, headers={"content-range": "bytes 5-14/99"})

    async with httpx.AsyncClient(transport=httpx.MockTransport(plex)) as http:
        r = await PlexServer(http, "http://plex", "tok", ClientIdentity("id", "box")).read_part("/library/parts/1/file.mkv", 5, 10)
    assert len(r.content) == 10 and seen[0].headers["range"] == "bytes=5-14" and seen[0].headers["x-plex-token"] == "tok"
    assert "tok" not in str(seen[0].url)


def test_the_log_never_has_a_secret():
    import logging

    from mehd.health import NoSecrets

    def logged(msg, *args, exc=None):
        rec = logging.LogRecord("httpx", logging.INFO, "f", 1, msg, args, exc)
        assert NoSecrets().filter(rec)
        return logging.Formatter("%(message)s").format(rec)

    url = httpx.URL("https://g/upload?fields=id&upload_id=SECRET1&session_crd=SECRET2")
    line = logged('HTTP Request: %s %s "%s"', "PUT", url, "OK")
    assert "SECRET" not in line and "fields=id" in line and line.startswith("HTTP Request: PUT https://g/upload")
    assert logged("GET /part?X-Plex-Token=SECRET3") == "GET /part?X-Plex-Token=…"
    try:
        raise RuntimeError("for url 'https://g/?upload_id=SECRET4'")
    except RuntimeError as e:
        assert "SECRET" not in logged("couldn't send", exc=(type(e), e, e.__traceback__))


def test_names():
    assert file_name({"title": "Alien: Romulus", "year": 2024}, {"container": "mp4"}) == "Alien- Romulus (2024).mp4"


def test_the_api_needs_someone_to_send_to_and_a_sign_in(tmp_path, plex_transport):
    from .test_app import linked_client

    transport, _ = plex_transport
    with linked_client(tmp_path / "a", transport) as c:
        assert c.get("/api/send").json()["available"] is False
        assert c.post("/api/send/127876").status_code == 404
    with linked_client(tmp_path / "b", transport, send_to="Dad", google_client_id="cid", google_client_secret="sec") as c:
        s = c.get("/api/send").json()
        assert s["available"] and not s["connected"] and s["to"] == "Dad" and s["folder"] == "From MEH." and s["items"] == []
        r = c.post("/api/send/127876")
        assert r.status_code == 403 and "Settings" in r.json()["detail"]
        assert c.post("/api/send/link/x").status_code in (404, 405)
