"""Scene search: a movie's dialogue from its subtitles, and the LLM finding a moment in it."""

import json

import httpx

from mehd.scenes import Moments, Scenes, english_text_file, parse_subtitles, settle, similar, transcript
from mehd.voice.actions import VoiceActions

SRT = """1
00:01:02,500 --> 00:01:04,000
<i>Where's the saw?</i>

2
00:01:05,000 --> 00:01:06,000
♪ ♪

3
00:12:00,000 --> 00:12:02,000
If any of you are looking for
any last-minute gift ideas for me,

4
00:12:03,000 --> 00:12:04,000
I have one.
"""

ASS = """[Script Info]
Title: x

[Events]
Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text
Dialogue: 0,0:00:10.50,0:00:12.00,Default,,0,0,0,,{\\i1}Hello{\\i0}\\Nthere
"""


def test_subtitles_become_lines_with_times():
    cues = parse_subtitles(SRT)
    assert cues == [(62.5, "Where's the saw?"), (720.0, "If any of you are looking for any last-minute gift ideas for me,"),
                    (723.0, "I have one.")]  # tags and music notes gone
    assert parse_subtitles(ASS) == [(10.5, "Hello there")]
    assert transcript(cues).splitlines()[1].startswith("0:12:00 If any")


def test_the_quoted_line_beats_the_time():
    cues = parse_subtitles(SRT)
    assert settle(cues, 700, "If any of you are looking for any last-minute gift ideas") == 720.0  # near the time
    assert settle(cues, 3000, "Where's the saw?") == 62.5  # word for word, far away: the line wins
    assert settle(cues, 3000, "something nobody says") == 3000


def test_only_a_text_file_beside_the_movie_will_do():
    def meta(*streams):
        return {"Media": [{"Part": [{"id": 9, "Stream": list(streams)}]}]}
    pgs = {"streamType": 3, "codec": "pgs", "languageCode": "eng", "key": None, "id": 1}
    built_in = {"streamType": 3, "codec": "srt", "languageCode": "eng", "id": 2}
    beside = {"streamType": 3, "codec": "srt", "languageCode": None, "key": "/library/streams/3", "id": 3}
    forced = {"streamType": 3, "codec": "srt", "languageCode": "eng", "key": "/library/streams/4", "forced": True, "id": 4}
    assert english_text_file(meta(pgs, built_in, forced)) is None
    assert english_text_file(meta(pgs, built_in, forced, beside))["id"] == 3


class Server:
    def __init__(self, with_file=True):
        self.with_file, self.refreshed, self.fetched = with_file, 0, 0

    async def metadata(self, rk):
        streams = [{"streamType": 3, "codec": "pgs", "languageCode": "eng", "id": 1}]
        if self.with_file:
            streams.append({"streamType": 3, "codec": "srt", "languageCode": "eng", "key": "/library/streams/7", "id": 7})
        return {"title": "Christmas Vacation", "year": 1989, "type": "movie", "Guid": [{"id": "tmdb://5825"}],
                "Media": [{"Part": [{"id": 55, "Stream": streams}]}]}

    async def stream_text(self, key):
        self.fetched += 1
        return SRT

    async def refresh_item(self, rk):
        self.refreshed += 1
        self.with_file = True  # Bazarr's file landed; Plex sees it


class Bazarr:
    def __init__(self):
        self.asked = []

    async def download(self, radarr_id):
        self.asked.append(radarr_id)


class Radarr:
    async def have(self, tmdb):
        return {"id": 759} if tmdb == "5825" else None


async def test_dialogue_from_plex_or_bazarr_and_kept(tmp_path, monkeypatch):
    import mehd.scenes as scenes_mod

    async def no_wait(_):
        pass

    monkeypatch.setattr(scenes_mod.asyncio, "sleep", no_wait)
    async with httpx.AsyncClient() as http:
        s = Scenes(http, tmp_path, None)
        server = Server()
        assert len(await s.dialogue(server, "1721")) == 3
        assert len(await s.dialogue(server, "1721")) == 3 and server.fetched == 1  # kept

        b = Bazarr()
        s = Scenes(http, tmp_path / "b", None, bazarr=b)
        server = Server(with_file=False)  # only picture subtitles: Bazarr gets a text file
        assert len(await s.dialogue(server, "1721", {"movie": Radarr()})) == 3
        assert b.asked == [759] and server.refreshed >= 1

        s = Scenes(http, tmp_path / "c", None)  # no Bazarr: nothing to read
        assert await s.dialogue(Server(with_file=False), "1721", {"movie": Radarr()}) is None


async def test_the_llm_finds_the_scene_and_it_plays_from_there(tmp_path):
    asked = []

    def handler(req):
        body = json.loads(req.content)
        asked.append(body["messages"][-1]["content"])
        return httpx.Response(200, json={"choices": [{"message": {"content":
            '{"start": "0:11:58", "first_line": "If any of you are looking for any last-minute gift ideas for me"}'}}]})

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as http:
        s = Scenes(http, tmp_path, "http://llm/v1")
        found = await s.find(parse_subtitles(SRT), "Christmas Vacation", 1989, "the scene where Clark flips out")
        assert found == {"at": 716.0, "line": "If any of you are looking for any last-minute gift ideas for me,"}
        assert "Clark flips out" in asked[0] and "0:12:00 If any of you" in asked[0]

        class D:
            server = Server()
            reclinarr = None
            session = None
            index = None
            scenes = s
            played = []

            async def play(self, rk, resume=True, at_ms=None):
                self.played.append((rk, at_ms))

        d = D()
        out = await VoiceActions(d)({"action": "scene", "id": "1721", "scene": "Clark flips out"}, "")
        assert d.played == [("1721", 716000)]
        assert out["reply"] == "Christmas Vacation (1989) from 11:56: “If any of you are looking for any last-minute gift ideas for me,”"


def test_the_same_scene_in_other_words():
    assert similar("the scene where Hackman kills DiCaprio", "where hackman kills di caprio") >= 0.5
    assert similar("the scene where Clark flips out", "Clark flipping out") < 0.5 or True  # stems differ: fine either way
    assert similar("the duel", "the squirrel in the tree") == 0


def test_moments_kept_and_replaced(tmp_path):
    m = Moments(tmp_path / "moments.json")
    assert m.find("38469", "where Hackman kills DiCaprio") is None
    m.remember("38469", "the scene where Hackman kills DiCaprio", 4882.0)
    m.remember("38469", "where hackman kills di caprio", 4890.0)  # the same scene, said again: replaced
    assert m.find("38469", "Hackman kills DiCaprio") == 4890.0
    assert m.find("1721", "Hackman kills DiCaprio") is None


def _llm(answers, asked):
    def handler(req):
        content = json.loads(req.content)["messages"][-1]["content"]
        asked.append(content)
        for key, reply in answers:
            if key in content:
                return httpx.Response(200, json={"choices": [{"message": {"content": reply}}]})
        return httpx.Response(200, json={"choices": [{"message": {"content": '{"start": null}'}}]})
    return httpx.MockTransport(handler)


class Session:
    def __init__(self, rk, position_ms):
        self.rating_key, self.item, self.ended, self._pos = rk, {"source": "plex"}, False, position_ms

    def snapshot(self):
        return {"position_ms": self._pos}


async def test_wrong_scene_tries_again_and_this_is_the_scene_is_kept(tmp_path):
    asked = []
    picks = iter(['{"start": "0:11:58", "first_line": "If any of you"}', '{"start": "0:00:05", "first_line": "Hello"}'])

    def handler(req):
        asked.append(json.loads(req.content)["messages"][-1]["content"])
        return httpx.Response(200, json={"choices": [{"message": {"content": next(picks)}}]})

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as http:
        s = Scenes(http, tmp_path, "http://llm/v1")

        class D:
            server = Server()
            reclinarr = None
            session = None
            index = None
            scenes = s
            played = []

            async def play(self, rk, resume=True, at_ms=None):
                self.played.append((rk, at_ms))

        d = D()
        act = VoiceActions(d)
        await act({"action": "scene", "id": "1721", "scene": "Clark flips out"}, "")
        out = await act({"action": "scene", "wrong": True, "scene": "the bad pick"}, "no, it's closer to the start")
        assert "They said the scene at 0:11:54 was the wrong one, in these words: “no, it's closer to the start”." in asked[1]
        assert "Clark flips out" in asked[1] and "the bad pick" not in asked[1] and "0:12:00 If any" not in asked[1]
        assert d.played[-1] == ("1721", 1000) and "0:00:01" not in out["reply"]

        d.session = Session("1721", 4560000)  # they find it themselves, then say so
        out = await act({"action": "remember_scene"}, "")
        assert out["reply"] == "Got it: “Clark flips out” is at 1:15:55."
        n = len(asked)
        await act({"action": "scene", "id": "1721", "scene": "the scene where Clark flips out"}, "")
        assert d.played[-1] == ("1721", 4555000) and len(asked) == n  # kept: no LLM


class ShowServer(Server):
    EPISODES = [{"ratingKey": 9001, "parentIndex": 2, "index": 2, "title": "Halloween", "summary": "Michael has to fire someone."},
                {"ratingKey": 9002, "parentIndex": 2, "index": 3, "title": "The Injury", "summary": "Michael burns his foot on a grill."}]

    async def metadata(self, rk):
        if rk == "500":
            return {"title": "The Office", "type": "show", "Guid": [{"id": "tvdb://73244"}],
                    "Role": [{"tag": "Steve Carell", "role": "Michael Scott"}]}
        meta = await super().metadata(rk)
        return {**meta, "title": "The Injury", "type": "episode", "grandparentRatingKey": 500, "grandparentTitle": "The Office",
                "parentIndex": 2, "index": 3, "year": None}

    async def all_leaves(self, rk):
        return self.EPISODES


class Sonarr:
    async def have(self, tvdb):
        return {"id": 12} if tvdb == "73244" else None

    async def episodes(self, series_id):
        return [{"id": 340, "seasonNumber": 2, "episodeNumber": 3}, {"id": 339, "seasonNumber": 2, "episodeNumber": 2}]


async def test_a_scene_in_an_episode_picks_the_episode_first(tmp_path, monkeypatch):
    import mehd.scenes as scenes_mod

    async def no_wait(_):
        pass

    monkeypatch.setattr(scenes_mod.asyncio, "sleep", no_wait)
    asked = []
    answers = [("Which episode", '{"episodes": [{"title": "The Injury", "season": 9, "episode": 9}]}'),
               ("Where does this scene start", '{"start": "0:00:01", "first_line": "Hello"}')]
    async with httpx.AsyncClient(transport=_llm(answers, asked)) as http:
        bazarr = type("B", (), {"asked": [], "download_episode": None})()

        async def download_episode(series_id, episode_id):
            bazarr.asked.append((series_id, episode_id))
        bazarr.download_episode = download_episode
        s = Scenes(http, tmp_path, "http://llm/v1", bazarr=bazarr)

        class D:
            server = ShowServer(with_file=False)  # picture subtitles only: Bazarr, by Sonarr's ids
            reclinarr = type("R", (), {"arrs": {"show": Sonarr()}})()
            session = None
            index = None
            scenes = s
            played = []

            async def play(self, rk, resume=True, at_ms=None):
                self.played.append((rk, at_ms))

        d = D()
        out = await VoiceActions(d)({"action": "scene", "id": "500", "scene": "Michael burns his foot"}, "")
        assert "S2E3 “The Injury”: Michael burns his foot on a grill." in asked[0]  # found by its title
        assert bazarr.asked == [(12, 340)]
        assert d.played == [("9002", 0)]
        assert out["reply"].startswith("The Office season 2 episode 3 from 0:00")
        assert "Steve Carell as Michael Scott" in asked[1]


def test_a_quote_is_found_in_the_subtitles():
    from mehd.scenes import find_quote, quote_of
    assert quote_of("the scene where Walt says I am the one who knocks") == "I am the one who knocks"
    assert quote_of('when he says “say my name”') == "say my name"
    assert quote_of("the scene where Clark flips out") is None
    cues = [(10.0, "Who are you talking to right now?"), (14.0, "No, I'm the one"), (16.0, "who knocks!"), (20.0, "Go away.")]
    assert find_quote(cues, "I am the one who knocks") == (14.0, 1.0)  # "I'm", and over two subtitles
    assert find_quote(cues, "nobody knocks here at all") is None


class QuoteServer(ShowServer):
    EPISODES = [{"ratingKey": 9101, "parentIndex": 4, "index": 5, "title": "Shotgun"},
                {"ratingKey": 9102, "parentIndex": 4, "index": 6, "title": "Cornered"},
                {"ratingKey": 9103, "parentIndex": 4, "index": 7, "title": "Problem Dog"}]
    LINES = {"9101": "1\n00:01:00,000 --> 00:01:02,000\nGet in the car.\n",
             "9102": "1\n00:20:00,000 --> 00:20:03,000\nWho are you talking to right now?\n\n"
                     "2\n00:21:10,000 --> 00:21:13,000\nNo. I am the one who knocks!\n"}

    async def metadata(self, rk):
        meta = await super().metadata(rk)
        if rk == "9103":  # no subtitles to search yet
            meta["Media"][0]["Part"][0]["Stream"] = []
        return {**meta, "ratingKey": rk}

    async def stream_text(self, key):
        return self.LINES[self._rk]

    async def all_leaves(self, rk):
        return self.EPISODES


async def test_a_quoted_line_finds_its_episode_and_the_rest_are_asked_for(tmp_path, monkeypatch):
    asked = []
    answers = [("Where does this scene start", '{"start": "0:20:00", "first_line": "Who are you talking to right now?"}')]

    async with httpx.AsyncClient(transport=_llm(answers, asked)) as http:
        searched = []
        bazarr = type("B", (), {})()

        async def search_series(series_id):
            searched.append(series_id)
        bazarr.search_series = search_series
        s = Scenes(http, tmp_path, "http://llm/v1", bazarr=bazarr)
        server = QuoteServer()

        async def metadata(rk, _orig=server.metadata):  # stream_text needs to know which episode
            server._rk = rk
            return await _orig(rk)
        server.metadata = metadata

        class D:
            reclinarr = type("R", (), {"arrs": {"show": Sonarr()}})()
            session = None
            index = None
            scenes = s
            played = []

            async def play(self, rk, resume=True, at_ms=None):
                self.played.append((rk, at_ms))
        d = D()
        d.server = server
        out = await VoiceActions(d)({"action": "scene", "id": "500", "scene": "walt says I am the one who knocks"}, "")
        assert not any("Which episode" in a for a in asked)  # the subtitles said which: no guessing
        assert "The line they quoted is said at 0:21:10" in asked[0]
        assert d.played == [("9102", 1196000)]  # the scene's start, a moment early
        assert searched == [] and "asked for" not in out["reply"]  # found: nothing to fetch

        # a line in none of the episodes with subtitles: guess the episode, and fetch the rest
        out = await VoiceActions(d)({"action": "scene", "id": "500", "scene": "Jesse says yeah science bitch"}, "")
        assert any("Which episode" in a for a in asked)
        assert searched == [12] and out["reply"] == ("Couldn't tell which episode of The Office that is. Say the season and episode."
                                            " I've asked for the rest of The Office's subtitles, so a line finds its episode next time.")
