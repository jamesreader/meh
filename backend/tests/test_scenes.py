"""Scene search: a movie's dialogue from its subtitles, and the LLM finding a moment in it."""

import json

import httpx

from mehd.scenes import Scenes, english_text_file, parse_subtitles, settle, transcript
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
        assert len(await s.dialogue(server, "1721", Radarr())) == 3
        assert b.asked == [759] and server.refreshed >= 1

        s = Scenes(http, tmp_path / "c", None)  # no Bazarr: nothing to read
        assert await s.dialogue(Server(with_file=False), "1721", Radarr()) is None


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
