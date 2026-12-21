import asyncio
import json
import sys
from datetime import datetime, timedelta, timezone

import httpx
import pytest

from mehd.reclinarr import Radarr, Reclinarr, Sonarr
from mehd.state import Prefs, StateStore
from mehd.titles import PlexIndex, TitleKey, key_for

SOON = (datetime.now(timezone.utc) + timedelta(days=40)).strftime("%Y-%m-%dT00:00:00Z")
LATER = (datetime.now(timezone.utc) + timedelta(days=90)).strftime("%Y-%m-%dT00:00:00Z")


def tmdb_img(kind):
    return {"coverType": kind, "remoteUrl": f"https://image.tmdb.org/t/p/original/{kind}.jpg"}


MOVIES = {  # what Radarr knows, by TMDB id; "id" = it's in Radarr
    "603": {"title": "The Matrix", "year": 1999, "tmdbId": 603},  # in Plex
    "438631": {"title": "Dune", "year": 2021, "tmdbId": 438631, "overview": "Spice.", "runtime": 155,
               "genres": ["Science Fiction"], "certification": "PG-13", "studio": "Legendary",
               "ratings": {"imdb": {"value": 8.0}}, "youTubeTrailerId": "n9xhJrPXop4",
               "images": [tmdb_img("poster"), tmdb_img("fanart")]},
    "1170608": {"id": 12, "title": "Dune: Part Three", "year": 2026, "tmdbId": 1170608, "monitored": True,
                "hasFile": False, "status": "inCinemas", "inCinemas": "2026-12-15T00:00:00Z",
                "digitalRelease": LATER, "physicalRelease": SOON.replace(SOON[:4], str(int(SOON[:4]) + 1))},
    "693134": {"id": 13, "title": "Dune: Part Two", "year": 2024, "tmdbId": 693134, "hasFile": False},
    "100": {"id": 14, "title": "Downloaded", "year": 2020, "tmdbId": 100, "hasFile": True},
    # a telesync Radarr renamed (no release words left), on "Any", which never upgrades
    "500": {"id": 15, "title": "Cammed", "year": 2025, "tmdbId": 500, "hasFile": True, "monitored": False,
            "qualityProfileId": 1, "movieFile": {"relativePath": "Cammed (2025).mkv",
                                                 "quality": {"quality": {"name": "TELESYNC", "source": "telesync"}}}},
}
QUEUE = []  # more of Radarr's queue, for the test that needs it
SHOWS = {"81189": {"title": "Breaking Bad", "year": 2008, "tvdbId": 81189,
                   "seasons": [{"seasonNumber": 0}, {"seasonNumber": 1}, {"seasonNumber": 2}]}}


def arr_transport(log):
    def handler(req: httpx.Request) -> httpx.Response:
        assert req.headers["X-Api-Key"] in ("rk", "sk")
        p, q = req.url.path, req.url.params
        log.append((req.method, p, dict(q), json.loads(req.content) if req.content else None))
        if p == "/api/v3/movie" and req.method == "GET" and "tmdbId" in q:
            m = MOVIES.get(q["tmdbId"])
            return httpx.Response(200, json=[m] if m and "id" in m else [])
        if p == "/api/v3/movie" and req.method == "GET":
            return httpx.Response(200, json=[{"qualityProfileId": 4}, {"qualityProfileId": 4}, {"qualityProfileId": 1}])
        if p == "/api/v3/movie/lookup/tmdb":
            m = MOVIES.get(q["tmdbId"])
            return httpx.Response(200, json=m) if m else httpx.Response(404, json={})
        if p == "/api/v3/movie/lookup":
            return httpx.Response(200, json=[m for m in MOVIES.values() if q["term"].lower() in m["title"].lower()])
        if p == "/api/v3/movie" and req.method == "POST":
            return httpx.Response(201, json={**json.loads(req.content), "id": 99})
        if p.startswith("/api/v3/movie/") and req.method == "DELETE":
            return httpx.Response(200)
        if p in ("/api/v3/qualityprofile",):
            return httpx.Response(200, json=[{"id": 1, "name": "Any", "upgradeAllowed": False},
                                             {"id": 4, "name": "HD-1080p", "upgradeAllowed": True}])
        if p.startswith("/api/v3/queue/") and req.method == "DELETE":
            QUEUE[:] = [r for r in QUEUE if r["id"] != int(p.rsplit("/", 1)[1])]
            return httpx.Response(200)
        if p.startswith("/api/v3/movie/") and req.method == "PUT":
            return httpx.Response(202, json=json.loads(req.content))
        if p == "/api/v3/command" and req.method == "POST":
            return httpx.Response(201, json={"id": 1, **json.loads(req.content)})
        if p == "/api/v3/rootfolder":
            return httpx.Response(200, json=[{"id": 3, "path": "/mnt/media/Media/Movies"},
                                             {"id": 4, "path": "/mnt/mormedia/Media/Movies"}])
        if p == "/api/v3/queue":
            recs = [{"id": 70, "movieId": 13, "size": 1000, "sizeleft": 570, "estimatedCompletionTime": "2026-12-16T09:00:00Z"}, *QUEUE]
            return httpx.Response(200, json={"records": recs if "includeMovie" in q else []})
        if p == "/api/v3/series" and req.method == "GET" and "tvdbId" in q:
            return httpx.Response(200, json=[])
        if p == "/api/v3/series" and req.method == "GET":
            return httpx.Response(200, json=[])
        if p == "/api/v3/series/lookup":
            t = q["term"]
            return httpx.Response(200, json=[s for k, s in SHOWS.items() if t == f"tvdb:{k}" or t.lower() in s["title"].lower()])
        if p == "/api/v3/series" and req.method == "POST":
            return httpx.Response(201, json={**json.loads(req.content), "id": 7})
        raise AssertionError(f"unexpected {req.method} {p}")
    return httpx.MockTransport(handler)


class FakePlex:
    def __init__(self):
        self.library = [{"ratingKey": "1", "type": "movie", "Guid": [{"id": "tmdb://603"}, {"id": "imdb://tt0133093"}]}]
        self.scans = []

    async def sections(self):
        return [{"id": "1", "type": "movie"}, {"id": "2", "type": "show"}]

    async def section_guids(self, sid):
        await asyncio.sleep(0)  # a real request yields: lets concurrent checks interleave
        return [m for m in self.library if (m["type"] == "movie") == (sid == "1")]

    async def refresh_section(self, sid):
        self.scans.append(sid)


async def make(tmp_path, log, events):
    http = httpx.AsyncClient(transport=arr_transport(log))
    plex = FakePlex()

    async def emit(e):
        events.append(e)

    r = Reclinarr(Radarr(http, "http://arr:7878", "rk"), Sonarr(http, "http://arr:8989", "sk"), PlexIndex(plex),
                  StateStore(tmp_path), Prefs(tmp_path), emit, plex)
    return r, plex, http


def test_in_cinemas_with_no_home_date_yet():
    from mehd.reclinarr.service import _release
    now = datetime.now(timezone.utc)
    assert _release({"status": "inCinemas", "inCinemas": "2026-12-15T00:00:00Z"}, now) == {
        "date": "2026-12-15", "label": "In cinemas"}
    assert _release({"status": "released"}, now) is None


def test_title_keys():
    assert str(TitleKey.parse("movie:tmdb:603")) == "movie:tmdb:603"
    assert str(key_for({"type": "show", "Guid": [{"id": "imdb://tt1"}, {"id": "tvdb://81189"}]})) == "show:tvdb:81189"
    assert key_for({"type": "movie", "Guid": []}) is None


async def test_every_state_of_the_primary_button(tmp_path):
    log, events = [], []
    r, _, http = await make(tmp_path, log, events)
    async with http:
        st = lambda k: r.state(TitleKey.parse(k))  # noqa: E731
        assert (await st("movie:tmdb:603")) == {"key": "movie:tmdb:603", "state": "play", "id": "1"}
        assert (await st("movie:imdb:tt0133093"))["state"] == "play"  # the same movie, by IMDb
        get = await st("movie:tmdb:438631")
        assert get["state"] == "get"
        assert get["meta"]["poster"] == "https://image.tmdb.org/t/p/w500/poster.jpg"
        assert get["meta"]["trailer"] == "n9xhJrPXop4" and get["meta"]["rating"] == 8.0
        wanted = await st("movie:tmdb:1170608")
        # in cinemas already; at home: the digital date, not the disc one a year off
        assert wanted["state"] == "wanted" and wanted["release"] == {"date": LATER[:10], "label": "Digital"}
        acq = await st("movie:tmdb:693134")
        assert acq["state"] == "acquiring" and acq["progress"] == 0.43
        assert (await st("movie:tmdb:100"))["state"] == "almost"
        assert (await st("show:tvdb:81189"))["meta"]["seasons"] == 2  # specials don't count


async def test_a_download_radarr_wont_file_is_stuck_and_another_is_tried(tmp_path, monkeypatch):
    """Hustle (2022), 2026-12-20: Radarr took Hustle & Flow (2005), wouldn't file it, and it sat at 100 %."""
    monkeypatch.setitem(MOVIES, "705861", {"id": 21, "title": "Hustle", "year": 2022, "tmdbId": 705861, "hasFile": False,
                                           "monitored": True, "status": "released"})
    wrong = {"id": 71, "movieId": 21, "size": 1000, "sizeleft": 0, "status": "completed", "title": "Hustle.and.Flow.2005.1080p",
             "downloadId": "abc", "trackedDownloadStatus": "warning", "trackedDownloadState": "importBlocked"}
    monkeypatch.setattr(sys.modules[__name__], "QUEUE", [wrong])
    log, events = [], []
    r, _, http = await make(tmp_path, log, events)
    key = TitleKey.parse("movie:tmdb:705861")
    async with http:
        st = await r.state(key)
        assert st["state"] == "acquiring" and st["stuck"] == "Hustle.and.Flow.2005.1080p"
        assert (await r.state(TitleKey.parse("movie:tmdb:693134")))["stuck"] is None
        after = await r.retry(key)
        assert ("DELETE", "/api/v3/queue/71", {"removeFromClient": "true", "blocklist": "true", "skipRedownload": "true"}, None) in log
        assert [b for m, p, _, b in log if p == "/api/v3/command"] == [{"name": "MoviesSearch", "movieIds": [21]}]
        assert after["state"] == "wanted" and str(key) in r.tracked
        with pytest.raises(LookupError):
            await r.retry(key)
        # just finished, being filed: not stuck
        QUEUE.append({**wrong, "trackedDownloadStatus": "ok", "trackedDownloadState": "importPending"})
        assert (await r.state(key))["stuck"] is None


async def test_get_it_with_defaults_undo_and_arrival(tmp_path):
    log, events = [], []
    r, plex, http = await make(tmp_path, log, events)
    async with http:
        got = await r.get_it(TitleKey.parse("movie:tmdb:438631"))
        post = next(b for m, p, _, b in log if m == "POST")
        # the profile most of the library uses, the MorMedia folder, and a search right away
        assert post["qualityProfileId"] == 4 and post["rootFolderPath"] == "/mnt/mormedia/Media/Movies"
        assert post["addOptions"] == {"searchForMovie": True} and "id" not in post
        assert got["undo"] == 99 and "movie:tmdb:438631" in r.tracked

        await r.undo(TitleKey.parse("movie:tmdb:438631"))
        assert ("DELETE", "/api/v3/movie/99", {"deleteFiles": "false", "addImportExclusion": "false"}, None) in log
        assert r.tracked == {}

        # Get it again; then Plex has it: "It's here."
        await r.get_it(TitleKey.parse("movie:tmdb:438631"))
        assert await r.check_arrivals() == []
        plex.library.append({"ratingKey": "77", "type": "movie", "Guid": [{"id": "tmdb://438631"}]})
        assert await r.check_arrivals() == ["movie:tmdb:438631"]
        assert events[-1] == {"type": "arrival", "key": "movie:tmdb:438631", "id": "77", "title": "Dune"}
        assert r.tracked == {}
        await r.close()


async def test_shows_get_the_monitor_choice(tmp_path):
    log, events = [], []
    r, _, http = await make(tmp_path, log, events)
    async with http:
        await r.get_it(TitleKey.parse("show:tvdb:81189"), monitor="latest")
        post = next(b for m, p, _, b in log if m == "POST" and p == "/api/v3/series")
        assert post["addOptions"]["monitor"] == "latestSeason" and post["seasonFolder"] is True
        await r.close()


async def test_search_leaves_out_what_plex_has(tmp_path):
    log, events = [], []
    r, _, http = await make(tmp_path, log, events)
    async with http:
        found = await r.search("dune")
        assert [f["title"] for f in found] == ["Dune", "Dune: Part Three", "Dune: Part Two"]
        assert found[0]["key"] == "movie:tmdb:438631" and not found[0]["in_arr"] and found[1]["in_arr"]
        assert [f["title"] for f in await r.search("matrix")] == []  # Plex has it


async def test_a_quality_pick_never_pins_the_folder(tmp_path):
    """2026-12-16: Spaceballs went to /mnt/media, not MorMedia. A pick in Settings pins only what it
    picked; automatic stays automatic, null goes back to it, and a pinned folder that's gone falls back."""
    log, events = [], []
    r, _, http = await make(tmp_path, log, events)
    async with http:
        d = await r.defaults("movie")
        assert d["root"] == d["auto_root"] == "/mnt/mormedia/Media/Movies" and d["pinned_root"] is False
        assert d["profile"] == d["auto_profile"] == 4 and d["pinned_profile"] is False

        r.prefs.update(reclinarr_movie_profile=1)  # Quality: pins the profile, nothing else
        r.forget_defaults()
        d = await r.defaults("movie")
        assert (d["profile"], d["pinned_profile"]) == (1, True)
        assert (d["root"], d["pinned_root"]) == ("/mnt/mormedia/Media/Movies", False)
        assert r.prefs.get("reclinarr_movie_root") is None

        r.prefs.update(reclinarr_movie_root="/mnt/media/Media/Movies")  # Folder: pinned
        r.forget_defaults()
        assert (await r.defaults("movie"))["root"] == "/mnt/media/Media/Movies"
        r.prefs.update(reclinarr_movie_root=None)  # back to automatic
        r.forget_defaults()
        assert (await r.defaults("movie"))["root"] == "/mnt/mormedia/Media/Movies"

        r.prefs.update(reclinarr_movie_root="/mnt/gone/Movies", reclinarr_movie_profile=42)  # removed in Radarr
        r.forget_defaults()
        d = await r.defaults("movie")
        assert (d["root"], d["pinned_root"], d["profile"], d["pinned_profile"]) == ("/mnt/mormedia/Media/Movies", False, 4, False)
        await r.close()


async def test_its_here_once_when_everything_asks_at_once(tmp_path):
    """The poll, Plex's socket and a webhook can all look for the same import at the same moment."""

    log, events = [], []
    r, plex, http = await make(tmp_path, log, events)
    async with http:
        await r.get_it(TitleKey.parse("movie:tmdb:438631"))
        plex.library.append({"ratingKey": "77", "type": "movie", "Guid": [{"id": "tmdb://438631"}]})
        results = await asyncio.gather(r.check_arrivals(), r.check_arrivals(), r.check_arrivals())
        assert sorted(map(len, results)) == [0, 0, 1]
        assert [e for e in events if e["type"] == "arrival"] == [
            {"type": "arrival", "key": "movie:tmdb:438631", "id": "77", "title": "Dune"}]
        await r.close()


async def test_upgrade_a_cam_on_a_profile_that_never_upgrades(tmp_path):
    log, events = [], []
    r, _, http = await make(tmp_path, log, events)
    async with http:
        renamed = {"resolution": "1080p", "file": "Cammed (2025).mkv"}
        q = await r.quality(TitleKey.parse("movie:tmdb:500"), renamed)
        assert q == {"kind": "cinema", "label": "Telesync", "upgrade": True, "downloading": None}
        # SD, and its better copy already downloading
        sd = await r.quality(TitleKey.parse("movie:tmdb:693134"), {"resolution": "480p"})
        assert sd["kind"] == "sd" and sd["downloading"] == 0.43
        assert await r.quality(TitleKey.parse("movie:tmdb:100"), {"resolution": "1080p"}) is None
        # not in Radarr: worth knowing, nothing to press
        assert (await r.quality(TitleKey.parse("movie:tmdb:438631"), {"resolution": "SD"}))["upgrade"] is False

        log.clear()
        assert await r.upgrade(TitleKey.parse("movie:tmdb:500")) == {"profile": "HD-1080p", "changed": True}
        put = [e for e in log if e[0] == "PUT"]
        assert put[0][1] == "/api/v3/movie/15" and put[0][3]["qualityProfileId"] == 4 and put[0][3]["monitored"] is True
        assert put[0][3]["title"] == "Cammed"  # the whole record goes back, not just the changes
        assert [e[3] for e in log if e[1] == "/api/v3/command"] == [{"name": "MoviesSearch", "movieIds": [15]}]

        # already on a profile that upgrades, monitored: just the search
        MOVIES["500"].update(qualityProfileId=4, monitored=True)
        try:
            log.clear()
            assert await r.upgrade(TitleKey.parse("movie:tmdb:500")) == {"profile": "HD-1080p", "changed": False}
            assert not [e for e in log if e[0] == "PUT"]
        finally:
            MOVIES["500"].update(qualityProfileId=1, monitored=False)

        # Settings pins a profile that never upgrades: say so, change nothing
        r.prefs.update(reclinarr_movie_profile=1)
        r.forget_defaults()
        log.clear()
        try:
            await r.upgrade(TitleKey.parse("movie:tmdb:500"))
            raise AssertionError("upgraded on a profile without upgrades")
        except LookupError as e:
            assert "doesn't allow upgrades" in str(e)
        assert not [e for e in log if e[0] in ("PUT", "POST")]
        try:
            await r.upgrade(TitleKey.parse("movie:tmdb:438631"))
            raise AssertionError("upgraded a movie Radarr doesn't have")
        except LookupError as e:
            assert "doesn't have" in str(e)
