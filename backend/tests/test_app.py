import time

from fastapi.testclient import TestClient

from mehd.app import create_app
from mehd.config import Settings


def make_client(tmp_path, transport):
    settings = Settings(state_dir=tmp_path / "state", ui_dir=None, mpv_socket=tmp_path / "mpv.sock")
    return TestClient(create_app(settings, transport=transport))


def test_link_flow_then_home_and_images(tmp_path, plex_transport):
    transport, _ = plex_transport
    with make_client(tmp_path, transport) as c:
        assert c.get("/api/health").json()["plex"]["linked"] is False
        assert c.get("/api/plex/home").status_code == 409

        r = c.post("/api/plex/link").json()
        assert r == {"state": "pending", "code": "ABCD", "url": "https://plex.tv/link"}
        for _ in range(50):
            if c.get("/api/plex/link").json()["state"] == "linked":
                break
            time.sleep(0.02)
        assert c.get("/api/plex/link").json() == {"state": "linked", "server": "Test Server"}

        hubs = c.get("/api/plex/home").json()["hubs"]
        assert hubs[0]["items"][0]["title"] == "Gran Turismo"
        # Continue Watching comes whole (Plex said there's more): 30 started items; On Deck has the episode
        assert [(h["id"], h["more"], len(h["items"])) for h in hubs] == [
            ("meh.continue", False, 30), ("meh.ondeck", False, 1), ("home.movies.recent", True, 1)]

        # more of a row as focus nears its end: Recently Added pages through Plex's own hub
        page = c.get("/api/plex/home/home.movies.recent", params={"start": 20, "size": 20}).json()
        assert [it["id"] for it in page["items"]][:2] == ["1020", "1021"] and page["more"] is True
        last = c.get("/api/plex/home/home.movies.recent", params={"start": 40, "size": 20}).json()
        assert len(last["items"]) == 5 and last["more"] is False
        # Continue Watching is re-split from Plex's lists: started items only, onDeck missing is fine
        cw = c.get("/api/plex/home/meh.continue", params={"start": 20, "size": 20}).json()
        assert len(cw["items"]) == 10 and cw["more"] is False
        assert c.get("/api/plex/home/home.playlists").status_code == 404

        img = c.get(hubs[0]["items"][0]["poster"])
        assert img.status_code == 200 and img.headers["content-type"] == "image/jpeg"
        assert c.get("/api/plex/image", params={"path": "https://evil/x"}).status_code == 400

    # the link survives a restart, and the state file is private
    state_file = tmp_path / "state" / "state.json"
    assert oct(state_file.stat().st_mode & 0o777) == "0o600"
    with make_client(tmp_path, transport) as c:
        assert c.get("/api/health").json()["plex"] == {"linked": True, "server": "Test Server"}


def linked_client(tmp_path, transport, **more):
    from mehd.state import StateStore
    from .conftest import LOCAL, SERVER_TOKEN, USER_TOKEN

    StateStore(tmp_path / "state").update(plex_token=USER_TOKEN, plex_server_url=LOCAL,
                                          plex_server_token=SERVER_TOKEN, plex_server_name="Test Server")
    settings = Settings(state_dir=tmp_path / "state", ui_dir=None, mpv_socket=tmp_path / "mpv.sock",
                        mpv_bin=str(tmp_path / "no-such-mpv"), **more)
    return TestClient(create_app(settings, transport=transport))


def test_library_detail_and_watched(tmp_path, plex_transport):
    transport, calls = plex_transport
    with linked_client(tmp_path, transport) as c:
        assert [s["type"] for s in c.get("/api/plex/sections").json()["sections"]] == ["movie", "show"]
        page = c.get("/api/plex/sections/1/items", params={"start": 120, "size": 60}).json()
        assert page["total"] == 130 and len(page["items"]) == 10
        assert c.get("/api/plex/sections/1/items", params={"size": 500}).status_code == 422
        seasons = c.get("/api/plex/items/899/children").json()["items"]
        assert [s["title"] for s in seasons] == ["Season 1", "Season 2"]
        eps = c.get("/api/plex/items/900/children").json()["items"]
        assert eps[0]["subtitle"].startswith("S1 · E1") and eps[0]["watched"] and not eps[7]["watched"]
        d = c.get("/api/plex/items/127876").json()
        assert d["extras"][1]["extra_kind"] == "Interview" and d["subtitle_tracks"][1]["selected"]
        assert c.get("/api/plex/items/404404").status_code == 404
        cast = d["cast"]
        assert cast[0]["id"] == "31" and "metadata-static.plex.tv" in cast[0]["photo"]
        assert cast[1]["photo"] is None  # not an allowed image host
        assert c.get(cast[0]["photo"]).status_code == 200
        related = c.get("/api/plex/items/127876/related").json()["hubs"]
        assert [h["title"] for h in related] == ["More Like This"]
        person = c.get("/api/plex/people/31", params={"name": "David Harbour"}).json()
        assert person["name"] == "David Harbour" and person["bio"] == "David Harbour is an American actor."
        assert person["born"] == "1975-04-10" and person["photo"].startswith("/api/plex/image?w=600")
        # newest first, music left out
        assert [i["title"] for i in person["items"]] == ["Gran Turismo", "Hellboy", "Stranger Things"]
        assert c.post("/api/plex/items/127876/watched").json() == {"ok": True}
        assert c.delete("/api/plex/items/127876/watched").json() == {"ok": True}
    assert [r.url.path for r in calls[-2:]] == ["/:/scrobble", "/:/unscrobble"]


def test_library_sorts_letters_and_groups(tmp_path, plex_transport):
    transport, calls = plex_transport
    with linked_client(tmp_path, transport) as c:
        page = c.get("/api/plex/sections/1/items", params={
            "start": 0, "size": 60, "sort": "addedAt", "desc": True, "unwatched": True,
            "group": "contentRating", "value": "16+"}).json()
        assert page["total"] == 130
        q = calls[-1].url.params
        assert (q["sort"], q["unwatched"], q["contentRating"]) == ("addedAt:desc", "1", "16+")
        c.get("/api/plex/sections/1/items")
        assert calls[-1].url.params["sort"] == "titleSort" and "unwatched" not in calls[-1].url.params
        assert c.get("/api/plex/sections/1/items", params={"sort": "title;drop"}).status_code == 422
        assert c.get("/api/plex/sections/1/items", params={"group": "location", "value": "/"}).status_code == 422

        # Plex's sorts minus Random, which reshuffles every page
        assert [s["key"] for s in c.get("/api/plex/sections/1/sorts").json()["sorts"]] == ["titleSort", "addedAt"]
        # letters that have titles, decoded: offsets for the jump bar
        letters = c.get("/api/plex/sections/1/letters", params={"unwatched": True}).json()["letters"]
        assert letters == [{"key": "#", "title": "#", "count": 3}, {"key": "M", "title": "M", "count": 127}]
        assert calls[-1].url.path == "/library/sections/1/firstCharacter" and calls[-1].url.params["unwatched"] == "1"
        groups = c.get("/api/plex/sections/1/groups/contentRating").json()["groups"]
        assert groups == [{"id": "16+", "title": "16+"}, {"id": "185", "title": "Action"}]
        assert c.get("/api/plex/sections/1/groups/location").status_code == 422


def test_search_rows_and_people(tmp_path, plex_transport):
    transport, calls = plex_transport
    with linked_client(tmp_path, transport) as c:
        r = c.get("/api/plex/search", params={"q": "harb"}).json()
        assert calls[-1].url.params["query"] == "harb"
        # movies first, then episodes; music left out
        assert [h["id"] for h in r["hubs"]] == ["movie", "episode"]
        assert r["hubs"][0]["items"][0]["title"] == "Gran Turismo"
        # actors once each, as person cards (listed in both libraries upstream)
        assert [(p["id"], p["name"]) for p in r["people"]] == [("31", "David Harbour")]
        assert c.get("/api/plex/search", params={"q": ""}).status_code == 422


def test_player_without_mpv(tmp_path, plex_transport):
    transport, _ = plex_transport
    with linked_client(tmp_path, transport) as c:
        assert c.get("/api/player").json() == {"playing": None}
        assert c.get("/api/player/tracks").status_code == 409
        assert c.post("/api/player/tracks", json={"kind": "subtitle", "id": None}).status_code == 409
        assert c.post("/api/player/pause").status_code == 409
        assert c.post("/api/player/skip").status_code == 409
        assert c.post("/api/player/stop").json() == {"ok": True}
        r = c.post("/api/play", json={"id": "127876"})
        assert r.status_code == 503 and "player" in r.json()["detail"]
        assert c.post("/api/play", json={"id": "404404"}).status_code == 404
        assert c.get("/api/player").json() == {"playing": None}


def test_token_without_server_rediscovers(tmp_path, plex_transport):
    """A link copied to a new box (token only) finds its own server connection at startup."""
    from mehd.state import StateStore
    from .conftest import USER_TOKEN

    transport, _ = plex_transport
    StateStore(tmp_path / "state").update(plex_token=USER_TOKEN)
    with make_client(tmp_path, transport) as c:
        assert c.get("/api/health").json()["plex"] == {"linked": True, "server": "Test Server"}


def test_artwork_and_fix_match(tmp_path, plex_transport):
    transport, calls = plex_transport
    with linked_client(tmp_path, transport) as c:
        posters = c.get("/api/plex/items/127876/artwork", params={"kind": "poster"}).json()["items"]
        # the evil host is dropped; Plex's resized TMDB poster comes through our proxy at our size
        assert [p["provider"] for p in posters] == ["gracenote", "tmdb"] and posters[0]["selected"]
        assert "width%3D300" in posters[1]["image"] and c.get(posters[1]["image"]).status_code == 200
        assert c.get("/api/plex/items/127876/artwork", params={"kind": "art"}).json() == {"items": []}
        assert c.get("/api/plex/items/127876/artwork", params={"kind": "banner"}).status_code == 422

        ok = c.put("/api/plex/items/127876/artwork", json={"kind": "poster", "id": posters[1]["id"]})
        assert ok.json() == {"ok": True}
        put = calls[-1]
        assert put.method == "PUT" and put.url.path == "/library/metadata/127876/poster"
        assert put.url.params["url"] == "https://image.tmdb.org/t/p/original/gt2.jpg"
        # never a URL that isn't one of the title's choices
        assert c.put("/api/plex/items/127876/artwork", json={"kind": "poster", "id": "https://evil.example/p.jpg"}).status_code == 404

        m = c.get("/api/plex/items/127876/matches", params={"title": "Gran Turismo", "year": 2023}).json()
        assert m["current"] == "plex://movie/gt-right"
        # current first, then the exact title with a poster, the posterless one, the joke last
        assert [x["guid"].rsplit("/", 1)[1] for x in m["items"]] == ["gt-right", "gt-other", "gt-short", "gt-riff"]
        assert m["items"][0]["current"] and m["items"][1]["image"].startswith("/api/plex/image")
        q = [r for r in calls if r.url.path.endswith("/matches")][-1].url.params
        assert (q["agent"], q["title"], q["year"], q["manual"]) == ("tv.plex.agents.movie", "Gran Turismo", "2023", "1")
        assert c.get("/api/plex/items/900/matches").status_code == 404  # a season can't be matched

        r = c.put("/api/plex/items/127876/match", json={"guid": "plex://movie/gt-other", "title": "Gran Turismo", "year": 2023})
        assert r.json() == {"ok": True, "refreshed": True}
        assert c.get("/api/plex/items/127876").json()["guid"] == "plex://movie/gt-other"
        assert c.put("/api/plex/items/127876/match", json={"guid": "not a guid", "title": "x"}).status_code == 422


def test_titles_and_search_without_radarr_or_sonarr(tmp_path, plex_transport):
    transport, _ = plex_transport
    with linked_client(tmp_path, transport) as c:
        assert c.get("/api/titles/not-a-key").status_code == 400
        # no Radarr/Sonarr configured: nothing to Get, and the search box still answers from Plex
        assert c.get("/api/titles/movie:tmdb:1").json()["state"] == "unavailable"
        r = c.get("/api/search", params={"q": "gran"}).json()
        assert r["get"] == [] and "hubs" in r
        assert c.get("/api/reclinarr").json()["enabled"] is False
        assert c.post("/api/titles/movie:tmdb:1/get").status_code == 404


def test_youtube_without_an_account(tmp_path, plex_transport):
    transport, _ = plex_transport
    with linked_client(tmp_path, transport) as c:
        st = c.get("/api/youtube").json()
        assert st["signed_in"] is False and st["can_sign_in"] is False and st["sponsorblock"] == "button"
        assert c.post("/api/youtube/link").status_code == 409  # no OAuth client on this box
        assert c.post("/api/youtube/video/abcdefghijk/rate", json={"rating": "like"}).status_code == 401
        assert {ch["id"] for ch in c.get("/api/trailerpark").json()["channels"]} >= {"coming-soon", "horror", "80s"}
        assert c.post("/api/trailerpark", json={"channel": "nope"}).status_code == 404
        assert c.get("/api/youtube/park/nope/thumb").status_code == 404
        burst = {"keys": 6, "repeats": 4, "frames": 40, "ms": 667, "worst_ms": 18.2, "dropped": 0}
        assert c.post("/api/debug/frames", json=burst).json() == {"ok": True}
        assert c.get("/api/debug/frames").json()["bursts"][-1]["worst_ms"] == 18.2
        assert c.post("/api/debug/frames", json={**burst, "frames": -1}).status_code == 422
        assert c.post("/api/trailerpark/skip").status_code == 409
        assert c.post("/api/youtube/play", json={"id": "not a video id"}).status_code == 422
        # Watch later works signed out: it's MEH.'s own list
        v = {"source": "youtube", "id": "abcdefghijk", "type": "video", "title": "A video"}
        assert c.post("/api/youtube/later", json={"id": "abcdefghijk", "video": v}).json()["saved"]
        assert [x["id"] for x in c.get("/api/youtube/later").json()["items"]] == ["abcdefghijk"]
        assert c.get("/api/youtube/video/abcdefghijk").json()["saved"] is True
        c.delete("/api/youtube/later/abcdefghijk")
        assert c.get("/api/youtube/later").json()["items"] == []
        assert c.patch("/api/settings", json={"sponsorblock": "auto"}).json()["sponsorblock"] == "auto"
        assert c.get("/api/youtube/playlist/x").status_code == 422


def test_match_check_endpoints(tmp_path, plex_transport):
    transport, _ = plex_transport
    with linked_client(tmp_path, transport) as c:
        r = c.get("/api/matchcheck").json()
        assert r["findings"] == [] and r["autofix"] is False and r["ran_at"] is None
        assert c.post("/api/matchcheck/123/fix").status_code == 404
        assert c.patch("/api/matchcheck", json={"autofix": True}).json()["autofix"] is True
        assert c.post("/api/matchcheck/run").json()["running"] is True


def test_voice_endpoints(tmp_path, plex_transport):
    transport, _ = plex_transport
    with linked_client(tmp_path, transport) as c:
        v = c.get("/api/voice").json()
        assert v["available"] is False and v["talk"] == {"key": None, "label": None, "learning": False}
        out = c.post("/api/voice/say", json={"text": "Pause."}).json()
        assert out["state"] == "done" and out["reply"] == "Nothing's playing."
        assert c.post("/api/voice/say", json={"text": "search for tom hanks"}).json()["go"] == {"name": "search", "query": "tom hanks"}
        assert c.post("/api/voice/hear", content=b"RIFF....").status_code == 409  # no speech-to-text set up
        assert c.post("/api/voice/say", json={"text": ""}).status_code == 422


def test_search_finds_the_title_a_typo_meant(tmp_path, plex_transport):
    """Nothing in Plex for "moive 042": the closest library title is searched instead."""
    import httpx

    transport, calls = plex_transport
    inner = transport.handler

    def handler(req: httpx.Request) -> httpx.Response:
        if req.url.path == "/hubs/search" and req.url.params.get("query") != "Movie 042":
            return httpx.Response(200, json={"MediaContainer": {"Hub": []}})
        return inner(req)

    with linked_client(tmp_path, httpx.MockTransport(handler)) as c:
        r = c.get("/api/search", params={"q": "moive 042"}).json()
        assert r["corrected"] == "Movie 042"
        assert r["hubs"][0]["items"][0]["title"] == "Gran Turismo"  # what the fake Plex answers for it
        # too short, or nothing close: no correction
        assert c.get("/api/search", params={"q": "mov"}).json()["corrected"] is None
        assert c.get("/api/search", params={"q": "zzzzqqqq"}).json()["corrected"] is None


def test_idle_for_deploys(tmp_path, plex_transport):
    """deploy/wait-idle.sh and the UI's reload wait for /api/idle: nothing playing, and no press
    for 5 minutes, or the screensaver up, or no UI open."""
    transport, _ = plex_transport
    with linked_client(tmp_path, transport) as c:
        i = c.get("/api/idle").json()
        assert i["idle"] is True and i["why"] == "no UI open"  # nobody's looking
        with c.websocket_connect("/api/events"):
            i = c.get("/api/idle").json()
            assert i["idle"] is False and i["ui"] == 1  # mehd just started: assume a press just now
            assert c.post("/api/activity", json={"input_age_ms": 400_000, "screensaver": False}).json()["ok"]
            i = c.get("/api/idle").json()
            assert i["idle"] is True and i["why"] == "no press for 6 min"
            c.post("/api/activity", json={"input_age_ms": 2_000, "screensaver": False})
            assert c.get("/api/idle").json()["idle"] is False
            c.post("/api/activity", json={"input_age_ms": 2_000, "screensaver": True})
            assert c.get("/api/idle").json()["why"] == "screensaver up"
            assert c.post("/api/activity", json={"input_age_ms": -1}).status_code == 422


def test_reclinarr_patch_changes_only_what_it_names(tmp_path, plex_transport):
    """The PATCH Settings sends: one field at a time; null on a folder or profile is automatic."""
    from mehd.state import Prefs

    transport, _ = plex_transport
    with linked_client(tmp_path, transport) as c:
        c.patch("/api/reclinarr", json={"movie_profile": 5})
        prefs = Prefs(tmp_path / "state")
        assert prefs.get("reclinarr_movie_profile") == 5 and prefs.get("reclinarr_movie_root") is None
        c.patch("/api/reclinarr", json={"movie_root": "/mnt/media/Media/Movies"})
        c.patch("/api/reclinarr", json={"movie_root": None, "tv_monitor": None})
        prefs = Prefs(tmp_path / "state")
        assert prefs.get("reclinarr_movie_root") is None and prefs.get("reclinarr_movie_profile") == 5
        assert prefs.get("reclinarr_tv_monitor") == "all"  # null isn't a monitor choice: ignored


def test_plex_library_change_reaches_the_ui_and_arrivals(tmp_path, plex_transport):
    """Plex's notification socket saying the library changed: the UI gets a "library" event, and a
    tracked Get It that Plex has now gets its "It's here." without waiting for the poll."""
    transport, _ = plex_transport
    with linked_client(tmp_path, transport) as c:
        d = c.app.state.d
        assert d.live is not None and d.live.url.endswith("/:/websockets/notifications")
        checked = []

        class FakeReclinarr:
            tracked = {"movie:tmdb:1": {}}

            async def check_arrivals(self):
                checked.append(1)
                return []

        real = d.reclinarr
        d.reclinarr = FakeReclinarr()
        try:
            with c.websocket_connect("/api/events") as ws:
                c.portal.call(d.on_library_change)
                assert ws.receive_json() == {"type": "library"}
            assert checked == [1]
        finally:
            d.reclinarr = real


def test_a_library_search_finds_only_that_library(tmp_path, plex_transport):
    """A library's own Search (2026-12-19): Plex's search ignores sectionId, so MEH. keeps only
    what's in that library; the people still come along."""
    import httpx

    transport, _ = plex_transport
    inner = transport.handler

    def handler(req: httpx.Request) -> httpx.Response:
        if req.url.path == "/hubs/search":
            return httpx.Response(200, json={"MediaContainer": {"Hub": [
                {"type": "movie", "hubIdentifier": "movie", "title": "Movies", "Metadata": [
                    {"ratingKey": "1", "type": "movie", "title": "Star Wars", "librarySectionID": 1},
                    {"ratingKey": "2", "type": "movie", "title": "Star Kids", "librarySectionID": 7}]},
                {"type": "episode", "hubIdentifier": "episode", "title": "Episodes", "Metadata": [
                    {"ratingKey": "3", "type": "episode", "title": "Starlight", "grandparentTitle": "The Boys",
                     "librarySectionID": 2}]},
                {"type": "actor", "hubIdentifier": "actor", "title": "Actors", "Directory": [{"id": 9, "tag": "Ringo Starr"}]},
            ]}})
        return inner(req)

    with linked_client(tmp_path, httpx.MockTransport(handler)) as c:
        everything = c.get("/api/search", params={"q": "star"}).json()
        assert [h["id"] for h in everything["hubs"]] == ["movie", "episode"]
        movies = c.get("/api/search", params={"q": "star", "section": "1", "kind": "movie"}).json()
        assert [(h["id"], [it["title"] for it in h["items"]]) for h in movies["hubs"]] == [("movie", ["Star Wars"])]
        assert [p["name"] for p in movies["people"]] == ["Ringo Starr"]
        tv = c.get("/api/search", params={"q": "star", "section": "2", "kind": "show"}).json()
        assert [h["id"] for h in tv["hubs"]] == ["episode"]
        assert c.get("/api/search", params={"q": "star", "kind": "album"}).status_code == 422


def test_hand_picked_youtube_lists(tmp_path, plex_transport, monkeypatch):
    """The lists in ~/.config/meh/youtube-lists.json are rows on Home and YouTube's tab, read again
    when the file changes; a broken file keeps what was there."""
    import json
    import os

    from mehd.youtube import lists

    path = tmp_path / "youtube-lists.json"
    monkeypatch.setattr(lists, "FILE", path)
    transport, _ = plex_transport
    with linked_client(tmp_path, transport) as c:
        assert c.get("/api/youtube/lists").json() == {"rows": []}  # no file: no rows
        path.write_text(json.dumps({"lists": [
            {"id": "cozy", "title": "Cozy fireplaces", "videos": [
                {"id": "PyME9McPhzI", "title": "Snowstorm & Fireplace", "channel": "Winter Hideaway",
                 "channel_id": "UCmuxoHKLUdF9c8u_xudhgPw", "duration": 42897},
                {"id": "not an id", "title": "skipped"},
                {"id": "kH-ejqOMqeA", "title": "Snowy Cabin", "duration": 10800}]},
            {"id": "james", "title": "Only on YouTube", "show": ["youtube"], "videos": [{"id": "1ewFMhiJVYQ"}]},
            {"id": "empty", "videos": []},
        ]}))
        rows = c.get("/api/youtube/lists").json()["rows"]
        assert [(r["id"], r["title"]) for r in rows] == [("yt.list.cozy", "Cozy fireplaces")]
        first, second = rows[0]["items"]
        assert first["subtitle"] == "Winter Hideaway" and first["duration_ms"] == 42_897_000
        assert first["still"] == "https://i.ytimg.com/vi/PyME9McPhzI/hq720.jpg" and first["source"] == "youtube"
        assert second["subtitle"] == "" and second["duration_ms"] == 10_800_000
        there = c.get("/api/youtube/lists", params={"place": "youtube"}).json()["rows"]
        assert [r["id"] for r in there] == ["yt.list.cozy", "yt.list.james"]
        # a half-written file: the rows stay as they were
        path.write_text("{")
        os.utime(path, ns=(1, 1))
        assert [r["id"] for r in c.get("/api/youtube/lists").json()["rows"]] == ["yt.list.cozy"]
        assert c.get("/api/youtube/lists", params={"place": "nowhere"}).status_code == 422
