import asyncio

import pytest

from mehd.tv import NotOnInput, TvPicture
from mehd.voice.actions import VoiceActions

from .test_app import linked_client

TO_ADVANCED = ["Info", "Down", "Right", "Down", "Down", "Right"]


class FakeTV:
    hdmi_input = "InputHDMI2"

    def __init__(self, app="tvinput.hdmi2"):
        self.keys = []
        self.app = app

    async def keypress(self, k):
        self.keys.append(k)

    async def active_app(self):
        return self.app


def picture(tv=None, presets=None):
    store = {}
    p = TvPicture(tv or FakeTV(), load=lambda: store.get("v"), save=lambda v: store.update(v=v),
                  presets=lambda: presets, menu_gap=0, step_gap=0)
    return p


async def test_a_slider_is_set_exactly_from_wherever_it_was():
    p = picture()
    await p.set(backlight=30)
    # down to 0 for sure (extra presses do nothing there), then up to 30
    assert p.tv.keys == TO_ADVANCED + ["Left"] * 110 + ["Right"] * 30
    assert p.values == {"backlight": 30}
    p.tv.keys.clear()
    # both in one trip: backlight from where MEH. left it, brightness (unknown) from an end
    await p.set(backlight=70, brightness=80)
    assert p.tv.keys == TO_ADVANCED + ["Right"] * 40 + ["Down"] + ["Right"] * 110 + ["Left"] * 20
    assert p.values == {"backlight": 70, "brightness": 80}
    p.tv.keys.clear()
    await p.set(backlight=0)  # an end, from 70: the distance plus a few spare, not 110
    assert p.tv.keys == TO_ADVANCED + ["Left"] * 75


async def test_steps_presets_and_the_screen_list():
    p = picture(presets={"night": {"backlight": 5}})
    await p.set(brightness=50)
    p.tv.keys.clear()
    await p.step("brightness", -10)
    assert p.tv.keys == TO_ADVANCED + ["Down"] + ["Left"] * 10 and p.values["brightness"] == 40
    p.tv.keys.clear()
    await p.preset("night")  # James's own night beats the built-in one
    assert p.tv.keys == TO_ADVANCED + ["Left"] * 110 + ["Right"] * 5
    p.tv.keys.clear()
    await p.set(screen="darkest")
    assert p.tv.keys == ["Info", "Down", "Right", "Right"] + ["Down"] * 10 + ["Select"]
    assert p.presets()["day"] == {"backlight": 50, "brightness": 50}
    with pytest.raises(ValueError):
        await p.set(backlight=10, screen="darkest")  # one trip through the menu each


async def test_nothing_is_pressed_unless_the_tv_shows_meh():
    p = picture(FakeTV(app="12"))  # Netflix: its * menu is a different one
    with pytest.raises(NotOnInput):
        await p.set(backlight=50)
    assert p.tv.keys == []


async def test_voice_answers_at_once_and_changes_the_tv_after():
    class D:
        def __init__(self):
            self.picture = picture()
            self.prefs = Prefs()

    class Prefs:
        def __init__(self):
            self.v = {}

        def get(self, k):
            return self.v.get(k)

        def update(self, **kw):
            self.v.update(kw)

    d = D()
    act = VoiceActions(d)
    out = await act({"action": "picture", "setting": "backlight", "value": 50}, "backlight to 50")
    assert out == {"reply": "Backlight 50.", "go": None}
    for _ in range(50):
        if d.picture.values.get("backlight") == 50:
            break
        await asyncio.sleep(0.01)
    assert d.picture.values == {"backlight": 50}
    out = await act({"action": "picture", "save_as": "night"}, "remember this as night")
    assert out["reply"] == "Saved as night: backlight 50." and d.prefs.v["tv_picture_presets"] == {"night": {"backlight": 50}}
    assert (await act({"action": "picture", "preset": "night"}, "dim the tv"))["reply"] == "Dimming."
    d.picture.tv.app = "12"
    assert (await act({"action": "picture", "preset": "day"}, "brighten the tv"))["reply"] == "The TV isn't on MEH.'s input."


def test_picture_endpoints(tmp_path, plex_transport):
    transport, _ = plex_transport
    with linked_client(tmp_path, transport) as c:
        assert c.get("/api/tv/picture").json()["available"] is False  # no MEH_TV_HOST here
        assert c.post("/api/tv/picture", json={"backlight": 40}).status_code == 409
        d = c.app.state.d
        d.picture = TvPicture(FakeTV(), load=lambda: d.state.get("tv_picture"),
                              save=lambda v: d.state.update(tv_picture=v),
                              presets=lambda: d.prefs.get("tv_picture_presets"), menu_gap=0, step_gap=0)
        out = c.post("/api/tv/picture", json={"backlight": 40, "brightness": 45}).json()
        assert out["values"] == {"backlight": 40, "brightness": 45} and not out["busy"]
        out = c.post("/api/tv/picture", json={"save_as": "night"}).json()
        assert out["presets"]["night"] == {"backlight": 40, "brightness": 45}
        assert c.post("/api/tv/picture", json={"step": "backlight", "delta": -5}).json()["values"]["backlight"] == 35
        assert c.post("/api/tv/picture", json={"preset": "nope"}).status_code == 400
        assert c.post("/api/tv/picture", json={"backlight": 101}).status_code == 422
        d.picture.tv.app = "12"
        r = c.post("/api/tv/picture", json={"preset": "day"})
        assert r.status_code == 409 and "input" in r.json()["detail"]
