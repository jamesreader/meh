from mehd.matchcheck import MatchCheck, judge, parse_release


def movie(rk, title, year, path, tmdb=None, guid=None, updated=100):
    return {"ratingKey": rk, "title": title, "year": year, "guid": guid or f"plex://movie/{rk}",
            "Guid": [{"id": f"tmdb://{tmdb}"}] if tmdb else [], "addedAt": 50, "updatedAt": updated,
            "Media": [{"Part": [{"file": path}]}], "summary": f"About {title}."}


RADARR = {"300 (2007)": {"title": "300", "year": 2007, "tmdbId": 1271, "path": "/m/300 (2007)"},
          "x-men (2000)": {"title": "X-Men: The Mutant Watch", "year": 2000, "tmdbId": 9, "path": "/m/X-Men (2000)"}}
RADARR = {k.lower(): v for k, v in RADARR.items()}


def test_what_a_file_says_it_is():
    r = parse_release("/m/300 (2007) {tmdb-1271}/300.2007.2160p.UHD.BluRay.x265-GRP.mkv")
    assert (r["name"], r["year"], r["ids"]) == ("300", 2007, {"tmdb": "1271"})
    r = parse_release("/dl/The.Thing.1982.REMASTERED.1080p.BluRay.x264-GRP.mkv")
    assert (r["name"], r["year"]) == ("The Thing", 1982)


def test_the_300_case_and_friends():
    # Radarr got the folder for 300; Plex matched a parody: wrong, and the fix is known
    f = judge(movie("1", "300: Bikini Warriors", 2007, "/m/300 (2007)/300.mkv", tmdb=555), RADARR)
    assert f["severity"] == "wrong" and f["want"]["search"] == "tmdb-1271"
    # the folder's own tag beats everything
    f = judge(movie("2", "Dune", 1984, "/m/Dune (2021) {tmdb-438631}/Dune.mkv", tmdb=841), {})
    assert f["severity"] == "wrong" and f["want"]["search"] == "tmdb-438631"
    # right is right
    assert judge(movie("3", "300", 2007, "/m/300 (2007)/300.mkv", tmdb=1271), RADARR) is None
    assert judge(movie("4", "Amélie", 2001, "/m/Amelie (2001)/Amelie.mkv", tmdb=194), {}) is None
    # Radarr disagrees but the folder agrees with Plex: James looks, nothing automatic
    f = judge(movie("5", "X-Men", 2000, "/m/X-Men (2000)/X-Men.mkv", tmdb=36657), RADARR)
    assert f["severity"] == "doubtful" and f["want"]["search"] == "tmdb-9"
    # unmatched, and names that don't fit, are doubtful
    assert judge(movie("6", "Xxx", None, "/m/xxx/xxx.mkv", guid="local://6"), {})["severity"] == "doubtful"
    f = judge(movie("7", "The Road Warrior", 1981, "/m/Mad Max 2 (1981)/Mad Max 2.mkv", tmdb=8810), {})
    assert f["severity"] == "doubtful" and f["want"] is None


class Store:
    def __init__(self):
        self.d = {}

    def get(self, k):
        return self.d.get(k)

    def update(self, **kw):
        self.d.update(kw)


class Prefs(dict):
    def get(self, k, default=None):
        return super().get(k, default)


class FakeServer:
    def __init__(self, items):
        self.items = items
        self.fixed = []

    async def sections(self):
        return [{"id": "1", "type": "movie"}, {"id": "2", "type": "show"}]

    async def section_guids(self, sid):
        return self.items if sid == "1" else []

    async def matches(self, rk, title, year=None):
        return {"items": [{"guid": f"plex://movie/for-{title}", "title": title, "year": year}]}

    async def fix_match(self, rk, guid, title, year):
        self.fixed.append((rk, guid))
        return True


class FakeRadarr:
    async def library(self):
        return list(RADARR.values())


async def test_a_run_asks_the_llm_only_about_name_doubts_and_fixes_only_when_allowed():
    items = [movie("1", "300: Bikini Warriors", 2007, "/m/300 (2007)/300.mkv", tmdb=555),
             movie("7", "The Road Warrior", 1981, "/m/Mad Max 2 (1981)/Mad Max 2.mkv", tmdb=8810),
             movie("8", "Heel", 2026, "/m/Good Boy (2026)/Good Boy.mkv", tmdb=77),
             movie("9", "Fine", 2020, "/m/Fine (2020)/Fine.mkv", tmdb=5)]
    asked, events = [], []

    async def ask(f):
        asked.append(f["title"])
        return {"same": f["title"] == "The Road Warrior", "why": "alternate title" if f["title"] == "The Road Warrior" else "different film"}

    async def emit(e):
        events.append(e)

    server, store = FakeServer(items), Store()
    mc = MatchCheck(server, store, Prefs(match_autofix=False), radarr=FakeRadarr(), ask=ask, emit=emit)
    r = await mc.run()
    assert sorted(asked) == ["Heel", "The Road Warrior"]  # 300's answer was already known
    assert {f["id"]: f["severity"] for f in r["findings"]} == {"1": "wrong", "8": "wrong"}
    assert server.fixed == [] and events[-1]["wrong"] == 2  # report-only by default

    # James says Heel is fine: gone until the match changes
    mc.dismiss("8")
    assert [f["id"] for f in mc.report()["findings"]] == ["1"]
    # the one press: Fix
    assert await mc.fix(mc.report()["findings"][0]) and server.fixed == [("1", "plex://movie/for-tmdb-1271")]
    assert mc.report()["findings"] == []

    # with "fix clear cases" on, a new run fixes the known-id ones itself (the LLM's guesses stay for James)
    server.fixed.clear()
    mc = MatchCheck(server, Store(), Prefs(match_autofix=True), radarr=FakeRadarr(), ask=ask)
    r = await mc.run()
    assert server.fixed == [("1", "plex://movie/for-tmdb-1271")] and [f["id"] for f in r["findings"]] == ["8"]
    assert r["fixed"][0]["id"] == "1"


async def test_later_runs_look_only_at_what_changed():
    items = [movie("1", "300: Bikini Warriors", 2007, "/m/300 (2007)/300.mkv", tmdb=555, updated=100)]
    store = Store()
    mc = MatchCheck(FakeServer(items), store, Prefs(), radarr=FakeRadarr())
    assert (await mc.run())["checked"] == 1
    store.d["match_report"]["ran_at"] = 1000  # nothing has changed since
    r = await mc.run()
    assert r["checked"] == 0 and [f["id"] for f in r["findings"]] == ["1"]  # still listed until dealt with
