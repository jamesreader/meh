import asyncio

import httpx

from mehd.player import Mpv
from mehd.playback import PlaybackSession
from mehd.plex import ClientIdentity, PlexServer

from .conftest import EPISODES, GT_TRACKS, LOCAL, SERVER_TOKEN, FakeMpv

EPISODE_LAST = EPISODES[-1]

IDENT = ClientIdentity(client_id="meh-test", device_name="testbox")


async def until(cond, timeout=2.0):
    for _ in range(int(timeout / 0.01)):
        if cond():
            return
        await asyncio.sleep(0.01)
    raise AssertionError("condition never became true")


async def test_play_resume_subtitles_tracks_and_scrobble(tmp_path, plex_transport):
    transport, calls = plex_transport
    events, messages = [], []

    async def emit(e):
        events.append(e)

    async def on_message(args):
        messages.append(args)

    async with FakeMpv(tmp_path / "mpv.sock", [dict(t) for t in GT_TRACKS]) as fake, \
            httpx.AsyncClient(transport=transport) as http:
        mpv = Mpv(tmp_path / "mpv.sock", spawn=False)
        s = PlaybackSession(mpv, PlexServer(http, LOCAL, SERVER_TOKEN, IDENT), emit, on_message)
        await s.start("127876")
        assert s.snapshot()["thumbs"]  # Plex indexed this file: the scrub bar shows previews

        load = fake.sent("loadfile")[0]
        assert load[1] == f"{LOCAL}/library/parts/555/1700000000/file.mkv?X-Plex-Token={SERVER_TOKEN}"
        assert load[4].startswith("start=2561.890")  # resume from Plex's viewOffset
        assert ["set_property", "sid", "auto"] in fake.commands  # subtitles on from the first frame

        await fake.send({"event": "file-loaded", "playlist_entry_id": 1})
        await until(lambda: any(e.get("type") == "tracks" for e in events))
        # the Bazarr sidecar was added; Plex's selected full English subtitle (stream 5 = mpv sub 2) is on
        assert fake.sent("sub-add")[0][1].endswith("/library/streams/6?X-Plex-Token=tok-server")
        assert fake.props["sid"] == 2 and fake.props["aid"] == 1
        t = await s.tracks()
        assert [x["label"] for x in t["subtitle"]] == ["English Forced (SRT)", "English (SRT)", "English SDH (SRT External)"]

        # choosing the sidecar remembers it in Plex; turning subtitles off sends stream 0
        await s.set_track("subtitle", 3)
        await s.set_track("subtitle", None)
        await s.set_track("audio", 2)
        puts = [c.url.params for c in calls if c.method == "PUT"]
        assert [dict(p) for p in puts] == [
            {"allParts": "1", "subtitleStreamID": "6"}, {"allParts": "1", "subtitleStreamID": "0"},
            {"allParts": "1", "audioStreamID": "3"}]
        assert fake.props["sid"] == "no"

        # Menu on the remote inside mpv reaches mehd
        await fake.send({"event": "client-message", "args": ["meh", "controls"]})
        await until(lambda: messages == [["controls"]])

        # a late end-file from some earlier file doesn't end this session
        await fake.send({"event": "end-file", "reason": "stop", "playlist_entry_id": 0})
        await fake.send({"event": "property-change", "id": 101, "name": "time-pos", "data": 1000.0})
        await until(lambda: s.position_ms == 1_000_000)
        assert not s.ended

        await fake.send({"event": "end-file", "reason": "eof", "playlist_entry_id": 1})
        await until(lambda: s.ended)
        await mpv.close(quit_player=False)

    paths = [c.url.path for c in calls]
    assert paths.count("/:/scrobble") == 1  # finished at eof = watched, even short of 90 %
    assert events[-1]["state"] == "ended"


async def test_play_starts_playing_even_if_the_last_video_was_left_paused(tmp_path, plex_transport):
    transport, _ = plex_transport

    async def emit(e):
        pass

    async with FakeMpv(tmp_path / "mpv.sock", [dict(t) for t in GT_TRACKS]) as fake, \
            httpx.AsyncClient(transport=transport) as http:
        fake.props["pause"] = True  # paused before Back, or paused by the Plex flip
        mpv = Mpv(tmp_path / "mpv.sock", spawn=False)
        s = PlaybackSession(mpv, PlexServer(http, LOCAL, SERVER_TOKEN, IDENT), emit, emit)
        await s.start("127876")
        assert fake.props["pause"] is False
        # unpaused before the load, so the resume point's first frame is already playing
        assert fake.commands.index(["set_property", "pause", False]) < fake.commands.index(fake.sent("loadfile")[0])
        assert fake.sent("loadfile")[0][4].startswith("start=2561.890")
        assert not s.paused
        await mpv.close(quit_player=False)


async def test_extras_play_from_the_start_and_leave_watch_state_alone(tmp_path, plex_transport):
    transport, calls = plex_transport

    async def emit(e):
        pass

    async with FakeMpv(tmp_path / "mpv.sock") as fake, httpx.AsyncClient(transport=transport) as http:
        mpv = Mpv(tmp_path / "mpv.sock", spawn=False)
        s = PlaybackSession(mpv, PlexServer(http, LOCAL, SERVER_TOKEN, IDENT), emit)
        await s.start("70001")
        assert fake.sent("loadfile")[0][4] == "force-media-title=Building the Track"
        await fake.send({"event": "end-file", "reason": "eof", "playlist_entry_id": 1})
        await until(lambda: s.ended)
        await mpv.close(quit_player=False)
    assert "/:/scrobble" not in [c.url.path for c in calls]


async def test_back_in_mpv_stops_right_away_and_reports_where(tmp_path, plex_transport):
    """Back stops like Plex: the stopped timeline carries the position (for Resume), the UI hears
    "stopping" before "ended", and stopping mpv from inside its own event doesn't stall."""
    transport, calls = plex_transport
    events = []

    async def emit(e):
        events.append(e)

    async with FakeMpv(tmp_path / "mpv.sock", [dict(t) for t in GT_TRACKS]) as fake, \
            httpx.AsyncClient(transport=transport) as http:
        mpv = Mpv(tmp_path / "mpv.sock", spawn=False)
        session: list[PlaybackSession] = []

        async def on_message(args):  # what mehd does with Back
            if args == ["back"]:
                await session[0].end()

        s = PlaybackSession(mpv, PlexServer(http, LOCAL, SERVER_TOKEN, IDENT), emit, on_message)
        session.append(s)
        await s.start("127876")
        await fake.send({"event": "property-change", "id": 101, "name": "time-pos", "data": 1234.5})
        await until(lambda: s.position_ms == 1_234_500)

        loop = asyncio.get_running_loop()
        t0 = loop.time()
        await fake.send({"event": "client-message", "args": ["meh", "back"]})
        await until(lambda: s.ended and events[-1].get("state") == "ended", timeout=1.0)
        assert loop.time() - t0 < 1.0  # not waiting out mpv's reply timeout
        assert fake.sent("stop")
        await mpv.close(quit_player=False)

    states = [e["state"] for e in events if e.get("type") == "playback"]
    assert states[-2:] == ["stopping", "ended"]
    stopped = [c.url.params for c in calls if c.url.path == "/:/timeline" and c.url.params.get("state") == "stopped"]
    assert stopped and stopped[-1]["time"] == "1234500"
    assert "/:/scrobble" not in [c.url.path for c in calls]  # stopped early: not watched


async def test_skip_intro_and_credits(tmp_path, plex_transport):
    transport, _ = plex_transport

    async def emit(e):
        pass

    async with FakeMpv(tmp_path / "mpv.sock", [dict(t) for t in GT_TRACKS]) as fake, \
            httpx.AsyncClient(transport=transport) as http:
        mpv = Mpv(tmp_path / "mpv.sock", spawn=False)
        s = PlaybackSession(mpv, PlexServer(http, LOCAL, SERVER_TOKEN, IDENT), emit)
        await s.start("127876")
        # intro and credits in play order; Plex's ad markers aren't ours
        assert [(m["type"], m["final"]) for m in s.snapshot()["markers"]] == [("intro", False), ("credits", True)]

        s.position_ms = 60_000  # nowhere near a marker: nothing to skip
        assert await s.skip() is False
        s.position_ms = 119_500  # Skip shows a moment before the intro starts
        assert s.current_marker()["type"] == "intro"
        assert await s.skip() is True
        assert fake.sent("seek")[-1][1:] == [180.0, "absolute"]
        s.position_ms = 179_500  # the last second of it: too late to bother
        assert s.current_marker() is None

        s.position_ms = 7_900_000  # final credits: to the end, which ends the video as watched
        assert await s.skip() is True
        assert fake.sent("seek")[-1][1:] == [100, "absolute-percent"]
        await mpv.close(quit_player=False)


async def test_an_episode_played_to_the_end_continues_with_the_next(tmp_path, plex_transport):
    transport, _ = plex_transport
    events = []

    async def emit(e):
        events.append(e)

    async with FakeMpv(tmp_path / "mpv.sock", []) as fake, httpx.AsyncClient(transport=transport) as http:
        mpv = Mpv(tmp_path / "mpv.sock", spawn=False)
        server = PlexServer(http, LOCAL, SERVER_TOKEN, IDENT)
        s = PlaybackSession(mpv, server, emit)
        await s.start("901")  # Homestead S1E4
        await until(lambda: s.next is not None)
        assert s.next["id"] == "955" and s.snapshot()["continuing"] is False
        await fake.send({"event": "end-file", "reason": "eof", "playlist_entry_id": 1})
        await until(lambda: s.ended)
        ended = [e for e in events if e.get("state") in ("stopping", "ended")]
        assert all(e["continuing"] and e["next"]["id"] == "955" for e in ended)

        # Back (a stop, not the end of the file) doesn't roll on; neither does the last episode
        s2 = PlaybackSession(mpv, server, emit)
        await s2.start("901")
        await until(lambda: s2.next is not None)
        await s2.end()
        assert s2.snapshot()["continuing"] is False
        assert await server.next_episode({**EPISODE_LAST, "type": "episode"}) is None
        await mpv.close(quit_player=False)


async def test_the_daemon_starts_the_next_episode_and_lets_go_if_it_cant():
    from mehd.app import Daemon

    sent, played = [], []

    class Events:
        async def broadcast(self, e):
            sent.append(e)

    d = Daemon.__new__(Daemon)
    d.events, d._next_play = Events(), None

    async def play(rk, resume=True):
        played.append(rk)
        if rk == "bad":
            raise LookupError(rk)

    async def show(app):
        sent.append({"show": app})
        return True

    d.play, d.show = play, show
    await d.on_playback({"type": "playback", "state": "ended", "continuing": True, "next": {"id": "955"}})
    await d._next_play
    assert played == ["955"] and {"show": "meh"} not in sent  # straight on: MEH. isn't brought up in between

    await d.on_playback({"type": "playback", "state": "ended", "continuing": True, "next": {"id": "bad"}})
    await d._next_play
    assert sent[-2] == {"type": "playback", "state": "ended", "id": "bad", "continuing": False}
    assert sent[-1] == {"show": "meh"}


async def test_audio_settings_quiet_osd_and_frame_rate(tmp_path, plex_transport):
    transport, _ = plex_transport
    events = []

    async def emit(e):
        events.append(e)

    class Matcher:
        settle_s = 0
        calls: list[float] = []

        async def match(self, fps):
            self.calls.append(fps)
            return 23.98

    async with FakeMpv(tmp_path / "mpv.sock", [dict(t) for t in GT_TRACKS]) as fake, \
            httpx.AsyncClient(transport=transport) as http:
        fake.props["container-fps"] = 23.976
        mpv = Mpv(tmp_path / "mpv.sock", spawn=False)
        matcher = Matcher()
        s = PlaybackSession(mpv, PlexServer(http, LOCAL, SERVER_TOKEN, IDENT), emit,
                            display=matcher, passthrough="ddp", channels="5.1")
        await s.start("127876")
        assert fake.props["audio-spdif"] == "ac3,eac3" and fake.props["audio-channels"] == "5.1"
        assert fake.props["osd-level"] == 0  # MEH. draws the controls; mpv draws nothing
        await fake.send({"event": "file-loaded", "playlist_entry_id": 1})
        await until(lambda: any(e.get("type") == "tracks" for e in events))
        assert matcher.calls == [23.976]
        # paused while the TV re-synced, then playing again; the UI never heard of that pause
        pauses = [c[2] for c in fake.sent("set_property") if c[1] == "pause"]
        assert pauses[-2:] == [True, False]
        await fake.send({"event": "property-change", "id": 102, "name": "pause", "data": True})
        await asyncio.sleep(0.05)
        await s.end()


async def test_direct_play_failure_falls_back_to_plex_transcoding(tmp_path, plex_transport):
    transport, calls = plex_transport
    events = []

    async def emit(e):
        events.append(e)

    async with FakeMpv(tmp_path / "mpv.sock", [dict(t) for t in GT_TRACKS]) as fake, \
            httpx.AsyncClient(transport=transport) as http:
        mpv = Mpv(tmp_path / "mpv.sock", spawn=False)
        s = PlaybackSession(mpv, PlexServer(http, LOCAL, SERVER_TOKEN, IDENT), emit)
        await s.start("127876")
        await fake.send({"event": "end-file", "reason": "error", "file_error": "unrecognized file format",
                         "playlist_entry_id": 1})
        await until(lambda: any(e.get("state") == "transcoding" for e in events))
        url = fake.sent("loadfile")[-1][1]
        assert "/video/:/transcode/universal/start.m3u8?" in url
        assert "path=%2Flibrary%2Fmetadata%2F127876" in url and "offset=2561" in url  # from the resume point
        assert not s.ended and s.snapshot()["transcoding"]
        # a second failure (the converted stream, mpv's entry 2) ends it rather than looping
        await fake.send({"event": "end-file", "reason": "error", "playlist_entry_id": 2})
        await until(lambda: s.ended)
        assert any(c.url.path == "/video/:/transcode/universal/stop" for c in calls)


async def test_loading_screen_events_first_frame_seeks_and_stalls(tmp_path, plex_transport):
    """The UI's loading screen: "loading" before mpv gets the file, "ready" on the first real
    frame (not when loadfile returns), and "buffering"/"ready" around seeks and network stalls."""
    transport, _ = plex_transport
    events = []

    async def emit(e):
        events.append(e)

    def states():
        return [e["state"] for e in events if e.get("type") == "playback"]

    async with FakeMpv(tmp_path / "mpv.sock", [dict(t) for t in GT_TRACKS]) as fake, \
            httpx.AsyncClient(transport=transport) as http:
        mpv = Mpv(tmp_path / "mpv.sock", spawn=False)
        s = PlaybackSession(mpv, PlexServer(http, LOCAL, SERVER_TOKEN, IDENT), emit)
        await s.start("127876")
        assert states() == ["loading", "started"]
        assert events[0]["title"] == "Gran Turismo" and events[0]["item"]["backdrop"] and events[0]["loading"]
        assert ["observe_property", 103, "seeking"] in fake.commands
        assert ["observe_property", 104, "paused-for-cache"] in fake.commands

        await fake.send({"event": "file-loaded", "playlist_entry_id": 1})
        # the start's own seek to the resume point: time-pos jumps, but there's no picture yet
        await fake.send({"event": "property-change", "id": 103, "name": "seeking", "data": True})
        await fake.send({"event": "property-change", "id": 101, "name": "time-pos", "data": 0.0})
        await fake.send({"event": "property-change", "id": 101, "name": "time-pos", "data": 2561.9})
        await fake.send({"event": "property-change", "id": 103, "name": "seeking", "data": False})
        await asyncio.sleep(0.05)
        assert "ready" not in states() and "buffering" not in states() and s.snapshot()["loading"]

        await fake.send({"event": "playback-restart"})
        await until(lambda: "ready" in states())
        assert not s.snapshot()["loading"]

        # a seek: buffering until the picture moves again; then a network stall
        await fake.send({"event": "property-change", "id": 103, "name": "seeking", "data": True})
        await until(lambda: states()[-1] == "buffering")
        assert events[-1]["why"] == "seek"
        await fake.send({"event": "playback-restart"})
        await fake.send({"event": "property-change", "id": 103, "name": "seeking", "data": False})
        await until(lambda: states()[-1] == "ready")
        await fake.send({"event": "property-change", "id": 104, "name": "paused-for-cache", "data": True})
        await until(lambda: states()[-1] == "buffering")
        assert events[-1]["why"] == "cache"
        await fake.send({"event": "property-change", "id": 104, "name": "paused-for-cache", "data": False})
        await until(lambda: states()[-1] == "ready")
        assert states().count("ready") == 3 and states().count("buffering") == 2

        await s.end()
        await mpv.close(quit_player=False)

    # no playback-restart from this file: time-pos moving on its own counts as the first frame
    events.clear()
    async with FakeMpv(tmp_path / "mpv2.sock", []) as fake, httpx.AsyncClient(transport=transport) as http:
        mpv = Mpv(tmp_path / "mpv2.sock", spawn=False)
        s2 = PlaybackSession(mpv, PlexServer(http, LOCAL, SERVER_TOKEN, IDENT), emit)
        await s2.start("127876", resume=False)
        await fake.send({"event": "file-loaded", "playlist_entry_id": 1})
        await fake.send({"event": "property-change", "id": 101, "name": "time-pos", "data": 0.0})
        await fake.send({"event": "property-change", "id": 101, "name": "time-pos", "data": 0.1})
        await asyncio.sleep(0.05)
        assert "ready" not in states()
        await fake.send({"event": "property-change", "id": 101, "name": "time-pos", "data": 0.4})
        await until(lambda: "ready" in states())
        await s2.end()
        await mpv.close(quit_player=False)


async def test_a_file_that_wont_open_ends_with_its_error(tmp_path, plex_transport):
    transport, _ = plex_transport
    events = []

    async def emit(e):
        events.append(e)

    async with FakeMpv(tmp_path / "mpv.sock", []) as fake, httpx.AsyncClient(transport=transport) as http:
        mpv = Mpv(tmp_path / "mpv.sock", spawn=False)
        from mehd.youtube.session import YouTubeSession
        s = YouTubeSession(mpv, PlexServer(http, LOCAL, SERVER_TOKEN, IDENT), emit, http=http, sponsorblock="off")
        await s.start("dQw4w9WgXcQ")
        s._retried = True  # past the HLS retry
        await fake.send({"event": "end-file", "reason": "error", "file_error": "loading failed", "playlist_entry_id": 1})
        await until(lambda: s.ended)
        ended = [e for e in events if e.get("state") == "ended"][-1]
        assert ended["error"] == "loading failed" and not ended["loading"]
        await mpv.close(quit_player=False)


async def test_back_on_the_loading_screen_cancels_the_play(tmp_path):
    """Back while Plex is still answering: the session ends, mpv never gets the file, Plex's
    resume point is left alone, and /api/play says it was stopped (not a failure)."""
    from mehd.app import Daemon
    from mehd.playback import Cancelled

    from .conftest import fake_plex

    calls: list[httpx.Request] = []
    plain = fake_plex(calls)
    gate = asyncio.Event()

    async def slow(req: httpx.Request) -> httpx.Response:
        if req.url.path.startswith("/library/metadata/127876") and not req.url.path.endswith("children"):
            await gate.wait()
        return plain(req)

    events = []

    class Events:
        async def broadcast(self, e):
            events.append(e)

    async with FakeMpv(tmp_path / "mpv.sock", []) as fake, httpx.AsyncClient(transport=httpx.MockTransport(slow)) as http:
        d = Daemon.__new__(Daemon)
        d.events, d._next_play, d.park, d.session = Events(), None, None, None
        d.last_played = 0.0
        d.mpv = Mpv(tmp_path / "mpv.sock", spawn=False)
        d.server = PlexServer(http, LOCAL, SERVER_TOKEN, IDENT)

        class Prefs:
            def get(self, k):
                return {"subtitle_languages": ["en"], "match_frame_rate": False, "audio_passthrough": "off",
                        "audio_channels": "auto"}[k]

        class Display:
            async def restore(self):
                return False

        class Switcher:
            def front(self):
                return "meh"

        d.prefs, d.display, d.switcher = Prefs(), Display(), Switcher()

        async def show(app):
            return True

        d.show = show
        play = asyncio.create_task(d.play("127876"))
        await until(lambda: d.session is not None)
        assert await d.stop_playback()
        gate.set()
        try:
            await play
            raise AssertionError("the play should have been cancelled")
        except Cancelled:
            pass
        assert d.session is None and not fake.sent("loadfile")
        assert not [c for c in calls if c.url.path in ("/:/timeline", "/:/scrobble")]
        await d.mpv.close(quit_player=False)


async def test_back_in_an_episodes_last_seconds_doesnt_roll_on(tmp_path, plex_transport):
    from mehd.app import Daemon

    transport, _ = plex_transport

    async with FakeMpv(tmp_path / "mpv.sock", []) as fake, httpx.AsyncClient(transport=transport) as http:
        d = Daemon.__new__(Daemon)
        d._next_play, d.park = None, None
        mpv = Mpv(tmp_path / "mpv.sock", spawn=False)
        events = []

        async def emit(e):
            events.append(e)

        s = PlaybackSession(mpv, PlexServer(http, LOCAL, SERVER_TOKEN, IDENT), emit)
        await s.start("901")
        await until(lambda: s.next is not None)
        d.session = s
        s.finished = True  # as if the credits were running out
        await d.stop_playback()
        assert not [e for e in events if e.get("continuing")]
        assert fake.sent("stop")
        await mpv.close(quit_player=False)


async def test_play_as_an_upgrade_lands_waits_for_plex_to_see_the_new_file(tmp_path, plex_transport):
    """Play pressed the moment Radarr replaced the file: Plex still lists only the old one, gone.
    MEH. asks Plex to look again and plays the new file when it shows up, not an error."""
    from .conftest import fake_plex

    calls: list[httpx.Request] = []
    base = fake_plex(calls)
    looks = {"n": 0}

    def handler(req: httpx.Request) -> httpx.Response:
        r = base(req)
        if req.method == "GET" and req.url.path == "/library/metadata/127876":
            assert req.url.params.get("checkFiles") == "1"
            looks["n"] += 1
            if looks["n"] <= 2:  # Plex hasn't caught up for the first two looks
                body = r.json()
                for m in body["MediaContainer"]["Metadata"]:
                    for media in m.get("Media", []):
                        for part in media.get("Part", []):
                            part["exists"] = False
                return httpx.Response(200, json=body)
        return r

    async def emit(e):
        pass

    async with FakeMpv(tmp_path / "mpv.sock", [dict(t) for t in GT_TRACKS]) as fake, \
            httpx.AsyncClient(transport=httpx.MockTransport(handler)) as http:
        mpv = Mpv(tmp_path / "mpv.sock", spawn=False)
        s = PlaybackSession(mpv, PlexServer(http, LOCAL, SERVER_TOKEN, IDENT), emit)
        s.UPGRADE_POLL_S = 0.01
        await s.start("127876")
        assert looks["n"] == 3 and fake.sent("loadfile")  # the third look found it, and it plays
        assert any(c.method == "PUT" and c.url.path == "/library/metadata/127876/refresh" for c in calls)
        await s.end()


async def test_play_gives_up_when_the_file_never_comes_back(tmp_path):
    from .conftest import fake_plex

    base = fake_plex([])

    def handler(req: httpx.Request) -> httpx.Response:
        r = base(req)
        if req.method == "GET" and req.url.path == "/library/metadata/127876":
            body = r.json()
            for m in body["MediaContainer"]["Metadata"]:
                for media in m.get("Media", []):
                    for part in media.get("Part", []):
                        part["accessible"] = False
            return httpx.Response(200, json=body)
        return r

    async def emit(e):
        pass

    async with FakeMpv(tmp_path / "mpv.sock", [dict(t) for t in GT_TRACKS]) as fake, \
            httpx.AsyncClient(transport=httpx.MockTransport(handler)) as http:
        mpv = Mpv(tmp_path / "mpv.sock", spawn=False)
        s = PlaybackSession(mpv, PlexServer(http, LOCAL, SERVER_TOKEN, IDENT), emit)
        s.UPGRADE_POLL_S, s.UPGRADE_WAIT_S = 0.01, 0.05
        try:
            await s.start("127876")
            raise AssertionError("played a file that isn't there")
        except LookupError:
            pass
        assert not fake.sent("loadfile")



async def test_an_upgrade_landing_mid_movie_carries_on_in_the_new_file(tmp_path):
    """Radarr replaces the file being watched (James, 2026-12-19: "that mid-movie stream swap"):
    MEH. reopens the movie from the new file at the same second, with the tracks that were on."""
    import copy

    from .conftest import fake_plex

    calls: list[httpx.Request] = []
    base = fake_plex(calls)
    now = {"parts": None}  # None: Plex as it was; else (gone part ids, new part id)

    def handler(req: httpx.Request) -> httpx.Response:
        r = base(req)
        if req.method == "GET" and req.url.path == "/library/metadata/127876" and now["parts"]:
            gone, new = now["parts"]
            body = r.json()
            for m in body["MediaContainer"]["Metadata"]:
                old = m["Media"][0]
                fresh = copy.deepcopy(old)
                fresh["Part"][0].update(id=new, key=f"/library/parts/{new}/1/upgrade.mkv")
                for media in m["Media"]:
                    for part in media["Part"]:
                        if part["id"] in gone:
                            part["exists"] = False
                m["Media"] = [old, fresh]
            return httpx.Response(200, json=body)
        return r

    events = []

    async def emit(e):
        events.append(e)

    async with FakeMpv(tmp_path / "mpv.sock", [dict(t) for t in GT_TRACKS]) as fake, \
            httpx.AsyncClient(transport=httpx.MockTransport(handler)) as http:
        mpv = Mpv(tmp_path / "mpv.sock", spawn=False)
        s = PlaybackSession(mpv, PlexServer(http, LOCAL, SERVER_TOKEN, IDENT), emit)
        s.UPGRADE_POLL_S = 0.01
        await s.start("127876")
        await fake.send({"event": "file-loaded", "playlist_entry_id": 1})
        await until(lambda: any(e.get("type") == "tracks" for e in events))
        await s.set_track("subtitle", None)  # James turned subtitles off
        await fake.send({"event": "property-change", "id": 101, "name": "time-pos", "data": 1000.0})
        await until(lambda: s.position_ms == 1_000_000)

        assert not await s.swap_if_replaced()  # a library change that isn't this movie: nothing
        now["parts"] = ({555}, 777)  # the new copy is in, the old one deleted
        assert await s.swap_if_replaced()
        load = fake.sent("loadfile")[-1]
        assert "/library/parts/777/1/upgrade.mkv" in load[1] and load[4].startswith("start=1000.000")
        assert [e.get("why") for e in events if e.get("state") == "buffering"] == ["upgrade"]
        assert [e["note"] for e in events if e.get("state") == "upgraded"] == ["Now in 4K."]
        # the old file's end is the swap, not the end of the movie
        await fake.send({"event": "end-file", "reason": "stop", "playlist_entry_id": 1})
        await fake.send({"event": "file-loaded", "playlist_entry_id": 2})
        await until(lambda: len([e for e in events if e.get("type") == "tracks"]) == 2)
        assert not s.ended and fake.props["sid"] == "no"  # still off in the new file
        assert not await s.swap_if_replaced()  # already in it

        # no notice from Plex this time: the file just stops mid-movie, and the new one is there
        now["parts"] = ({555, 777}, 888)
        await fake.send({"event": "end-file", "reason": "error", "playlist_entry_id": 2})
        await until(lambda: len(fake.sent("loadfile")) == 3)
        assert "/library/parts/888/" in fake.sent("loadfile")[-1][1] and not s.ended
        # a real error in a file that's still there ends the movie as before
        await fake.send({"event": "file-loaded", "playlist_entry_id": 3})
        await fake.send({"event": "end-file", "reason": "error", "file_error": "loading failed", "playlist_entry_id": 3})
        await until(lambda: s.ended)
        assert s.error == "loading failed"
        assert not any(c.url.path == "/:/scrobble" for c in calls)  # 1000 s in: not watched


async def test_a_deploy_mid_movie_stops_it_and_plays_it_again_from_there(tmp_path, plex_transport):
    """James, 2026-12-19: "pauses whatever I'm watching, deploys, reloads, and restarts whatever I'm
    watching from where I was at". Held before the restart, back after, a few seconds early, with
    the subtitles as they were."""
    from mehd.app import Daemon, Hub
    from mehd.config import Settings

    transport, _ = plex_transport
    async with FakeMpv(tmp_path / "mpv.sock", [dict(t) for t in GT_TRACKS]) as fake, \
            httpx.AsyncClient(transport=transport) as http:
        d = Daemon.__new__(Daemon)
        d.settings = Settings(state_dir=tmp_path / "state", ui_dir=None, mpv_socket=tmp_path / "mpv.sock",
                              shell_socket=None)
        d.events, d._next_play, d.park, d.session = Hub(), None, None, None
        d.last_played = 0.0
        d.mpv = Mpv(tmp_path / "mpv.sock", spawn=False)
        d.server = PlexServer(http, LOCAL, SERVER_TOKEN, IDENT)

        class Prefs:
            def get(self, k):
                return {"subtitle_languages": ["en"], "match_frame_rate": False, "audio_passthrough": "off",
                        "audio_channels": "auto"}[k]

        class Display:
            async def restore(self):
                return False

        class Switcher:
            def front(self):
                return "meh"

        async def show(app):
            return True

        d.prefs, d.display, d.switcher, d.show = Prefs(), Display(), Switcher(), show
        assert await d.hold_for_deploy() is None and await d.resume_after_deploy(wait=0) is None  # nothing on

        s = await d.play("127876")
        await fake.send({"event": "file-loaded", "playlist_entry_id": 1})
        await until(lambda: s.ready or s.loaded)
        await s.set_track("subtitle", None)  # James turned subtitles off
        await fake.send({"event": "property-change", "id": 101, "name": "time-pos", "data": 1000.0})
        await until(lambda: s.position_ms == 1_000_000)

        held = await d.hold_for_deploy()
        assert held and held["id"] == "127876" and held["position_ms"] == 995_000
        assert held["keep"]["subtitle"] is None and d.session is None and s.ended
        assert (tmp_path / "state" / "deploy-hold.json").exists()

        back = await d.resume_after_deploy(wait=0)  # the new mehd, the UI up again
        assert back["id"] == "127876" and not (tmp_path / "state" / "deploy-hold.json").exists()
        assert "start=995.000" in fake.sent("loadfile")[-1][-1]
        await fake.send({"event": "file-loaded", "playlist_entry_id": 2})
        await until(lambda: ["sid", "no"] in [c[1:] for c in fake.sent("set_property")][-3:])
        assert await d.resume_after_deploy(wait=0) is None  # once only
        await d.session.end()
        await d.mpv.close(quit_player=False)
