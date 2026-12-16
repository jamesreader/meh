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

        img = c.get(hubs[0]["items"][0]["poster"])
        assert img.status_code == 200 and img.headers["content-type"] == "image/jpeg"
        assert c.get("/api/plex/image", params={"path": "https://evil/x"}).status_code == 400

    # the link survives a restart, and the state file is private
    state_file = tmp_path / "state" / "state.json"
    assert oct(state_file.stat().st_mode & 0o777) == "0o600"
    with make_client(tmp_path, transport) as c:
        assert c.get("/api/health").json()["plex"] == {"linked": True, "server": "Test Server"}


def linked_client(tmp_path, transport):
    from mehd.state import StateStore
    from .conftest import LOCAL, SERVER_TOKEN, USER_TOKEN

    StateStore(tmp_path / "state").update(plex_token=USER_TOKEN, plex_server_url=LOCAL,
                                          plex_server_token=SERVER_TOKEN, plex_server_name="Test Server")
    settings = Settings(state_dir=tmp_path / "state", ui_dir=None, mpv_socket=tmp_path / "mpv.sock",
                        mpv_bin=str(tmp_path / "no-such-mpv"))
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
