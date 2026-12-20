import asyncio
import base64
import json
import stat

import httpx

from mehd.voice.service import Voice
from mehd.voice.tts import SEED, Speaker, pieces, speakable


def test_speakable():
    assert speakable("Breaking Bad season 4 episode 6 from 9:07: “I mean, even if I told you…”") == \
        "Breaking Bad season 4 episode 6 from 9:07: I mean, even if I told you."
    assert speakable("Christmas Vacation from 1:15:37.") == "Christmas Vacation from 1 hour 15."


def player(tmp_path, log):
    script = tmp_path / "play"
    script.write_text(f'#!/bin/sh\ncp "$1" {log}\n')
    script.chmod(script.stat().st_mode | stat.S_IEXEC)
    return str(script)


async def test_a_reply_is_said_with_the_same_direction_and_seed_and_playback_ducks(tmp_path):
    asked, ducks = [], []

    def handler(req):
        asked.append(json.loads(req.content))
        return httpx.Response(200, content=b"RIFFwav")

    async def duck(down):
        ducks.append(down)

    played = tmp_path / "played.wav"
    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as http:
        sp = Speaker(http, "http://tts/v1/", style="[female voice, calm]", player=player(tmp_path, played))
        sp.say("Paused.", duck)
        await sp._task
    assert asked[0]["input"] == "[female voice, calm] Paused." and asked[0]["seed"] == SEED
    assert asked[0]["response_format"] == "wav" and asked[0]["n_predict"] > 200
    assert played.read_bytes() == b"RIFFwav"
    assert ducks == [True, False]


def test_a_long_reply_is_said_in_pieces_of_whole_sentences():
    story = "Paul's family takes over Arrakis. " * 20
    parts = pieces(story.strip(), 100)
    assert len(parts) == 10 and all(len(p) <= 100 and p.endswith("Arrakis.") for p in parts)
    assert " ".join(parts) == story.strip()
    assert pieces("Paused.") == ["Paused."] and pieces("x" * 400 + ". Then.", 100) == ["x" * 400 + ".", "Then."]


async def test_a_long_reply_plays_piece_after_piece_with_one_duck(tmp_path):
    asked, ducks = [], []

    def handler(req):
        asked.append(json.loads(req.content)["input"])
        return httpx.Response(200, content=f"RIFF{len(asked)}".encode())

    async def duck(down):
        ducks.append(down)

    log = tmp_path / "played"
    script = tmp_path / "play"
    script.write_text(f'#!/bin/sh\ncat "$1" >> {log}; echo >> {log}\n')
    script.chmod(script.stat().st_mode | stat.S_IEXEC)
    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as http:
        sp = Speaker(http, "http://tts/v1", player=str(script))
        sp.say("Paul's family takes over Arrakis. " * 30, duck)
        await sp._task
    assert len(asked) == 4 and log.read_text().split() == ["RIFF1", "RIFF2", "RIFF3", "RIFF4"]
    assert ducks == [True, False]


async def test_a_failed_reply_is_only_logged_and_nothing_stays_ducked(tmp_path):
    ducks = []

    async def duck(down):
        ducks.append(down)
    async with httpx.AsyncClient(transport=httpx.MockTransport(lambda r: httpx.Response(500))) as http:
        sp = Speaker(http, "http://tts/v1", player=player(tmp_path, tmp_path / "x"))
        sp.say("Paused.", duck)
        await sp._task
    assert ducks == []


async def test_the_voice_reply_is_spoken_and_a_press_stops_it():
    said, hushed, events = [], [], []

    async def act(i, heard):
        return {"reply": "Paused.", "go": None}

    async def emit(e):
        events.append(e)
    v = Voice(None, "http://stt", act, emit, speak=said.append, hush=lambda: hushed.append(1))
    await v.say("pause")
    assert said == ["Paused."] and events[-1]["state"] == "done"
    v.utterance = None
    v._task = asyncio.get_running_loop().create_future()  # still busy: press only hushes
    await v.press()
    assert hushed == [1]


async def test_a_voice_clip_is_sent_with_every_reply_and_dropped_if_the_server_cant_clone(tmp_path):
    (tmp_path / "voice.wav").write_bytes(b"RIFFref")
    (tmp_path / "voice.txt").write_text("Hi, I'm the voice of your media center.\n")
    asked = []

    def clones(req):
        asked.append(json.loads(req.content))
        return httpx.Response(200, content=b"RIFFwav")
    async with httpx.AsyncClient(transport=httpx.MockTransport(clones)) as http:
        sp = Speaker(http, "http://tts/v1", voice=tmp_path / "voice.wav")
        await sp.audio("Paused.")
        await sp.audio("Turning it up.")
    assert [a["speaker_ref_text"] for a in asked] == ["Hi, I'm the voice of your media center."] * 2
    assert all(base64.b64decode(a["speaker_ref_b64"]) == b"RIFFref" for a in asked)

    asked.clear()

    def cant(req):
        body = json.loads(req.content)
        asked.append(body)
        if "speaker_ref_b64" in body:
            return httpx.Response(400, json={"error": {"message": 'this model has no voice encoder, "speaker_ref" cannot be used'}})
        return httpx.Response(200, content=b"RIFFwav")
    async with httpx.AsyncClient(transport=httpx.MockTransport(cant)) as http:
        sp = Speaker(http, "http://tts/v1", voice=tmp_path / "voice.wav")
        assert await sp.audio("Paused.") == b"RIFFwav"
        await sp.audio("Again.")
    assert ["speaker_ref_b64" in a for a in asked] == [True, False, False]


async def test_listening_and_talking_share_one_duck_and_the_volume_comes_back_once():
    from types import SimpleNamespace

    from mehd.app import DUCK, Daemon

    class Mpv:
        def __init__(self):
            self.volume = 100.0

        async def get(self, name):
            return self.volume

        async def set(self, name, value):
            self.volume = value
    d = SimpleNamespace(session=SimpleNamespace(ended=False), mpv=Mpv(), _ducks=0, _ducked_from=None)
    duck = Daemon._duck.__get__(d)
    await duck(True)   # a reply starts
    await duck(True)   # the mic is pressed over it: listening
    await duck(False)  # the reply, cut off, lets go
    assert d.mpv.volume == round(100 * DUCK)  # still down: listening
    await duck(False)  # done listening
    assert d.mpv.volume == 100
    await duck(False)  # an extra let-go changes nothing
    assert d.mpv.volume == 100 and d._ducks == 0


async def test_the_mic_turns_what_is_playing_down_while_it_listens():
    from mehd.voice.service import Voice

    from tests.test_voice import chunks_of, pcm
    ducks = []

    async def duck(down):
        ducks.append(down)

    async def emit(e):
        pass

    async def act(i, heard):
        return {"reply": "x", "go": None}
    v = Voice(None, "http://stt", act, emit, chunks=lambda: chunks_of(pcm(("quiet", 6.0))), duck=duck)  # type: ignore[arg-type]
    await v.press(hands_free=True)
    await asyncio.wait_for(v._task, 10)
    assert ducks == [True, False]
