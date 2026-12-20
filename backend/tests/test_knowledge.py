"""Questions about what's on: the details and dialogue so far, Wikipedia, and who's on screen."""

import asyncio
import json
import shutil
import subprocess
from pathlib import Path

import httpx
import pytest

from mehd.voice import agent
from mehd.voice.knowledge import Knowledge, best_paragraphs, lines_before
from mehd.voice.service import Voice

CUES = [(60.0, "Hello there."), (3950.0, "DNA trail leads to that tent."), (4235.0, "I can't make a sun."),
        (4238.0, "I can only make something kind of like a sun."), (4300.0, "A later line they haven't heard.")]
META = {"title": "Superman", "year": 2025, "summary": "Superman fights Lex.", "Genre": [{"tag": "Action"}],
        "Director": [{"tag": "James Gunn"}],
        "Role": [{"tag": f"Actor {n}", "role": f"Part {n}"} for n in range(56)] + [{"tag": "Anthony Carrigan", "role": "Metamorpho"}]}


class Server:
    async def metadata(self, rk):
        return META if rk == "33385" else None

    async def search(self, q, n):
        return {"hubs": [{"id": "movie", "items": [{"id": "33385"}]}]}


class Scenes:
    async def dialogue(self, server, rk, arrs=None, on_fetch=None):
        return CUES


class Session:
    rating_key, position_ms, duration_ms, ended, paused = "33385", 4245_000, 7762_000, False, True
    item = {"source": "plex", "type": "movie", "title": "Superman", "year": 2025}


class Mpv:
    def __init__(self):
        self.asked = []

    async def command(self, *a, timeout=5):
        self.asked.append(a)
        Path(a[1]).write_bytes(b"\xff\xd8 a jpeg")


class D:
    def __init__(self, http=None):
        self.server, self.scenes, self.session, self.mpv, self.http, self.reclinarr = Server(), Scenes(), Session(), Mpv(), http, None


def test_lines_before_stops_at_now_and_keeps_the_newest():
    assert lines_before(CUES, 4245, 120, 5000) == "1:10:35 I can't make a sun.\n1:10:38 I can only make something kind of like a sun."
    assert lines_before(CUES, 4245, 600, 40) == "1:10:38 I can only make something kind of like a sun."


async def test_about_whats_playing_has_the_whole_cast_and_no_spoilers():
    out = await Knowledge(D()).about({})
    assert list(out)[:3] == ["playing_now_at", "just_said", "note"]  # first, so a cut-short answer keeps them
    assert out["playing_now_at"] == "1:10:45 of 2:09:22"
    assert out["just_said"].endswith("kind of like a sun.") and "DNA trail" not in out["just_said"]
    assert "DNA trail" in out["dialogue_last_ten_minutes"] and "later line" not in json.dumps(out)
    assert "Anthony Carrigan as Metamorpho" in out["cast"] and out["directed_by"] == ["James Gunn"]


async def test_look_up_finds_the_article_and_the_paragraphs_that_match():
    def handler(req):
        if req.url.params.get("list") == "search":
            return httpx.Response(200, json={"query": {"search": [{"title": "Superman (2025 film)"}, {"title": "Superman"}]}})
        text = ("Superman is a 2025 American superhero film.\n\n== Plot ==\nSpoilers here.\n\n"
                "== Production ==\nFilming took place at Trilith Studios in Atlanta and in Svalbard.\n\nThe score was by John Murphy.")
        return httpx.Response(200, json={"query": {"pages": {"1": {"extract": text}}}})
    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as http:
        out = await Knowledge(D(http)).look_up("superman 2025 filming locations")
    assert out["article"] == "Superman (2025 film)" and out["other_articles"] == ["Superman"]
    assert out["text"].startswith("Superman is a 2025") and "Trilith" in out["text"] and "Spoilers" not in out["text"]


def test_best_paragraphs_keeps_the_opening_and_marks_sections():
    text = "Intro.\n\n== Production ==\nFilmed in Ohio.\n\n== Music ==\nA song."
    assert best_paragraphs(text, "where filmed", 1000) == "Intro.\n\n[Production]\nFilmed in Ohio."


async def test_on_screen_sends_the_picture_the_cast_and_their_question():
    sent = []

    def handler(req):
        sent.append(json.loads(req.content))
        return httpx.Response(200, json={"choices": [{"message": {"content": "That's Metamorpho (Anthony Carrigan)."}}]})
    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as http:
        d = D(http)
        k = Knowledge(d)
        assert await k.on_screen("http://llm/v1", "default") == "That's Metamorpho (Anthony Carrigan)."
        await k.on_screen("http://llm/v1", "default", "who's the woman with the dark hair?")
    assert d.mpv.asked[0][0] == "screenshot-to-file" and d.mpv.asked[0][2] == "video"
    image, text = sent[0]["messages"][0]["content"]
    assert image["image_url"]["url"].startswith("data:image/jpeg;base64,")
    assert "Anthony Carrigan as Metamorpho" in text["text"] and "1:10:38 I can only make" in text["text"]
    assert "Say who is on screen" in text["text"] and "later line" not in text["text"]
    asked = sent[1]["messages"][0]["content"][1]["text"]
    assert "They asked: “who's the woman with the dark hair?”" in asked and "nobody like that" in asked


async def test_the_who_button_answers_like_voice_and_joins_the_conversation():
    events = []

    async def emit(e):
        events.append(e)

    async def act(i, heard):
        return {"reply": "x", "go": None}

    async def work():
        await asyncio.sleep(0)
        return "That's Metamorpho."
    v = Voice(None, None, act, emit)  # type: ignore[arg-type]
    out = await v.ask("Who's on screen?", "Looking at the screen…", work)
    assert events[0] == {"type": "voice", "state": "thinking", "heard": "Who's on screen?", "doing": "Looking at the screen…"}
    assert out["state"] == "done" and out["reply"] == "That's Metamorpho." and events[-1] == out
    assert v.convo.messages("S")[1:] == [{"role": "user", "content": "They said: “Who's on screen?”"},
                                         {"role": "assistant", "content": "That's Metamorpho."}]


def test_the_agent_has_the_question_tools():
    names = {t["name"] for t in agent.TOOLS}
    assert {"about", "on_screen", "look_up"} <= names <= {t["name"] for t in agent.TOOLS}
    assert {"about", "on_screen", "look_up"} <= agent.LOOKING
    assert agent.spoken("They're Lex's guards, and the man in the cell is Metamorpho.") is not None
    assert agent.spoken("They want to rewind to the battle.") is None


@pytest.mark.skipif(not shutil.which("ffmpeg"), reason="needs ffmpeg")
async def test_where_mpv_cant_screenshot_the_frame_comes_from_the_file(tmp_path):
    video = tmp_path / "v.mkv"
    subprocess.run(["ffmpeg", "-v", "error", "-f", "lavfi", "-i", "testsrc=size=1920x1080:rate=24:duration=3",
                    str(video)], check=True)

    class Refuses(Mpv):
        async def command(self, *a, timeout=5):
            raise RuntimeError("error running command")

        async def get(self, name):
            return {"path": str(video), "time-pos": 1.5}[name]
    d = D()
    d.mpv = Refuses()
    jpeg = await Knowledge(d).frame()
    assert jpeg and jpeg[:2] == b"\xff\xd8"
