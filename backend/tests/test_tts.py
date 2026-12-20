import asyncio
import json
import stat

import httpx

from mehd.voice.service import Voice
from mehd.voice.tts import SEED, Speaker, speakable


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
