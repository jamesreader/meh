import asyncio
import random

from mehd import screensaver
from mehd.voice import intent
from mehd.voice.actions import VoiceActions

from .test_app import linked_client


def item(i: int, art: bool = True) -> dict:
    return {"id": str(i), "title": f"T{i}", "year": 2000 + i, "type": "movie",
            "backdrop": f"/api/plex/image?path=/art/{i}" if art else None}


class FakeServer:
    def __init__(self):
        self.asked: list[tuple] = []

    async def sections(self):
        return [{"id": "1", "type": "movie"}, {"id": "2", "type": "show"}]

    async def section_items(self, sid, start, size, sort="titleSort", desc=False, unwatched=False):
        self.asked.append((sid, size, sort, desc, unwatched))
        base = int(sid) * 1000
        if sort == "addedAt":
            return {"items": [item(base + i) for i in range(3)] + [item(base + 99, art=False)]}
        if unwatched:
            return {"items": [item(base + i) for i in range(2, 6)]}  # 2 is also new: once only
        return {"items": [item(base + i) for i in range(4, 10)]}  # 4 and 5 are already in


def test_backdrops_lean_new_and_unwatched_with_some_of_anything():
    s = FakeServer()
    lean, rest = asyncio.run(screensaver.gather(s))
    assert sorted(x["id"] for x in lean) == sorted(str(b + i) for b in (1000, 2000) for i in range(6))
    assert sorted(x["id"] for x in rest) == sorted(str(b + i) for b in (1000, 2000) for i in range(6, 10))
    assert all(x["backdrop"] for x in lean + rest)  # no art, no slide
    assert ("1", screensaver.RECENT, "addedAt", True, False) in s.asked
    assert ("2", screensaver.UNWATCHED, "random", False, True) in s.asked

    order = screensaver.mix(lean, rest, random.Random(7))
    assert len(order) == len(lean) + len(rest) and len({x["id"] for x in order}) == len(order)
    picked_rest = [i for i, x in enumerate(order) if x in rest]
    assert picked_rest[:3] == [3, 7, 11]  # one in four from anywhere while the new ones last
    assert len(screensaver.mix(lean, rest, size=5)) == 5
    assert screensaver.mix([], []) == []


def test_screensaver_endpoint_and_settings(tmp_path, plex_transport):
    transport, calls = plex_transport
    with linked_client(tmp_path, transport) as c:
        assert c.get("/api/screensaver").json() == {"slides": []}  # the fake library has no art
        asked = [q.url.params for q in calls if q.url.path.endswith("/all")]
        assert any(p.get("sort") == "random" and p.get("unwatched") == "1" for p in asked)
        n = len(calls)
        c.get("/api/screensaver")
        assert len(calls) == n  # Plex is asked again only every half hour

        s = c.get("/api/settings").json()
        assert s["screensaver"] is True and s["screensaver_minutes"] == 5
        s = c.patch("/api/settings", json={"screensaver": False, "screensaver_minutes": 10}).json()
        assert s["screensaver"] is False and s["screensaver_minutes"] == 10
        assert c.patch("/api/settings", json={"screensaver_minutes": 0}).status_code == 422
        # OK only wakes it, unless they turn "OK opens" on (Kara didn't like being sent to a title page)
        assert s["screensaver_opens"] is False
        assert c.patch("/api/settings", json={"screensaver_opens": True}).json()["screensaver_opens"] is True


def test_start_the_screensaver_by_voice():
    for said in ("Start the screensaver.", "screen saver", "show the screensaver please", "turn on the screen saver"):
        assert intent.quick(said) == {"action": "screensaver"}, said
    assert intent.quick("screensaver of doom") is None
    r = asyncio.run(VoiceActions(None)({"action": "screensaver"}, "start the screensaver"))
    assert r == {"reply": "Screensaver.", "go": {"name": "screensaver"}}


def test_a_park_tile_with_no_trailer_picture_gets_a_library_backdrop(tmp_path, plex_transport, monkeypatch):
    transport, _ = plex_transport

    async def art(server):
        return [{"id": "1", "title": "Arrival", "backdrop": "/api/plex/art/1"}], []

    async def none(cid):
        return None

    monkeypatch.setattr(screensaver, "gather", art)
    with linked_client(tmp_path, transport) as c:
        c.app.state.d.park_thumbs.find = none  # YouTube found nothing
        r = c.get("/api/youtube/park/horror/thumb", follow_redirects=False)
        assert r.status_code == 302 and r.headers["location"] == "/api/plex/art/1"

