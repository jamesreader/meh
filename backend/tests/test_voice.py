import array
import asyncio
import json
import math

import httpx

from mehd.voice import intent
from mehd.voice.actions import VoiceActions
from mehd.voice.audio import CHUNK, RATE, Utterance, level, wav_bytes
from mehd.voice.resolve import best_title, up_next
from mehd.voice.service import Voice


def pcm(*parts: tuple[str, float]) -> bytes:
    """Silence and "speech" (a 300 Hz tone), e.g. pcm(("quiet", 0.5), ("talk", 1.0))."""
    out = array.array("h")
    for kind, secs in parts:
        for n in range(int(secs * RATE)):
            out.append(int(9000 * math.sin(2 * math.pi * 300 * n / RATE)) if kind == "talk" else (n % 7) - 3)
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
    assert u.heard_speech and 1.9 <= len(got) / (RATE * 2) <= 2.5  # 0.4 + 1.0 + ~0.9 of quiet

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
    assert wav_bytes(b"\0\0" * 10)[:4] == b"RIFF"


def test_quick_commands_need_no_llm():
    q = intent.quick
    assert q("Pause.") == {"action": "pause"} and q("play") == {"action": "resume"}
    assert q("Skip ahead five minutes.") == {"action": "seek", "seconds": 300}
    assert q("go back 30 seconds") == {"action": "seek", "seconds": -30}
    assert q("turn it up") == {"action": "volume", "steps": 4} and q("volume down 2") == {"action": "volume", "steps": -2}
    assert q("turn off the TV") == {"action": "tv_off"} and q("skip the intro") == {"action": "skip"}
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

    async def play(self, rk, resume=True):
        self.played.append(rk)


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
    await act({"action": "volume", "steps": -3}, "turn it down")
    assert d.tv.keys == ["VolumeDown"] * 3
    out = await act({"action": "search", "query": "tom hanks"}, "")
    assert out["go"] == {"name": "search", "query": "tom hanks"}


async def test_voice_end_to_end_with_speech_to_text_and_llm():
    seen = {}

    def handler(req: httpx.Request) -> httpx.Response:
        if req.url.path.endswith("/audio/transcriptions"):
            seen["stt"] = b"RIFF" in req.content and b"transcribe the speech to text." in req.content
            return httpx.Response(200, json={"text": "get me doon part 3"})
        if req.url.path.endswith("/chat/completions"):
            seen["llm"] = json.loads(req.content)["messages"][-1]["content"]
            reply = {"action": "get", "title": "Dune: Part Three", "year": None, "kind": "movie"}
            return httpx.Response(200, json={"choices": [{"message": {"content": "```json\n" + json.dumps(reply) + "\n```"}}]})
        return httpx.Response(404)

    events, acted = [], []

    async def emit(e):
        events.append(e)

    async def act(i, heard):
        acted.append(i)
        return {"reply": "OK gets it.", "go": {"name": "title", "id": "movie:tmdb:1"}}

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as http:
        v = Voice(http, "http://stt/v1", act, emit, llm_url="http://llm/v1",
                  chunks=lambda: chunks_of(pcm(("quiet", 0.3), ("talk", 1.0), ("quiet", 2.0))))
        await v.press()  # a tap: listens until the speaking stops
        await v.release()
        await asyncio.wait_for(v._task, 5)
        assert seen == {"stt": True, "llm": "get me doon part 3"}
        assert acted == [{"action": "get", "title": "Dune: Part Three", "year": None, "kind": "movie"}]
        states = [e["state"] for e in events]
        assert states[0] == "listening" and states[-1] == "done" and "thinking" in states
        assert events[-1]["go"] == {"name": "title", "id": "movie:tmdb:1"}

        # pause never waits on the LLM
        seen.clear()
        out = await v.say("Pause.")
        assert out["intent"] == {"action": "pause"} and "llm" not in seen

        # nobody spoke
        v.chunks = lambda: chunks_of(pcm(("quiet", 8.0)))
        await v.press(hands_free=True)
        await asyncio.wait_for(v._task, 8)
        assert events[-1] == {"type": "voice", "state": "error", "reply": "Didn't hear anything."}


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
    from mehd.voice.intent import quick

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
    assert quick("Pick a rainstorm ambience video.") == {"action": "ambience", "query": "pick a rainstorm ambience video"}
    assert quick("play a random ambiance video")["action"] == "ambience"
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
