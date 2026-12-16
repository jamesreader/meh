import httpx

from marqueed.plex import ClientIdentity, PlexAccount, PlexServer, is_allowed_image_path, normalize_item
from marqueed.plex.client import poll_pin

from .conftest import LOCAL, SERVER_TOKEN, USER_TOKEN

IDENT = ClientIdentity(client_id="marquee-test", device_name="testbox")


async def test_pin_link_and_server_choice(plex_transport):
    transport, calls = plex_transport
    async with httpx.AsyncClient(transport=transport) as http:
        acct = PlexAccount(http, IDENT)
        pin = await acct.create_pin()
        assert (pin.id, pin.code) == (42, "ABCD")
        assert await poll_pin(acct, pin, interval=0, attempts=1) == USER_TOKEN

        servers = await acct.servers(USER_TOKEN)
        assert [s.name for s in servers] == ["FuturePlex"]  # players are filtered out
        order = [c.uri for c in servers[0].ordered_connections()]
        assert order[0] == LOCAL and order[-1].startswith("https://relay")
        assert await acct.pick_connection(servers[0]) == LOCAL
    # every request identified itself to Plex
    assert all(r.headers["X-Plex-Client-Identifier"] == "marquee-test" for r in calls)


async def test_home_hubs_normalized_and_token_kept_out(plex_transport):
    transport, _ = plex_transport
    async with httpx.AsyncClient(transport=transport) as http:
        hubs = await PlexServer(http, LOCAL, SERVER_TOKEN, IDENT).home_hubs()
    assert [h["title"] for h in hubs] == ["Continue Watching"]  # empty hubs dropped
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
