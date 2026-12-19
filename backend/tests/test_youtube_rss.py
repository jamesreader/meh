import time
from datetime import datetime, timezone

import httpx

from mehd.youtube.account import iso_seconds
from mehd.youtube.client import normalize_video
from mehd.youtube.rss import ChannelFeeds, merged, parse

from .test_youtube import entry


def iso(days_ago: float) -> str:
    return datetime.fromtimestamp(time.time() - days_ago * 86400, timezone.utc).isoformat()


def feed(cid: str, name: str, videos: list[tuple[str, str, float]]) -> str:
    """A channel's Atom feed as YouTube serves it: (video id, title, days ago)."""
    entries = "".join(f"""
 <entry>
  <id>yt:video:{vid}</id><yt:videoId>{vid}</yt:videoId><yt:channelId>{cid[2:]}</yt:channelId>
  <title>{title}</title>
  <author><name>{name}</name></author>
  <published>{iso(ago)}</published>
  <media:group><media:title>{title}</media:title><media:description>About {title}</media:description>
   <media:community><media:statistics views="12345"/></media:community></media:group>
 </entry>""" for vid, title, ago in videos)
    return f"""<?xml version="1.0" encoding="UTF-8"?>
<feed xmlns:yt="http://www.youtube.com/xml/schemas/2015" xmlns:media="http://search.yahoo.com/mrss/" xmlns="http://www.w3.org/2005/Atom">
 <title>{name}</title>{entries}
</feed>"""


def test_a_channel_feed_becomes_meh_items_newest_first():
    items = parse(feed("UCabc", "Level1Techs", [("aaaaaaaaaa1", "Old one", 9), ("aaaaaaaaaa2", "New one", 1)]))
    assert [v["id"] for v in items] == ["aaaaaaaaaa2", "aaaaaaaaaa1"]
    v = items[0]
    assert v["channel_id"] == "UCabc" and v["channel"] == "Level1Techs" and v["title"] == "New one"
    assert v["subtitle"] == "Level1Techs · 12.3K views · 1 day ago"
    assert v["still"] == "https://i.ytimg.com/vi/aaaaaaaaaa2/hq720.jpg"


def test_merged_is_newest_first_across_channels_and_drops_old():
    a = parse(feed("UCa", "A", [("aaaaaaaaaa1", "a1", 2), ("aaaaaaaaaa2", "a2", 40)]))
    b = parse(feed("UCb", "B", [("bbbbbbbbbb1", "b1", 1), ("bbbbbbbbbb2", "b2", 3)]))
    assert [v["id"] for v in merged({"UCa": a, "UCb": b}, 10)] == ["bbbbbbbbbb1", "aaaaaaaaaa1", "bbbbbbbbbb2"]
    assert [v["id"] for v in merged({"UCa": a, "UCb": b}, 2)] == ["bbbbbbbbbb1", "aaaaaaaaaa1"]


async def test_feeds_are_cached_and_shorts_are_dropped():
    asked: list[str] = []

    def handler(req: httpx.Request) -> httpx.Response:
        asked.append(f"{req.method} {req.url.path}")
        if req.url.path == "/feeds/videos.xml":
            return httpx.Response(200, text=feed("UCa", "A", [("shortshort1", "A Short", 1), ("longlonglo1", "A video", 2),
                                                              ("knownlong01", "Known long", 3)]))
        if req.url.path == "/shorts/shortshort1":
            return httpx.Response(200)
        return httpx.Response(303, headers={"location": "https://www.youtube.com/watch?v=x"})

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as http:
        f = ChannelFeeds(http)
        items = await f.channel("UCa")
        assert await f.channel("UCa") is items  # cached
        kept = await f.no_shorts(items, {"knownlong01": 600, "shortshort1": 30})
        assert [v["id"] for v in kept] == ["longlonglo1", "knownlong01"]
        assert kept[1]["duration_ms"] == 600_000
        # a video known to be long isn't asked about; what was asked is remembered
        await f.no_shorts(items, {"knownlong01": 600})
    assert asked.count("GET /feeds/videos.xml") == 1
    assert "HEAD /shorts/knownlong01" not in asked and asked.count("HEAD /shorts/shortshort1") == 1


async def test_a_feed_that_fails_leaves_a_gap_not_an_error():
    async with httpx.AsyncClient(transport=httpx.MockTransport(lambda r: httpx.Response(500))) as http:
        assert await ChannelFeeds(http).channel("UCa") == []


def test_iso_durations():
    assert iso_seconds("PT1H2M3S") == 3723 and iso_seconds("PT45S") == 45 and iso_seconds("P1DT1M") == 86460
    assert iso_seconds("") == 0 and iso_seconds("nonsense") == 0


def test_youtube_tab_without_cookies_has_his_channels_playlists_and_trailers(tmp_path, plex_transport):
    """The cookies are stale (every cookie feed fails) but Google sign-in works: the tab still has
    Subscriptions, a row per favourite channel, his playlists and new trailers."""
    from .test_app import linked_client

    class StaleYouTube:
        signed_in = True

        async def feed(self, name, limit):
            raise RuntimeError("Use --cookies-from-browser or --cookies for the authentication")

        async def search(self, q, limit, newest=False):
            return [normalize_video(entry(9, "Dune: Part Three | Official Trailer"))]

    class Google:
        signed_in = configured = True
        pending = None

        def profile(self):
            return {"name": "James"}

        async def subscriptions(self):
            return [{"id": "UCa", "title": "Level1Techs", "thumb": None}, {"id": "UCb", "title": "Lex Fridman", "thumb": None},
                    {"id": "UCc", "title": "Quiet channel", "thumb": None}]

        async def playlists(self):
            return [{"id": "PL1", "title": "Favorites", "count": 2}, {"id": "PL2", "title": "Empty", "count": 0}]

        async def playlist_items(self, pid, limit):
            return [normalize_video(entry(7, "A favourite"))]

        async def durations(self, ids):
            return {i: 30 if i.startswith("short") else 0 if i.startswith("live") else 900 for i in ids}

    feeds = {"UCa": feed("UCa", "Level1Techs", [("aaaaaaaaaa1", "Homelab", 1), ("shortshort1", "A Short", 0.5),
                                                ("livelivel01", "LIVE now", 0.1), ("aaaaaaaaaa2", "NAS", 5),
                                                ("aaaaaaaaaa3", "Router", 8), ("aaaaaaaaaa4", "Old review", 60)]),
             "UCb": feed("UCb", "Lex Fridman", [("bbbbbbbbbb1", "Podcast", 3), ("bbbbbbbbbb2", "Podcast 2", 20),
                                                ("bbbbbbbbbb3", "Podcast 3", 40), ("bbbbbbbbbb4", "Podcast 4", 70)]),
             "UCc": feed("UCc", "Quiet channel", [(f"cccccccccc{i}", "Ages ago", 200 + i) for i in range(5)])}

    def handler(req: httpx.Request) -> httpx.Response:
        if req.url.path == "/feeds/videos.xml":
            return httpx.Response(200, text=feeds[req.url.params["channel_id"]])
        return httpx.Response(200 if req.url.path.startswith("/shorts/short") else 303)

    async def nothing():
        return None

    transport, _ = plex_transport
    with linked_client(tmp_path, transport) as c:
        d = c.app.state.d
        d.youtube, d.google, d.park_thumbs.warm = StaleYouTube(), Google(), nothing
        d.channel_feeds = ChannelFeeds(httpx.AsyncClient(transport=httpx.MockTransport(handler)))
        body = c.get("/api/youtube/home").json()
        rows = {r["id"]: r for r in body["rows"]}
        assert list(rows) == ["yt.subs", "yt.ch.UCa", "yt.ch.UCb", "yt.pl.PL1", "yt.trailers"]
        # newest first across his channels, the last month only, no Shorts or live streams
        assert [v["id"] for v in rows["yt.subs"]["items"]] == ["aaaaaaaaaa1", "bbbbbbbbbb1", "aaaaaaaaaa2", "aaaaaaaaaa3",
                                                               "bbbbbbbbbb2"]
        # a favourite channel's row is its latest, whatever their age; the quiet channel gets none
        assert [v["id"] for v in rows["yt.ch.UCa"]["items"]] == ["aaaaaaaaaa1", "aaaaaaaaaa2", "aaaaaaaaaa3", "aaaaaaaaaa4"]
        assert rows["yt.subs"]["items"][0]["duration_ms"] == 900_000
        assert rows["yt.ch.UCa"]["title"] == "Level1Techs" and rows["yt.pl.PL1"]["title"] == "Favorites"
        assert len(body["channels"]) == 3 and len(body["playlists"]) == 2
        # a hand-picked list comes second, under his first row
        from mehd.youtube.lists import Lists
        picked = tmp_path / "lists.json"
        picked.write_text('{"lists": [{"id": "cozy", "title": "Cozy", "videos": [{"id": "PyME9McPhzI"}]}]}')
        d.yt_lists = Lists(picked)
        ids = [r["id"] for r in c.get("/api/youtube/home").json()["rows"]]
        assert ids[:2] == ["yt.subs", "yt.list.cozy"]

        # Star (Kara's favorites, 2026-12-19): starred videos lead their row, the latest first
        picked.write_text('{"lists": [{"id": "cozy", "title": "Cozy", "videos": [{"id": "PyME9McPhzI"}, '
                          '{"id": "p-b7fFVQtNE"}, {"id": "kH-ejqOMqeA"}]}]}')
        d.yt_lists = Lists(picked, stars=tmp_path / "stars.json")
        d.google = type("SignedOut", (), {"signed_in": False})()  # the player's other buttons aren't the point here
        st = c.get("/api/youtube/video/kH-ejqOMqeA").json()
        assert st["list"] == "Cozy" and st["starred"] is False
        assert c.post("/api/youtube/video/kH-ejqOMqeA/star", json={"on": True}).json()["list"] == "Cozy"
        assert c.post("/api/youtube/video/p-b7fFVQtNE/star", json={"on": True}).status_code == 200
        row = c.get("/api/youtube/lists?place=home").json()["rows"][0]["items"]
        assert [(v["id"], v["starred"]) for v in row] == [("p-b7fFVQtNE", True), ("kH-ejqOMqeA", True), ("PyME9McPhzI", False)]
        c.post("/api/youtube/video/p-b7fFVQtNE/star", json={"on": False})
        assert Lists(picked, stars=tmp_path / "stars.json").starred("kH-ejqOMqeA")  # kept on the box
        assert [v["id"] for v in c.get("/api/youtube/lists").json()["rows"][0]["items"]][:2] == ["kH-ejqOMqeA", "PyME9McPhzI"]
        assert c.get("/api/youtube/video/aaaaaaaaaa1").json()["list"] is None  # not hand-picked: no Star
        assert c.post("/api/youtube/video/aaaaaaaaaa1/star", json={"on": True}).status_code == 404


def test_a_seasonal_list_shows_only_in_its_season(tmp_path):
    """Kara's Christmas fireplaces: mid-November to Epiphany, across New Year."""
    import datetime as dt
    import json

    from mehd.youtube.lists import Lists
    f = tmp_path / "lists.json"
    vid = {"id": "kH-ejqOMqeA", "title": "Christmas fire", "channel": "c", "channel_id": "UCx", "duration": 3600}
    f.write_text(json.dumps({"lists": [{"id": "xmas", "title": "Christmas", "season": ["11-15", "01-06"], "videos": [vid]},
                                       {"id": "always", "title": "Always", "videos": [vid]}]}))
    rows = lambda d: [r["title"] for r in Lists(f).rows("home", d)]
    assert rows(dt.date(2026, 12, 19)) == ["Christmas", "Always"]
    assert rows(dt.date(2027, 1, 6)) == ["Christmas", "Always"]
    assert rows(dt.date(2027, 1, 7)) == ["Always"]
    assert rows(dt.date(2027, 7, 4)) == ["Always"]
    assert rows(dt.date(2027, 11, 15)) == ["Christmas", "Always"]
