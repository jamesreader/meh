import array
import asyncio
import json
import math

import httpx

from mehd.voice import agent, intent
from mehd.voice.actions import VoiceActions
from mehd.voice.audio import CHUNK, RATE, Utterance, level, wav_bytes
from mehd.voice.resolve import best_title, up_next
from mehd.voice.service import Voice


def pcm(*parts: tuple[str, float]) -> bytes:
    """Silence, "speech" (a 300 Hz tone; "soft" is a quarter as loud) and a dead mic (exact zeros),
    e.g. pcm(("quiet", 0.5), ("talk", 1.0))."""
    out = array.array("h")
    loud = {"talk": 9000, "soft": 2200}
    for kind, secs in parts:
        for n in range(int(secs * RATE)):
            out.append(int(loud[kind] * math.sin(2 * math.pi * 300 * n / RATE)) if kind in loud
                       else 0 if kind == "dead" else (n % 7) - 3)
    return out.tobytes()


async def chunks_of(data: bytes, realtime: bool = False):
    for i in range(0, len(data), CHUNK):
        if realtime:
            await asyncio.sleep(0.005)
        yield data[i:i + CHUNK]
    await asyncio.sleep(3600)  # a mic never runs out: only stopping ends it


async def test_hands_free_listening_ends_when_the_speaking_stops():
    u = Utterance(chunks_of(pcm(("quiet", 0.4), ("talk", 1.0), ("quiet", 3.0))), hands_free=True)
    got = await asyncio.wait_for(u.record(), 5)
    assert u.heard_speech and 3.0 <= len(got) / (RATE * 2) <= 3.6 and u.ended == "quiet"  # 0.4 + 1.0 + ~2 of quiet

    # a breath between words doesn't end it ("rewind ... five minutes")
    u = Utterance(chunks_of(pcm(("quiet", 0.4), ("talk", 0.4), ("quiet", 1.6), ("talk", 0.8), ("quiet", 3.0))), hands_free=True)
    got = await asyncio.wait_for(u.record(), 5)
    assert len(got) / (RATE * 2) >= 4.5

    # talking straight away, loud then softer: the soft words aren't taken for quiet (it used to
    # take the first 0.3 s for the room, which was the loud start, and end 1.5 s into the soft part)
    u = Utterance(chunks_of(pcm(("talk", 0.6), ("soft", 3.0), ("quiet", 3.0))), hands_free=True)
    got = await asyncio.wait_for(u.record(), 6)
    assert u.ended == "quiet" and len(got) / (RATE * 2) >= 5.4

    # the W3's mic button let go: the sound goes dead, and that ends it at once
    u = Utterance(chunks_of(pcm(("quiet", 0.4), ("talk", 0.6), ("quiet", 0.3), ("dead", 3.0))), hands_free=True)
    got = await asyncio.wait_for(u.record(), 5)
    assert u.ended == "released" and len(got) / (RATE * 2) <= 1.6

    u = Utterance(chunks_of(pcm(("quiet", 8.0))), hands_free=True, wait_s=2)
    got = await asyncio.wait_for(u.record(), 5)
    assert not u.heard_speech and abs(len(got) / (RATE * 2) - 2) < 0.1  # nobody spoke: gave up


async def test_held_talk_button_listens_until_let_go():
    u = Utterance(chunks_of(pcm(("talk", 0.5), ("quiet", 6.0)), realtime=True), hands_free=False)
    task = asyncio.create_task(u.record())
    await asyncio.sleep(0.3)
    assert not task.done()  # quiet doesn't end it while the button is held
    u.stop()
    await asyncio.wait_for(task, 2)
    assert level(pcm(("talk", 0.05))) > 0.1 > level(pcm(("quiet", 0.05)))
    offset = array.array("h", [12000 + (n % 7) - 3 for n in range(800)]).tobytes()
    assert level(offset) < 0.001  # the W3's wandering offset isn't sound
    assert wav_bytes(b"\0\0" * 10)[:4] == b"RIFF"


def test_quick_commands_need_no_llm():
    q = intent.quick
    assert q("Pause.") == {"action": "pause"} and q("play") == {"action": "resume"}
    assert q("Skip ahead five minutes.") == {"action": "seek", "seconds": 300}
    assert q("go back 30 seconds") == {"action": "seek", "seconds": -30}
    assert q("Paz.") == {"action": "pause"}  # how Granite hears a short, quiet "pause"
    # any amount, said any way (2026-12-19)
    for said, secs in [("Rewind 37 seconds.", -37), ("Fast forward a half hour.", 1800), ("fast forward half an hour", 1800),
                       ("back up a minute and a half", -90), ("rewind an hour and 15 minutes", -4500),
                       ("skip ahead two and a half minutes", 150), ("go back twenty-five minutes", -1500),
                       ("skip ahead 5 minutes and 30 seconds", 330), ("fast forward a couple of minutes", 120)]:
        assert q(said) == {"action": "seek", "seconds": secs}, said
    assert q("Go to the 45 minute mark.") == {"action": "seek", "to_seconds": 2700}
    assert q("jump to 1 hour 20 minutes") == {"action": "seek", "to_seconds": 4800}
    assert q("start it over") == {"action": "seek", "to_seconds": 0}
    assert q("Rewind to the beginning.") == q("rewind it all the way back to the start") == {"action": "seek", "to_seconds": 0}
    assert q("go 5 minutes") is None and q("rewind 5 minutes and turn it up") is None  # the agent's
    assert q("turn it up") == {"action": "volume", "steps": 4} and q("volume down 2") == {"action": "volume", "steps": -2}
    assert q("turn off the TV") == {"action": "tv_off"} and q("skip the intro") == {"action": "skip"}
    for bed in ("All right, time to go to bed.", "it's bedtime", "Okay, we're going to bed", "time for bed"):
        assert q(bed) == {"action": "tv_off"}, bed
    for on in ("turn the tv on.", "Turn on the TV", "turn the TV back on", "TV on"):
        assert q(on) == {"action": "tv_on"}, on
    assert q("play time to go to bed") is None and q("put on something for bedtime") is None
    assert q("play gran turismo") is None


def test_rules_without_an_llm():
    r = intent.rules
    assert r("get me doon part 3")["title"] == "doon part 3"
    assert r("play severance season 2 episode 3") | {} == {"action": "play", "title": "severance", "year": None, "kind": "show", "season": 2, "episode": 3}
    assert r("search youtube for knife sharpening") == {"action": "youtube", "query": "knife sharpening"}
    assert r("put on some eighties trailers") == {"action": "trailers", "channel": "80s"}
    assert r("what's the weather") == {"action": "unknown"}


LIB = [{"id": "1", "kind": "movie", "title": "Dune", "year": 1984}, {"id": "2", "kind": "movie", "title": "Dune", "year": 2021},
       {"id": "3", "kind": "movie", "title": "Dune: Part Two", "year": 2024}, {"id": "4", "kind": "show", "title": "Severance", "year": 2022},
       {"id": "5", "kind": "movie", "title": "Gran Turismo", "year": 2023}, {"id": "6", "kind": "movie", "title": "Rocky III", "year": 1982}]


def test_names_match_loosely_but_never_the_wrong_sequel():
    pick = lambda n, y=None: (best_title(LIB, n, y) or {}).get("id")  # noqa: E731
    assert pick("grand turismo") == "5" and pick("severence") == "4" and pick("doon part 2") == "3"
    assert pick("dune") == "2" and pick("dune", 1984) == "1" and pick("rocky 3") == "6"
    assert pick("dune part 3") is None and pick("rocky 4") is None and pick("the bear") is None
    assert best_title([{"id": "9", "kind": "movie", "title": "Deliverance", "year": 1972}], "Severance") is None
    eps = [{"parentIndex": 1, "index": 1, "viewCount": 1}, {"parentIndex": 1, "index": 2, "viewCount": 1},
           {"parentIndex": 2, "index": 1}, {"parentIndex": 2, "index": 2, "viewOffset": 500, "lastViewedAt": 9}]
    assert up_next(eps, 2, 1) is eps[2] and up_next(eps) is eps[3] and up_next(eps, 3, 1) is None


class FakeMpv:
    def __init__(self):
        self.calls = []

    async def set(self, k, v):
        self.calls.append(("set", k, v))

    async def seek(self, n, mode="relative"):
        self.calls.append(("seek", n, mode))


class FakeTV:
    def __init__(self):
        self.keys = []

    async def keypress(self, k):
        self.keys.append(k)

    async def wake_to_input(self):
        self.keys.append("woke")


class FakeIndex:
    titles = LIB

    async def ensure(self):
        pass


class FakeServer:
    async def detail(self, rk):
        return {"on_deck": {"id": "44", "parent_index": 2, "index": 3}}

    async def all_leaves(self, rk):
        return [{"ratingKey": 41, "parentIndex": 1, "index": 1}, {"ratingKey": 45, "parentIndex": 2, "index": 4}]


class FakeArr:
    def __init__(self, found):
        self.found = found

    async def lookup(self, term):
        return self.found


class FakeReclinarr:
    enabled = True

    def __init__(self):
        self.arrs = {"movie": FakeArr([{"title": "Dune: Part Three", "year": 2026, "tmdbId": 1170608}]), "show": FakeArr([])}

    async def state(self, key):
        return {"key": str(key), "state": "get", "id": None}


class FakeDaemon:
    def __init__(self):
        self.mpv, self.tv, self.index, self.server, self.reclinarr = FakeMpv(), FakeTV(), FakeIndex(), FakeServer(), FakeReclinarr()
        self.session = None
        self.park = None
        self.played = []

    async def play(self, rk, resume=True, at_ms=None):
        self.played.append(rk if at_ms is None else (rk, at_ms))


async def test_actions():
    d = FakeDaemon()
    act = VoiceActions(d)
    assert (await act({"action": "pause"}, "pause"))["reply"] == "Nothing's playing."
    out = await act({"action": "play", "title": "Gran Turismo"}, "play gran turismo")
    assert d.played == ["5"] and out == {"reply": "Playing Gran Turismo (2023).", "go": None}
    await act({"action": "play", "title": "Severance"}, "play severance")  # Plex's On Deck
    await act({"action": "play", "title": "severance", "kind": "show", "season": 2, "episode": 4}, "")
    assert d.played[1:] == ["44", "45"]
    # not in the library: its page, Get It one press away (never added by voice)
    out = await act({"action": "get", "title": "Dune: Part Three"}, "get me dune part three")
    assert out["go"] == {"name": "title", "id": "movie:tmdb:1170608"} and "OK gets it" in out["reply"]
    out = await act({"action": "get", "title": "Dune", "year": 2021}, "get me dune")
    assert out["reply"].startswith("You already have Dune") and out["go"] == {"name": "title", "id": "2"}
    d.session = type("S", (), {"snapshot": lambda self: {}, "item": {}, "ended": False})()
    assert (await act({"action": "seek", "seconds": -4500}, ""))["reply"] == "Back 1 hour 15 minutes."
    assert (await act({"action": "seek", "to_seconds": 2700}, ""))["reply"] == "To 45:00."
    assert d.mpv.calls[-2:] == [("seek", -4500.0, "relative"), ("seek", 2700.0, "absolute")]
    d.session = None
    await act({"action": "volume", "steps": -3}, "turn it down")
    assert d.tv.keys == ["VolumeDown"] * 3
    out = await act({"action": "search", "query": "tom hanks"}, "")
    assert out["go"] == {"name": "search", "query": "tom hanks"}


class FakeSender:
    """Sender as the voice actions see it (the real one: test_drive.py)."""

    to = "Dad"
    drive = type("D", (), {"configured": True})()

    def __init__(self):
        self.items = {}

    @staticmethod
    def waiting(it):
        return it["state"] in ("waiting", "sending")

    async def send(self, rk):
        busy = any(self.waiting(i) for i in self.items.values())
        return self.items.setdefault(rk, {"id": rk, "title": f"movie {rk}", "size": 100, "sent": 0, "state": "waiting" if busy else "sending"})

    async def cancel(self, rk):
        return self.items.pop(rk, None) is not None

    def view(self):
        return {"items": [{**i, "progress": i["sent"] / i["size"], "left_s": 600 if i["state"] == "sending" else None, "error": None}
                          for i in self.items.values()]}


async def test_send_a_movie_by_voice():
    from mehd.drive import SendError
    from mehd.voice import agent

    d = FakeDaemon()
    act = VoiceActions(d)
    assert act.send_to is None and (await act({"action": "send"}, ""))["reply"] == "Sending movies isn't set up."
    assert "send" not in {t["name"] for t in agent.tools_for(None)}
    s = d.sender = FakeSender()
    assert act.send_to == "Dad"
    send = next(t for t in agent.tools_for("Dad") if t["name"] == "send")
    assert "Dad's Google Drive" in send["description"]
    say = lambda **i: act({"action": "send", **i}, "")  # noqa: E731
    assert (await say())["reply"] == "Send which movie?"

    async def metadata(rk):
        return {"title": "Hustle", "year": 2022, "type": "episode" if rk == "9" else "movie"}

    d.server.metadata = metadata
    d.session = type("S", (), {"item": {"source": "plex"}, "ended": False, "rating_key": "7"})()  # what's on
    assert (await say())["reply"] == "Sending Hustle (2022) to Dad."
    s.items["7"]["sent"] = 45
    assert (await say())["reply"] == "Hustle (2022) is already on its way to Dad: 45% sent."
    assert (await say(title="Gran Turismo"))["reply"] == "Sending Gran Turismo (2023) to Dad, after movie 7."
    assert (await say(title="Gran Turismo"))["reply"] == "Gran Turismo (2023) is already in line for Dad, after movie 7."
    assert await act.look("sending", {}) == [{"title": "movie 7", "state": "sending", "percent": 45, "minutes_left": 10},
                                             {"title": "movie 5", "state": "waiting"}]
    assert (await say(id="9"))["reply"] == "Only movies can be sent."
    assert "Couldn't find" in (await say(title="Zzyzx Road"))["reply"]
    s.items["8"] = {"id": "8", "title": "The Signal", "size": 100, "sent": 0, "state": "waiting"}
    s.items["9"] = {"id": "9", "title": "Spider-Man: Brand New Day", "size": 100, "sent": 0, "state": "waiting"}
    # the agent left the title out, but it was said: that one, never the one on its way
    assert (await act({"action": "send", "stop": True}, "stop sending the signal"))["reply"] == "Stopped sending The Signal."
    assert (await say(stop=True, title="Spider-Man"))["reply"] == "Stopped sending Spider-Man: Brand New Day."
    assert (await say(stop=True, title="Arrival"))["reply"] == "“Arrival” isn't being sent." and "7" in s.items
    assert (await act({"action": "send", "stop": True}, "cancel that upload"))["reply"] == "Stopped sending movie 7."
    s.items["5"]["state"] = "sent"
    assert (await say(title="Gran Turismo"))["reply"] == "Gran Turismo (2023) is already in Dad's folder."

    async def full(rk):
        raise SendError("Google Drive is full.")

    s.send = full
    assert (await say())["reply"] == "Google Drive is full."


async def test_the_agent_has_a_tool_to_turn_the_tv_off():
    """"All right, time to go to bed" got "I don't have a tool to turn off the TV" (2026-12-20)."""
    from mehd.voice import agent

    d = FakeDaemon()
    handler, _ = llm_turns([("turn_off_tv", {})])
    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as http:
        out = await agent.run(http, "http://llm/v1", "default", "I'm beat, kill the TV", VoiceActions(d), "")
    assert out["reply"] == "Good night." and d.tv.keys == ["PowerOff"]
    handler, _ = llm_turns([("turn_on_tv", {})])  # "turn the tv on." got "I can't turn the TV on"
    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as http:
        out = await agent.run(http, "http://llm/v1", "default", "get the TV going again", VoiceActions(d), "")
    assert out["reply"] == "The TV's on." and d.tv.keys == ["PowerOff", "woke"]


def llm_turns(*turns):
    """A fake LLM: each turn a list of (tool, args) calls, or a string for its last word."""
    seen: list[list[dict]] = []

    def handler(req: httpx.Request) -> httpx.Response:
        if req.url.path.endswith("/audio/transcriptions"):
            return httpx.Response(200, json={"text": handler.heard})
        body = json.loads(req.content)
        seen.append(body["messages"])
        t = turns[len(seen) - 1]
        if isinstance(t, str):
            return httpx.Response(200, json={"choices": [{"message": {"role": "assistant", "content": t}}]})
        calls = [{"id": f"c{n}", "type": "function", "function": {"name": name, "arguments": json.dumps(args)}}
                 for n, (name, args) in enumerate(t)]
        return httpx.Response(200, json={"choices": [{"message": {"role": "assistant", "content": "", "tool_calls": calls}}]})

    handler.heard = ""
    return handler, seen


async def test_voice_end_to_end_with_speech_to_text_and_the_agent():
    handler, seen = llm_turns([("get", {"title": "Dune: Part Three", "kind": "movie"})])
    handler.heard = "get me doon part 3"
    events, acted = [], []

    async def emit(e):
        events.append(e)

    async def act(i, heard):
        acted.append(i)
        return {"reply": "OK gets it.", "go": {"name": "title", "id": "movie:tmdb:1"}}

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as http:
        v = Voice(http, "http://stt/v1", act, emit, llm_url="http://llm/v1", household="Sam and Alex",
                  chunks=lambda: chunks_of(pcm(("quiet", 0.3), ("talk", 1.0), ("quiet", 2.0))))
        await v.press()  # a tap: listens until the speaking stops
        await v.release()
        await asyncio.wait_for(v._task, 5)
        assert "get me doon part 3" in seen[0][-1]["content"] and "Sam and Alex" in seen[0][0]["content"]
        assert acted == [{"action": "get", "title": "Dune: Part Three", "kind": "movie"}]
        assert len(seen) == 1  # it only did things: no second round trip to say so
        states = [e["state"] for e in events]
        assert states[0] == "listening" and states[-1] == "done" and "thinking" in states
        assert events[-1]["go"] == {"name": "title", "id": "movie:tmdb:1"} and events[-1]["reply"] == "OK gets it."

        # pause never waits on the LLM
        seen.clear()
        out = await v.say("Pause.")
        assert out["intent"] == {"action": "pause"} and not seen

        # nobody spoke
        v.chunks = lambda: chunks_of(pcm(("quiet", 8.0)))
        await v.press(hands_free=True)
        await asyncio.wait_for(v._task, 8)
        assert events[-1] == {"type": "voice", "state": "error", "reply": "Didn't hear anything."}


async def test_the_agent_does_a_whole_sentence():
    """"search for National Lampoon's Christmas Vacation and play it from the 15-minute mark":
    it looks, chooses, and plays from there, all in one go."""
    d = FakeDaemon()
    act = VoiceActions(d)
    looked = []

    async def look(name, args):
        looked.append((name, args))
        return [{"id": "77", "title": "National Lampoon's Christmas Vacation", "year": 1989, "kind": "movie"}]

    act.look = look

    async def metadata(rk):
        return {"title": "National Lampoon's Christmas Vacation", "year": 1989, "type": "movie"}

    d.server.metadata = metadata
    handler, seen = llm_turns([("find_titles", {"query": "christmas vacation"})],
                              [("play", {"id": "77", "start_at_seconds": 900}), ("volume", {"steps": 2})],
                              "Playing it from 15 minutes.")
    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as http:
        out = await agent.run(http, "http://llm/v1", "default", "search for national lampoon's christmas vacation "
                              "and play it from the 15 minute mark, and turn it up a bit", act, "Nothing is playing.")
    assert looked == [("find_titles", {"query": "christmas vacation"})]
    assert d.played == [("77", 900000)] and d.tv.keys == ["VolumeUp"] * 2
    assert out["reply"] == "Playing National Lampoon's Christmas Vacation (1989) from 15:00. Louder." and out["go"] is None
    assert [s["tool"] for s in out["intent"]["steps"]] == ["find_titles", "play", "volume"]
    # what it found went back to it, as the tool's answer
    assert seen[1][-1]["role"] == "tool" and "Christmas Vacation" in seen[1][-1]["content"]


async def test_the_agent_falls_back_when_the_llm_is_down():
    def handler(req):
        return httpx.Response(503)

    acted = []

    async def act(i, heard):
        acted.append(i)
        return {"reply": "Home.", "go": {"name": "home"}}

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as http:
        v = Voice(http, "http://stt/v1", act, lambda e: asyncio.sleep(0), llm_url="http://llm/v1")
        out = await v.say("go home")
        assert acted and acted[0]["action"] != "agent" and out["reply"] == "Home."
        out = await v.say("take me back to the home screen please")  # the simple rules can't place it
    assert len(acted) == 1 and out["reply"].startswith("The assistant isn't answering")


async def test_no_speech_to_text_server_says_so():
    events = []

    async def emit(e):
        events.append(e)

    async with httpx.AsyncClient() as http:
        v = Voice(http, None, None, emit)  # type: ignore[arg-type]
        await v.press()
        assert "MEH_STT_URL" in events[-1]["reply"] and v.utterance is None


def test_picture_phrases():
    assert intent.quick("Turn the backlight back up to 50.") == {"action": "picture", "setting": "backlight", "value": 50}
    assert intent.quick("set brightness to seventy five percent") == {"action": "picture", "setting": "brightness", "value": 75}
    assert intent.quick("turn the back light down by 20") == {"action": "picture", "setting": "backlight", "delta": -20}
    assert intent.quick("brightness up a bit") == {"action": "picture", "setting": "brightness", "delta": 10}
    assert intent.quick("it's too bright") == {"action": "picture", "preset": "night"}
    assert intent.quick("brighten the screen") == {"action": "picture", "preset": "day"}
    assert intent.quick("remember this as night") == {"action": "picture", "save_as": "night"}
    assert intent.quick("screen brightness to the lowest") == {"action": "picture", "screen": "darkest"}
    assert intent.quick("brightness to 150") is None  # not a picture command, and not a number it can set
    assert intent.quick("turn it up") == {"action": "volume", "steps": 4}  # still the sound


async def test_pick_an_ambience_video_by_mood(tmp_path):
    """James, 2026-12-19: "pick a random ambience video or pick a rainstorm ambience video"."""
    import json
    import random

    from mehd.youtube.lists import Lists
    from mehd.voice.intent import quick, rules

    def vid(i, title):
        return {"id": f"video{i:05d}x", "title": title, "channel": "c", "channel_id": "UCx", "duration": 3600}

    f = tmp_path / "lists.json"
    f.write_text(json.dumps({"lists": [
        {"id": "fire", "title": "Cozy fireplaces", "videos": [vid(1, "Snowy Cabin Fireplace"), vid(2, "Oceanfront Fireplace")]},
        {"id": "rain", "title": "Rain & thunderstorms", "videos": [vid(3, "Cabin in a storm"), vid(4, "Rain on the window")]},
        {"id": "jazz", "title": "Cozy jazz", "videos": [vid(5, "Rainy night coffee shop"), vid(6, "Winter jazz cabin")]},
        {"id": "xmas", "title": "Christmas fireplaces", "season": ["11-15", "01-06"], "videos": [vid(7, "Christmas Eve Fireplace")]},
    ]}))
    lists = Lists(f, stars=tmp_path / "stars.json")
    r = random.Random(1)
    # whole sentences go to the agent; without an LLM, the rules still know it
    assert quick("Pick a rainstorm ambience video.") is None
    assert rules("Pick a rainstorm ambience video.") == {"action": "ambience", "query": "pick a rainstorm ambience video"}
    assert rules("play a random ambiance video")["action"] == "ambience"
    assert {lists.pick("pick a rainstorm ambience video", r)["id"] for _ in range(30)} <= {"video00003x", "video00004x", "video00005x"}
    assert {lists.pick("rainy jazz", r)["id"] for _ in range(20)} == {"video00005x"}  # both asked: the one with both
    assert lists.pick("an ocean fireplace", r)["id"] == "video00002x"
    assert len({lists.pick("pick a random ambience video", r)["id"] for _ in range(60)}) >= 6  # any of them
    assert lists.pick("something with whales", r) is not None  # nothing matches: any

    d = FakeDaemon()
    d.yt_lists = lists
    started = []

    async def play_youtube(vid_id, video=None, at_ms=None):
        started.append((vid_id, video["title"]))

    d.play_youtube = play_youtube
    out = await VoiceActions(d)({"action": "ambience", "query": "snowy fireplace"}, "pick a snowy fireplace")
    assert started == [("video00001x", "Snowy Cabin Fireplace")] and out["reply"] == "Playing Snowy Cabin Fireplace."


def test_a_quiet_mic_is_made_louder_for_speech_to_text():
    from mehd.voice.audio import boost
    quiet = array.array("h", [0, 1000, -1500, 800]).tobytes()
    out = array.array("h", boost(quiet))
    assert max(abs(x) for x in out) == int(1500 * min(8.0, 0.7 * 32767 / 1500))  # 8x at most
    loud = array.array("h", [0, 30000, -20000]).tobytes()
    assert boost(loud) == loud and boost(b"") == b""


async def test_the_agents_own_notes_never_reach_the_screen():
    """It once answered "The user wants to rewind to the beginning of the battle scene in 300
    (2007)." and once just "scene", and those were shown as the reply: now it's asked again to act,
    and if it still only talks, they're told it didn't get that."""
    assert agent.spoken("The user wants to rewind to the beginning of the battle.") is None
    assert agent.spoken("scene") is None and agent.spoken("Could you clarify which scene?") is None
    assert agent.spoken("<think>they want rain</think>Playing rain.") == "Playing rain."
    d = FakeDaemon()
    act = VoiceActions(d)
    handler, seen = llm_turns("scene", [("volume", {"steps": 1})])
    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as http:
        out = await agent.run(http, "http://llm/v1", "default", "turn it up", act, "")
    assert seen[1][-1] == {"role": "user", "content": agent.NUDGE} and d.tv.keys == ["VolumeUp"]
    assert out["reply"] == "Louder."


async def test_saying_it_did_something_without_doing_it_gets_it_done():
    """"Skip the credits" once got "Done, skipping the credits." and no tool call: nothing skipped."""
    d = FakeDaemon()
    act = VoiceActions(d)
    handler, seen = llm_turns("Done, turning it up.", [("volume", {"steps": 1})])
    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as http:
        out = await agent.run(http, "http://llm/v1", "default", "turn it up", act, "")
    assert seen[1][-1] == {"role": "user", "content": agent.UNDONE} and d.tv.keys == ["VolumeUp"]
    assert out["reply"] == "Louder."

    # a plain answer that needs nothing done stands, after one more ask
    handler, seen = llm_turns("You're welcome.", "You're welcome.")
    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as http:
        out = await agent.run(http, "http://llm/v1", "default", "thanks", act, "")
    assert out["reply"] == "You're welcome." and len(seen) == 2

    handler, seen = llm_turns("The user wants something.", "I think they mean the battle.")
    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as http:
        out = await agent.run(http, "http://llm/v1", "default", "the battle bit", act, "")
    assert out["reply"] == agent.NOT_GOT and len(seen) == 2


async def test_the_agent_remembers_the_conversation():
    """"no, I said the dude that makes the sun": the agent sees the turns before (what they said,
    what it called and what came of it), so it redoes the scene instead of searching for "Sun".
    Quick commands ("pause") are part of the conversation too."""
    handler, seen = llm_turns([("scene", {"title": "Superman", "scene": "in prison with the dude that makes the sign"})],
                              [("scene", {"title": "Superman", "scene": "in prison with the guy who makes the sun", "wrong": True})])
    acted = []

    async def act(i, heard):
        acted.append(i)
        return {"reply": "Superman (2025) from 1:53:53.", "go": None}

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as http:
        v = Voice(http, "http://stt/v1", act, lambda e: asyncio.sleep(0), llm_url="http://llm/v1")
        await v.say("play superman from the scene where he's in prison with the dude that makes the sign")
        assert len(seen[0]) == 2  # system, what they said
        await v.say("pause")
        await v.say("no, I said the dude that makes the sun")
        sent = seen[1]
        assert [m["role"] for m in sent] == ["system", "user", "assistant", "tool", "assistant", "user", "assistant", "user"]
        assert "makes the sign" in sent[1]["content"] and sent[2]["tool_calls"][0]["function"]["name"] == "scene"
        assert "1:53:53" in sent[3]["content"] and sent[4]["content"] == "Superman (2025) from 1:53:53."
        assert "pause" in sent[5]["content"] and sent[7]["content"].endswith("They said: “no, I said the dude that makes the sun”")
        assert "This is a conversation" in sent[0]["content"]


async def test_a_long_conversation_is_folded_into_a_summary():
    handler, seen = llm_turns("Earlier they watched 300 and paused it.", [("control", {"command": "pause"})])
    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as http:
        c = agent.Conversation(compact_at=2000, keep_turns=2)
        for n in range(6):
            c.add([{"role": "user", "content": f"They said: “turn {n}” " + "x" * 400}, {"role": "assistant", "content": f"did {n}"}])
        c.fold_later(http, "http://llm/v1", "default")
        await c.settle()
        assert c.summary == "Earlier they watched 300 and paused it." and len(c.turns) == 2
        assert "turn 0" in seen[0][1]["content"] and "turn 4" not in seen[0][1]["content"]
        msgs = c.messages("SYSTEM")
        assert msgs[0]["content"] == "SYSTEM\n\nEarlier in this conversation: Earlier they watched 300 and paused it."
        assert "turn 4" in msgs[1]["content"]
        c.fold_later(http, "http://llm/v1", "default")  # under the mark now: nothing to do
        assert c._folding.done() and len(seen) == 1

    def down(req):
        return httpx.Response(503)
    async with httpx.AsyncClient(transport=httpx.MockTransport(down)) as http:
        c = agent.Conversation(compact_at=1000, keep_turns=1)
        for n in range(4):
            c.add([{"role": "user", "content": f"It's 7 PM.\nThey said: “turn {n}” " + "y" * 400}, {"role": "assistant", "content": f"did {n}"}])
        await c.fold(http, "http://llm/v1", "default")  # the LLM's down: one line a turn
        assert "They said: “turn 0” " in c.summary and "→ did 2" in c.summary and len(c.turns) == 1


def test_a_conversation_starts_over_after_a_quiet_while():
    c = agent.Conversation(idle_s=60)
    c.note("They said: “pause”", "Paused.")
    assert len(c.messages("S")) == 3
    c.last_at -= 61
    assert c.messages("S") == [{"role": "system", "content": "S"}]


async def test_a_step_that_failed_gets_another_go():
    handler, seen = llm_turns([("play", {"title": "Superman Returns"})],
                              [("find_titles", {"query": "superman"})],
                              [("play", {"id": "33385"})])
    played = []

    async def act(i, heard):
        played.append(i)
        if i.get("title"):
            return {"reply": "Couldn't find “Superman Returns”.", "go": {"name": "search"}}
        return {"reply": "Playing Superman (2025).", "go": None}

    async def look(name, args):
        return [{"id": "33385", "title": "Superman", "year": 2025}]
    act.look = look
    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as http:
        out = await agent.run(http, "http://llm/v1", "default", "play the new superman", act)
    assert len(seen) == 3 and out["reply"] == "Playing Superman (2025)." and out["go"] is None
    assert "Couldn't find" in seen[1][-1]["content"]


async def test_when_the_llm_is_down_a_sentence_it_cant_place_says_so():
    def handler(req):
        return httpx.Response(429)

    async def act(i, heard):
        return {"reply": f"Couldn't find “{i.get('title')}”.", "go": {"name": "search", "query": i.get("title")}}

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as http:
        v = Voice(http, "http://stt/v1", act, lambda e: asyncio.sleep(0), llm_url="http://llm/v1")
        out = await v.say("go to the part where ephialtes betrays the spartans")
        assert out["reply"].startswith("The assistant isn't answering") and out["go"] is None
        out = await v.say("fast forward to when the hunchback betrays leonidas")
        assert out["reply"].startswith("The assistant isn't answering")


async def test_a_misheard_evening_doesnt_teach_the_agent_to_talk_instead_of_doing():
    """2026-12-21: two misheard turns ("I'm not sure I caught that.", each after a nudge) stayed in
    its memory, and then "play idiocracy" got "Playing Idiocracy." with nothing played. Turns that
    did nothing and only said so aren't remembered, nudges never are, and when the agent does
    nothing the simple rules still play what was named."""
    handler, seen = llm_turns("I'm not sure I caught that.", "I'm not sure I caught that.",
                              "Hmm.", [("play", {"title": "Superman", "kind": "movie"})],
                              "Playing Idiocracy.", "Playing Idiocracy.")
    acted = []

    async def act(i, heard):
        acted.append(i)
        return {"reply": f"Playing {i.get('title')}.", "go": None}

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as http:
        v = Voice(http, "http://stt/v1", act, lambda e: asyncio.sleep(0), llm_url="http://llm/v1")
        await v.say("how they're doing this program the travel lab requisition")
        assert v.convo.turns == [] and acted == []  # nothing done, nothing understood: not kept
        await v.say("play superman")  # nudged once, then did it
        assert [m["role"] for m in v.convo.turns[0]] == ["user", "assistant", "tool", "assistant"]
        assert agent.NUDGE not in json.dumps(v.convo.turns) and "Hmm." not in json.dumps(v.convo.turns)
        out = await v.say("play idiocracy")
    assert acted[-1]["action"] == "play" and acted[-1]["title"] == "idiocracy"
    assert out["reply"] == "Playing idiocracy."
    said = [m["content"] for t in v.convo.turns for m in t if m["role"] == "user"]
    assert len(said) == 2 and said[-1].endswith("“play idiocracy”")  # noted once, as what was done


def test_a_quick_command_after_a_quiet_while_starts_the_conversation_over():
    """Last night's turns were still there the next evening: "tv on." (a quick command, noted)
    kept the old conversation alive instead of starting a new one."""
    c = agent.Conversation(idle_s=60)
    c.note("They said: “goodnight”", "Good night.")
    c.last_at -= 61
    c.note("They said: “tv on”", "The TV's on.")
    assert len(c.turns) == 1 and "tv on" in c.turns[0][0]["content"]
    c.note("They said: “blah”", "I'm not sure I caught that.")
    assert len(c.turns) == 1
