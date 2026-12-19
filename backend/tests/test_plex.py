import httpx

from mehd.plex import ClientIdentity, PlexAccount, PlexServer, is_allowed_image_path, normalize_item, organize_home
from mehd.plex.client import poll_pin

from .conftest import LOCAL, SERVER_TOKEN, USER_TOKEN

IDENT = ClientIdentity(client_id="meh-test", device_name="testbox")


async def test_pin_link_and_server_choice(plex_transport):
    transport, calls = plex_transport
    async with httpx.AsyncClient(transport=transport) as http:
        acct = PlexAccount(http, IDENT)
        pin = await acct.create_pin()
        assert (pin.id, pin.code) == (42, "ABCD")
        assert await poll_pin(acct, pin, interval=0, attempts=1) == USER_TOKEN

        servers = await acct.servers(USER_TOKEN)
        assert [s.name for s in servers] == ["Test Server"]  # players are filtered out
        order = [c.uri for c in servers[0].ordered_connections()]
        assert order[0] == LOCAL and order[-1].startswith("https://relay")
        assert await acct.pick_connection(servers[0]) == LOCAL
    # every request identified itself to Plex
    assert all(r.headers["X-Plex-Client-Identifier"] == "meh-test" for r in calls)


async def test_home_hubs_normalized_and_token_kept_out(plex_transport):
    transport, _ = plex_transport
    async with httpx.AsyncClient(transport=transport) as http:
        hubs = await PlexServer(http, LOCAL, SERVER_TOKEN, IDENT).home_hubs()
    # merged Plex hub split in two; empty hubs and playlists dropped; Recently Added kept
    assert [h["title"] for h in hubs] == ["Continue Watching", "On Deck", "Recently Added Movies"]  # no music
    assert [i["title"] for i in hubs[1]["items"]] == ["Homestead"]
    item = hubs[0]["items"][0]
    assert item["title"] == "Gran Turismo" and item["subtitle"] == "2023"
    assert 0.31 < item["progress"] < 0.33
    assert item["poster"].startswith("/api/plex/image?")
    assert SERVER_TOKEN not in str(hubs)


def test_episode_normalization():
    item = normalize_item({
        "ratingKey": "9", "type": "episode", "title": "Pilot", "grandparentTitle": "Homestead",
        "parentIndex": 1, "index": 3, "grandparentThumb": "/library/metadata/1/thumb/2",
        "thumb": "/library/metadata/9/thumb/2", "viewCount": 1,
    })
    assert item["title"] == "Homestead"
    assert item["subtitle"].startswith("S1 · E3")
    assert "%2Flibrary%2Fmetadata%2F1%2Fthumb" in item["poster"]
    assert item["still"] and item["watched"]


def test_image_path_allowlist():
    assert is_allowed_image_path("/library/metadata/127876/thumb/1700000000")
    assert not is_allowed_image_path("https://evil.example/x.jpg")
    assert not is_allowed_image_path("/library/metadata/../../:/prefs")
    assert not is_allowed_image_path("/:/prefs")


def test_part_url_is_direct_play():
    s = PlexServer(httpx.AsyncClient(), LOCAL, SERVER_TOKEN, IDENT)
    assert s.part_url("/library/parts/5/123/file.mkv") == f"{LOCAL}/library/parts/5/123/file.mkv?X-Plex-Token={SERVER_TOKEN}"


def test_organize_home_with_separate_ondeck_hub_dedupes():
    a = normalize_item({"ratingKey": "1", "type": "movie", "title": "A", "duration": 100, "viewOffset": 10})
    b = normalize_item({"ratingKey": "2", "type": "episode", "title": "B", "grandparentTitle": "S"})
    hubs = organize_home([
        {"id": "home.continue", "title": "Continue Watching", "items": [a]},
        {"id": "home.ondeck", "title": "On Deck", "items": [a, b]},  # On Deck repeats in-progress items
        {"id": "home.television.recent", "title": "Recently Added TV", "items": [b]},
    ])
    assert [(h["title"], [i["id"] for i in h["items"]]) for h in hubs] == [
        ("Continue Watching", ["1"]), ("On Deck", ["2"]), ("Recently Added TV", ["2"])]


async def test_sections_and_detail(plex_transport):
    transport, calls = plex_transport
    async with httpx.AsyncClient(transport=transport) as http:
        s = PlexServer(http, LOCAL, SERVER_TOKEN, IDENT)
        assert [x["title"] for x in await s.sections()] == ["Movies", "TV Shows"]  # music left out
        d = await s.detail("127876")
        show = await s.detail("899")
        seen = await s.detail("898")
        await s.select_streams(555, subtitle=0)
        await s.set_watched("127876", False)
    q = calls[-6].url.params
    assert q["includeExtras"] == "1" and q["includeOnDeck"] == "1"
    assert d["media"] == {"resolution": "4K", "video_codec": "HEVC", "audio_codec": "EAC3", "audio_channels": 6,
                          "hdr": "HDR", "container": "mkv", "bitrate_kbps": 24000, "size_bytes": 24165900000, "file": None}
    assert d["genres"] == ["Action", "Drama"] and d["cast"][0]["name"] == "David Harbour"
    assert d["cast"][0]["role"] == "Jack Salter" and d["cast"][0]["id"] == "31"
    assert d["part_id"] == 555
    assert [a["label"] for a in d["audio_tracks"]] == ["English (EAC3 5.1)", "Español (AC3 5.1)"]
    subs = d["subtitle_tracks"]
    assert [x["external"] for x in subs] == [False, False, True] and subs[1]["selected"]
    assert [(x["extra_kind"], x["title"]) for x in d["extras"]] == [
        ("Behind the Scenes", "Building the Track"), ("Interview", "Cast Interviews")]
    assert d["extras"][0]["still"].startswith("/api/plex/image?w=480")
    assert show["on_deck"]["subtitle"].startswith("S1 · E4") and show["on_deck"]["grandparent_id"] == "899"
    # 3 of 16 seen is not watched (Plex's viewCount says it is); all 16 is, and Play starts it over
    assert show["watched"] is False and seen["watched"] is True
    assert seen["on_deck"]["id"] == "951"
    put = calls[-2]
    assert put.method == "PUT" and put.url.path == "/library/parts/555"
    assert put.url.params["subtitleStreamID"] == "0" and put.url.params["allParts"] == "1"
    assert calls[-1].url.path == "/:/unscrobble"
    assert SERVER_TOKEN not in str(d)


def test_absolute_part_urls_pass_through():
    s = PlexServer(httpx.AsyncClient(), LOCAL, SERVER_TOKEN, IDENT)
    assert s.part_url("https://trailers.example/t.mp4") == "https://trailers.example/t.mp4"
    # Plex-hosted extras already carry a query string
    assert s.part_url("/services/iva/assets/1/video.mp4?fmt=4") == f"{LOCAL}/services/iva/assets/1/video.mp4?fmt=4&X-Plex-Token={SERVER_TOKEN}"
    assert s.stream_url("/library/streams/6").endswith("/library/streams/6?X-Plex-Token=tok-server")


async def test_expired_pin_stops_polling():
    from mehd.plex.client import Pin

    def handler(req):
        return httpx.Response(404)

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as http:
        assert await poll_pin(PlexAccount(http, IDENT), Pin(1, "WXYZ", None), interval=0, attempts=5) is None


def test_detail_on_deck_as_object():
    """Plex sends a season's OnDeck.Metadata as one object, not a list."""
    from .conftest import NEXT_EP
    from mehd.plex import normalize_detail
    season = {"ratingKey": "40767", "type": "season", "title": "Season 2", "index": 2,
              "OnDeck": {"Metadata": NEXT_EP}}
    d = normalize_detail(season)
    assert d["title"] == "Season 2"
    assert d["on_deck"]["id"] == NEXT_EP["ratingKey"]


async def test_preview_thumbnails(plex_transport):
    transport, calls = plex_transport
    async with httpx.AsyncClient(transport=transport) as http:
        s = PlexServer(http, LOCAL, SERVER_TOKEN, IDENT)
        r = await s.preview_thumb(555, 600000)
        assert r is not None and r.content == b"\xff\xd8bif"
        assert calls[-1].url.path == "/library/parts/555/indexes/sd/600000"
        assert await s.preview_thumb(556, 600000) is None  # a file Plex never indexed


def test_the_version_played_is_one_that_is_there_and_the_sharpest():
    from mehd.plex.client import best_media, media_facts

    old = {"id": 1, "videoResolution": "1080", "Part": [{"id": 11, "key": "/library/parts/11/a.mkv", "exists": False}]}
    new = {"id": 2, "videoResolution": "4k", "Part": [{"id": 22, "key": "/library/parts/22/b.mkv", "exists": True,
                                                         "accessible": True, "size": 7_600_000_000}]}
    # mid-upgrade: the old copy listed first but already gone
    assert best_media({"Media": [old, new]})[1]["id"] == 22
    assert media_facts({"Media": [old, new]})["resolution"] == "4K"
    # two real versions: the sharper one, whatever Plex's order
    there = {**old, "Part": [{**old["Part"][0], "exists": True}]}
    assert best_media({"Media": [there, new]})[1]["id"] == 22
    # Plex not asked (no checkFiles): every part counts as there, the sharpest wins
    plain = {"id": 3, "videoResolution": "720", "Part": [{"id": 33, "key": "/library/parts/33/c.mkv"}]}
    assert best_media({"Media": [plain]})[1]["id"] == 33
    # nothing there at all
    assert best_media({"Media": [old]}) == (None, None) and media_facts({"Media": [old]}) is None

