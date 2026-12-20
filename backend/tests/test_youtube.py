import asyncio
import json

import httpx

from mehd.player import Mpv
from mehd.youtube import GoogleAccount, ParkThumbs, TrailerPark, WatchLater, YouTube, YouTubeSession, normalize_video
from mehd.youtube.trailers import is_trailer, parse_title

from .conftest import FakeMpv
from .test_playback import until


def entry(i, title, secs=150, **kw):
    return {"id": f"vid{i:08d}", "title": title, "duration": secs, "channel": "Studio", "view_count": 1_234_567,
            "thumbnails": [{"url": f"https://i.ytimg.com/vi/x{i}/hq720.jpg?sqp=1", "width": 1280, "height": 720}], **kw}


def fake_extract(pages):
    calls = []

    async def extract(url, limit):
        calls.append(url)
        for prefix, entries in pages.items():
            if url.startswith(prefix):
                return {"entries": entries[:limit]}
        return {"entries": []}

    return extract, calls


def test_a_video_is_a_card():
    v = normalize_video(entry(1, "Dune: Part Three | Official Trailer", channel_id="UCabc", timestamp=None))
    assert v["source"] == "youtube" and v["type"] == "video" and v["duration_ms"] == 150_000
    assert v["still"] == "https://i.ytimg.com/vi/vid00000001/hq720.jpg"  # its own 16:9, no signed query
    # crops of the 4:3 one and ones YouTube is testing need their signed query: never those
    for odd in ("hqdefault.jpg?sqp=-oaym&rs=AOn", "hq720_custom_3.jpg?sqp=1&rs=2", "../img/no_thumbnail.jpg"):
        t = [{"url": f"https://i.ytimg.com/vi/vid00000002/{odd}", "width": 336, "height": 188}]
        assert normalize_video(entry(2, "A", thumbnails=t))["still"] == "https://i.ytimg.com/vi/vid00000002/hq720.jpg"
    big = [{"url": "https://i.ytimg.com/vi/vid00000003/maxresdefault.jpg", "width": 1920, "height": 1080}]
    assert normalize_video(entry(3, "B", thumbnails=big))["still"] == "https://i.ytimg.com/vi/vid00000003/maxresdefault.jpg"
    assert v["subtitle"] == "Studio · 1.2M views"


async def test_search_skips_live_and_shorts_ids_and_caches():
    extract, calls = fake_extract({"ytsearch": [entry(1, "A trailer"), entry(2, "Live now", live_status="is_live"),
                                                {"id": "UCnotavideo", "title": "a channel", "ie_key": "YoutubeTab"}]})
    yt = YouTube(extract)
    assert [v["title"] for v in await yt.search("x", 5)] == ["A trailer"]
    gone, _ = fake_extract({":ytwatchlater": [entry(5, "[Deleted video]"), entry(6, "[Private video]"), entry(7, "Kept")]})
    assert [v["title"] for v in await YouTube(gone)._list(":ytwatchlater", 5)] == ["Kept"]
    # History has no channel names from yt-dlp: looked up once per video, then remembered
    asked = []
    async def owners(ids):
        asked.append(ids)
        return {"vid00000008": "Lex Fridman"}
    hist, _ = fake_extract({":ythistory": [entry(8, "Talk", channel=None, view_count=None), entry(9, "Other", channel=None, view_count=None)]})
    hy = YouTube(hist, owners)
    got = await hy._list(":ythistory", 5)
    assert [(v["channel"], v["subtitle"]) for v in got] == [("Lex Fridman", "Lex Fridman"), ("", "")]
    hy._cache.clear()
    await hy._list(":ythistory", 5)
    assert asked == [["vid00000008", "vid00000009"], ["vid00000009"]]  # Lex's is remembered
    await yt.search("x", 5)
    assert calls == ["ytsearch5:x"]  # cached
    # nothing found (his feeds with stale cookies come back empty) isn't kept: fresh cookies show at once
    await yt.channel("UCempty", 5)
    await yt.channel("UCempty", 5)
    assert calls[1:] == ["https://www.youtube.com/channel/UCempty/videos"] * 2


async def test_title_page_videos_are_about_the_title():
    extract, _ = fake_extract({"ytsearch8:": [entry(1, "Dune: Part Three | Official Trailer"), entry(2, "Some other movie trailer")],
                               "ytsearch6:": [entry(3, "Dune Part Three review"), entry(1, "Dune: Part Three | Official Trailer")]})
    vids = await YouTube(extract).for_title("Dune: Part Three", 2026)
    assert [v["id"] for v in vids] == ["vid00000001", "vid00000003"]  # no drift, no repeats


def test_trailer_titles():
    assert parse_title("THE THING (1982) Trailer") == ("THE THING", 1982)
    assert parse_title("28 Years Later: The Bone Temple – Official Trailer (2026)") == ("28 Years Later: The Bone Temple", 2026)
    assert is_trailer(normalize_video(entry(1, "Sinners | Official Trailer")))
    assert not is_trailer(normalize_video(entry(2, "Sinners Trailer REACTION")))
    assert not is_trailer(normalize_video(entry(3, "Sinners | Official Trailer", secs=3600)))  # not a trailer's length


async def test_trailer_park_never_repeats_and_names_what_plays():
    results = [entry(i, f"Movie {i} | Official Trailer") for i in range(5)] + [entry(9, "Movie 1 trailer breakdown")]

    async def search(q, size, newest=False):
        return [normalize_video(e) for e in results]

    async def match(name, year):
        return {"state": "get", "key": "movie:tmdb:1", "title": name} if name == "Movie 2" else None

    park = TrailerPark("horror", search, match)
    seen = []
    while (v := await park.advance()) is not None:
        seen.append(v["id"])
        if v["title"].startswith("Movie 2"):
            assert park.view()["match"] == {"state": "get", "key": "movie:tmdb:1", "title": "Movie 2"}
    assert sorted(seen) == [f"vid{i:08d}" for i in range(5)]  # every trailer once; the breakdown never


async def test_park_tiles_show_a_trailer_from_their_own_search():
    asked = []

    async def search(q, size, newest=False):
        asked.append((q, size, newest))
        await asyncio.sleep(0)
        if "horror" in q:
            return [normalize_video(e) for e in (entry(8, "Scary reaction video"), entry(3, "Hush | Official Trailer"))]
        if "1980s" in q:
            raise RuntimeError("yt-dlp fell over")
        return []

    thumbs = ParkThumbs(search)
    # the horror tile asked for twice at once: one search, and the first real trailer's picture
    got = await asyncio.gather(thumbs.find("horror"), thumbs.find("horror"))
    assert got == ["https://i.ytimg.com/vi/vid00000003/hq720.jpg"] * 2

    # the 1280×720 picture if YouTube has it for the trailer, else the 320×180 one every video has
    grab = [normalize_video(entry(4, "Hush | Official Trailer", thumbnails=[{"url": "https://i.ytimg.com/vi/vid00000004/hq2.jpg", "width": 480, "height": 270}]))]

    async def grab_only(q, size, newest=False):
        return grab

    async def yes(url):
        return True

    async def no(url):
        return False

    assert await ParkThumbs(grab_only, yes).find("horror") == "https://i.ytimg.com/vi/vid00000004/hq720.jpg"
    assert await ParkThumbs(grab_only, no).find("horror") == "https://i.ytimg.com/vi/vid00000004/mqdefault.jpg"
    assert len([a for a in asked if "horror" in a[0]]) == 1
    # the same search Trailer Park plays, so starting the channel finds it in YouTube's cache
    park = TrailerPark("horror", search, lambda *a: asyncio.sleep(0))
    await park.fill()
    assert asked[-1] == asked[0]
    assert await thumbs.find("80s") is None  # a failed search: no picture, the tile keeps its colours
    assert await thumbs.find("comedy") is None  # nothing found
    n = len(asked)
    await thumbs.find("80s")
    assert len(asked) == n  # not asked again straight away


async def test_watch_later_is_ours(tmp_path):
    from mehd.state import StateStore
    later = WatchLater(StateStore(tmp_path))
    later.add(normalize_video(entry(1, "One")))
    later.add(normalize_video(entry(2, "Two")))
    later.add(normalize_video(entry(1, "One")))
    assert [v["id"] for v in later.items()] == ["vid00000001", "vid00000002"]  # newest first, once
    later.remove("vid00000001")
    assert not later.has("vid00000001") and later.has("vid00000002")


async def test_google_tv_sign_in_and_write_actions():
    saved = {}
    polls = {"n": 0}
    seen = []

    def handler(req: httpx.Request) -> httpx.Response:
        seen.append((req.method, req.url.path, dict(req.url.params)))
        body = dict(httpx.QueryParams(req.content.decode())) if req.method == "POST" and req.url.host == "oauth2.googleapis.com" else {}
        if req.url.path == "/device/code":
            assert body["scope"] == "https://www.googleapis.com/auth/youtube"
            return httpx.Response(200, json={"device_code": "dev", "user_code": "ABCD-EFGH", "verification_url": "https://www.google.com/device",
                                             "expires_in": 1800, "interval": 5})
        if req.url.path == "/token" and body.get("grant_type", "").endswith("device_code"):
            polls["n"] += 1
            if polls["n"] < 2:
                return httpx.Response(428, json={"error": "authorization_pending"})
            return httpx.Response(200, json={"access_token": "acc", "refresh_token": "ref", "expires_in": 3600})
        assert req.headers["authorization"] == "Bearer acc"
        if req.url.path == "/youtube/v3/channels":
            return httpx.Response(200, json={"items": [{"snippet": {"title": "James"}}]})
        if req.url.path == "/youtube/v3/subscriptions" and req.method == "GET":
            return httpx.Response(200, json={"items": []})
        return httpx.Response(204)

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as http:
        g = GoogleAccount(http, "cid", "secret", load=lambda: saved.get("t"), save=lambda t: saved.__setitem__("t", t))
        code = await g.start_link()
        assert code == {"code": "ABCD-EFGH", "url": "https://www.google.com/device", "expires_in": 1800}
        states = []

        async def done(s):
            states.append(s)

        async def no_sleep(_):
            pass

        await g.wait_for_link(done, sleep=no_sleep)
        assert states == ["linked"] and saved["t"] == {"refresh_token": "ref", "channel_title": "James"}
        assert g.signed_in and g.profile() == {"name": "James"}
        await g.rate("vid00000001", "like")
        await g.subscribe("UCabc", True)
        assert ("POST", "/youtube/v3/videos/rate", {"id": "vid00000001", "rating": "like"}) in seen
        assert ("POST", "/youtube/v3/subscriptions", {"part": "snippet"}) in seen
        g.sign_out()
        assert not g.signed_in


async def test_a_youtube_video_plays_on_our_player_with_sponsorblock(tmp_path):
    events = []

    async def emit(e):
        events.append(e)

    def sponsorblock(req: httpx.Request) -> httpx.Response:
        assert req.url.host == "sponsor.ajay.app" and req.url.params["videoID"] == "vid00000001"
        return httpx.Response(200, json=[{"category": "sponsor", "segment": [30.0, 60.0]},
                                         {"category": "outro", "segment": [140.0, 150.0]}])

    async with FakeMpv(tmp_path / "mpv.sock") as fake, httpx.AsyncClient(transport=httpx.MockTransport(sponsorblock)) as http:
        mpv = Mpv(tmp_path / "mpv.sock", spawn=False)
        s = YouTubeSession(mpv, None, emit, http=http, sponsorblock="auto")
        await s.start("vid00000001", video=normalize_video(entry(1, "A video")))
        assert fake.sent("loadfile")[0][1] == "https://www.youtube.com/watch?v=vid00000001"
        assert "av01" in fake.props["ytdl-format"] and fake.props["ytdl-format"].startswith("bv*[vcodec!^=av01]")
        assert "+ba[protocol^=m3u8]" in fake.props["ytdl-format"]  # the TV client's https audio can 403
        assert fake.props["ytdl-raw-options"] == ""  # no cookies here: nothing marked watched
        await until(lambda: len(s.markers) == 2)
        assert [m["type"] for m in s.markers] == ["sponsor", "credits"]
        # in the sponsor segment: skipped on its own (auto); the outro waits for Skip
        await fake.send({"event": "property-change", "id": 101, "name": "time-pos", "data": 31.0})
        await until(lambda: any(c[0] == "seek" for c in fake.commands))
        assert [c for c in fake.commands if c[0] == "seek"][0][1] == 60.0
        await fake.send({"event": "end-file", "reason": "eof", "playlist_entry_id": 1})
        await until(lambda: s.ended)
        await mpv.close(quit_player=False)
    assert events[-1]["state"] == "ended" and not events[-1]["continuing"]  # nothing queued: back to MEH.


async def test_the_daemon_runs_trailer_park_until_it_runs_out():
    from mehd.app import Daemon

    sent, played = [], []

    class Events:
        async def broadcast(self, e):
            sent.append(e)

    class Park:
        queue = [{"id": "vid00000002"}]

        async def advance(self):
            return self.queue.pop(0) if self.queue else None

    d = Daemon.__new__(Daemon)
    d.events, d._next_play, d.park, d.row_queue = Events(), None, Park(), None

    async def play_youtube(vid, video=None, row=None):
        played.append(vid)

    async def show(app):
        sent.append({"show": app})
        return True

    d.play_youtube, d.show = play_youtube, show
    nxt = {"type": "playback", "state": "ended", "continuing": True, "next": {"source": "youtube", "id": "vid00000002"}}
    await d.on_playback(nxt)
    await d._next_play
    assert played == ["vid00000002"]
    await d.on_playback(nxt)
    await d._next_play
    assert d.park is None and sent[-1] == {"show": "meh"} and sent[-2]["continuing"] is False


async def test_a_video_that_wont_open_is_tried_once_more_with_hls_streams(tmp_path):
    from mehd.youtube.client import YTDL_FALLBACK

    events = []

    async def emit(e):
        events.append(e)

    async with FakeMpv(tmp_path / "mpv.sock") as fake, httpx.AsyncClient() as http:
        mpv = Mpv(tmp_path / "mpv.sock", spawn=False)
        s = YouTubeSession(mpv, None, emit, http=http, sponsorblock="off")
        await s.start("vid00000001", video=normalize_video(entry(1, "A video")))
        # a 403 on the TV client's audio: mpv gives up on the file before loading it
        await fake.send({"event": "end-file", "reason": "error", "file_error": "loading failed",
                         "playlist_entry_id": 1})
        await until(lambda: len(fake.sent("loadfile")) == 2)
        assert fake.props["ytdl-format"] == YTDL_FALLBACK and not s.ended
        # it fails again: now the session ends (back to MEH.)
        await fake.send({"event": "end-file", "reason": "error", "playlist_entry_id": 2})
        await until(lambda: s.ended)
        await mpv.close(quit_player=False)


def test_stale_cookies_never_leave_the_youtube_tab_empty(tmp_path, plex_transport):
    from .test_app import linked_client

    class StaleYouTube:
        signed_in = True  # a cookies file is there...

        async def feed(self, name, limit):
            raise RuntimeError("Sign in to confirm you're not a bot")  # ...but YouTube no longer takes it

        async def search(self, q, limit, newest=False):
            return [normalize_video(entry(1, "Dune: Part Three | Official Trailer"))]

    async def nothing():
        return None

    transport, _ = plex_transport
    with linked_client(tmp_path, transport) as c:
        d = c.app.state.d
        d.youtube, d.park_thumbs.warm = StaleYouTube(), nothing
        rows = c.get("/api/youtube/home").json()["rows"]
        assert [r["id"] for r in rows] == ["yt.trailers"] and rows[0]["items"][0]["id"] == "vid00000001"



def v(n):
    return {"source": "youtube", "id": f"vid{n:08d}", "type": "video", "title": f"Video {n}"}


def test_a_row_is_a_queue_either_way():
    from mehd.youtube.queue import RowQueue
    q = RowQueue([v(1), v(2), v(3), {"source": "plex", "id": "9"}], "vid00000002")
    assert q.peek()["id"] == "vid00000003" and q.peek(-1)["id"] == "vid00000001"
    assert q.move(1)["id"] == "vid00000003" and q.move(1) is None and q.at == 2  # the row's end: stays
    assert q.move(-2)["id"] == "vid00000001" and q.move(-1) is None
    assert RowQueue([v(1)], "elsewhere00").peek()["id"] == "vid00000001"  # not in the row: next is its first


async def test_next_previous_and_autoplay_go_along_the_row_it_was_played_from():
    """James, 2026-12-19: "next and previous buttons in the player ... YouTube should be able to
    play another video right after the current one ends ... With a toggle"."""
    from mehd.app import Daemon
    from mehd.youtube.queue import RowQueue
    from mehd.youtube.session import YouTubeSession

    played = []

    class Events:
        async def broadcast(self, e):
            pass

    d = Daemon.__new__(Daemon)
    d.events, d._next_play, d.park = Events(), None, None
    d.row_queue = RowQueue([v(1), v(2), v(3)], "vid00000001")
    s = YouTubeSession.__new__(YouTubeSession)
    s.ended = False
    d.session = s

    async def play_youtube(vid, video=None, row=None):
        played.append((vid, row))

    d.play_youtube = play_youtube
    assert (await d.skip_to(1))["id"] == "vid00000002"
    assert (await d.skip_to(-1))["id"] == "vid00000001"
    assert await d.skip_to(-1) is None  # the row's start
    assert [p[0] for p in played] == ["vid00000002", "vid00000001"] and all(p[1] is d.row_queue for p in played)

    # a video ends with autoplay on: the next in the row, the row kept
    played.clear()
    await d.on_playback({"type": "playback", "state": "ended", "continuing": True, "next": v(2)})
    await d._next_play
    assert played == [("vid00000002", d.row_queue)]


async def test_a_video_keeps_its_row_through_a_deploy(tmp_path):
    """A deploy stops the video and plays it again: Next, Previous and autoplay still go along its row."""
    from mehd.app import Daemon
    from mehd.youtube.queue import RowQueue
    from mehd.youtube.session import YouTubeSession

    class Settings:
        state_dir = tmp_path

    class Events:
        sockets = {1}

    class Mpv:
        shell_socket = None

    d = Daemon.__new__(Daemon)
    d.settings, d.events, d.mpv, d.park = Settings(), Events(), Mpv(), None
    d.row_queue = RowQueue([v(1), v(2), v(3)], "vid00000002")
    s = YouTubeSession.__new__(YouTubeSession)
    s.ended, s.rating_key, s.title, s.item, s.position_ms, s.paused = False, "vid00000002", "Two", v(2), 60_000, False
    d.session = s

    async def stop_playback():
        d.session, d.row_queue = None, None

    played = []

    async def play_youtube(vid, video=None, at_ms=None, row=None):
        played.append((vid, at_ms, row))

    d.stop_playback, d.play_youtube = stop_playback, play_youtube
    held = await d.hold_for_deploy()
    assert [x["id"] for x in held["row"]] == ["vid00000001", "vid00000002", "vid00000003"]

    await d.resume_after_deploy(wait=0)
    (vid, at_ms, row), = played
    assert vid == "vid00000002" and at_ms == 55_000
    assert row.peek(1)["id"] == "vid00000003" and row.peek(-1)["id"] == "vid00000001"


async def test_next_and_previous_episode():
    from mehd.app import Daemon
    from mehd.playback import PlaybackSession

    d = Daemon.__new__(Daemon)
    d.park, d.row_queue = None, None
    s = PlaybackSession.__new__(PlaybackSession)
    s.ended, s.next, s.previous = False, {"id": "12"}, None
    d.session = s
    started = []

    async def play(key, resume=True, **kw):
        started.append((key, resume))

    d.play = play
    assert (await d.skip_to(1))["id"] == "12" and await d.skip_to(-1) is None
    assert started == [("12", True)]
