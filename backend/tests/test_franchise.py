import asyncio

from mehd.franchise import Franchises, pick_next, short_name


def film(i, watched=False, offset=0, last=0):
    return {"item": {"id": str(i), "watched": watched, "view_offset_ms": offset}, "last_viewed": last}


def missing():
    return {"item": None, "last_viewed": 0}


def test_names():
    assert short_name("TRON Collection") == "TRON"
    assert short_name("The Lord of the Rings Collection") == "The Lord of the Rings"
    assert short_name("Collection") == "Collection"


def test_the_playlist_starts_where_he_is():
    # nothing watched: the first one Plex has
    assert pick_next([missing(), film(1), film(2)]) == (1, "start")
    # part-watched wins, the most recent of them
    assert pick_next([film(0, True, last=50), film(1, offset=9, last=10), film(2, offset=9, last=20)]) == (2, "resume")
    # a rewatch in progress counts as part-watched
    assert pick_next([film(0, True, offset=5, last=5), film(1)]) == (0, "resume")
    # after the last one finished, not the first gap
    assert pick_next([film(0), film(1, True, last=10), film(2), film(3)]) == (2, "next")
    # watched out of order: the one after the most recent
    assert pick_next([film(0, True, last=30), film(1), film(2, True, last=10), film(3)]) == (1, "next")
    # nothing left after the last: the earlier gap
    assert pick_next([film(0), film(1, True, last=10), film(2, True, last=20)]) == (0, "next")
    # a film Plex doesn't have is skipped over
    assert pick_next([film(0, True, last=10), missing(), film(2)]) == (2, "next")
    # all watched: start again
    assert pick_next([film(0, True, last=1), film(1, True, last=2)]) == (0, "again")
    assert pick_next([missing()]) == (None, "none")


class FakeRadarr:
    def __init__(self):
        self.calls = 0

    async def collections(self):
        self.calls += 1
        return [
            {"tmdbId": 63043, "title": "TRON Collection", "overview": "Into the grid.",
             "images": [{"coverType": "fanart", "remoteUrl": "https://image.tmdb.org/t/p/original/grid.jpg"}],
             "movies": [
                 {"tmdbId": 1104845, "title": "TRON: Ares", "year": 2025},
                 {"tmdbId": 97, "title": "TRON", "year": 1982, "overview": "Flynn.", "runtime": 96,
                  "images": [{"coverType": "poster", "remoteUrl": "https://image.tmdb.org/t/p/original/tron.jpg"}]},
                 {"tmdbId": 20526, "title": "TRON: Legacy", "year": 2010},
                 {"tmdbId": 9, "title": "Untitled TRON Sequel", "year": 0},
             ]},
            {"tmdbId": 5, "title": "Lonely Collection", "movies": [{"tmdbId": 6, "title": "One", "year": 2001},
                                                                   {"tmdbId": 7, "title": "Two", "year": 0}]},
        ]


class FakeIndex:
    by = {"movie:tmdb:20526": "300", "movie:tmdb:1104845": "400"}

    async def find(self, key, fresh=False):
        return self.by.get(str(key))


class FakeServer:
    async def metadata(self, rk, **extra):
        assert extra.get("includeExtras") == 1
        if rk == "300":
            return {"ratingKey": "300", "type": "movie", "title": "TRON: Legacy", "year": 2010, "duration": 1000,
                    "viewCount": 1, "lastViewedAt": 100, "art": "/library/metadata/300/art/1",
                    "Extras": {"Metadata": [{"ratingKey": "301", "type": "clip", "title": "Trailer", "extraType": 1}]}}
        return {"ratingKey": "400", "type": "movie", "title": "TRON: Ares", "year": 2025, "duration": 1000}


def test_the_franchise_page():
    radarr = FakeRadarr()
    f = Franchises(radarr, FakeServer(), FakeIndex())

    async def run():
        assert await f.for_movie("20526") == {"id": "63043", "title": "TRON", "count": 3}
        assert await f.for_movie("6") is None  # a series of one released film isn't one
        assert await f.for_movie("424242") is None
        return await f.page("63043")

    p = asyncio.run(run())
    assert radarr.calls == 1  # kept, not asked again
    assert p["title"] == "TRON" and p["years"] == [1982, 2025]
    assert [x["title"] for x in p["films"]] == ["TRON", "TRON: Legacy", "TRON: Ares"]  # release order, no "Untitled"
    tron = p["films"][0]
    assert tron["missing"] and tron["source"] == "reclinarr" and tron["id"] == "movie:tmdb:97"
    assert "w500" in tron["poster"] and tron["duration_ms"] == 96 * 60_000
    assert p["next"] == 2 and p["next_reason"] == "next"  # Legacy watched: Ares is up
    assert p["in_library"] == 2 and p["watched"] == 1
    assert p["extras"] == [{"film_id": "300", "film": "TRON: Legacy", "items": [p["extras"][0]["items"][0]]}]
    assert p["extras"][0]["items"][0]["type"] == "clip"
    assert "grid.jpg" in p["backdrop"]
    f.invalidate()
    asyncio.run(f.page("63043"))
    assert radarr.calls == 2


def test_the_franchises_view_lists_series_plex_has_two_of():
    idx = FakeIndex()
    idx.by_id = dict(FakeIndex.by)

    async def ensure():
        pass

    idx.ensure = ensure
    f = Franchises(FakeRadarr(), FakeServer(), idx)
    items = asyncio.run(f.list())
    assert [x["title"] for x in items] == ["TRON"]  # "Lonely" has one film Plex has (none, here)
    assert items[0]["type"] == "franchise" and items[0]["id"] == "63043"
    assert items[0]["subtitle"] == "3 films · 1982–2025" and "grid.jpg" in items[0]["backdrop"]
    assert (items[0]["leaf_count"], items[0]["child_count"]) == (2, 3)  # the badge: 2/3
