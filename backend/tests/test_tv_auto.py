import datetime as dt
from types import SimpleNamespace

from mehd.state import StateStore
from mehd.tv import TvAuto, TvPicture
from mehd.tv.auto import in_dim_window, night_of

from .test_picture import FakeTV


class TV(FakeTV):
    def __init__(self):
        super().__init__()
        self.power = "PowerOn"

    async def power_mode(self):
        return self.power

    async def keypress(self, k):
        await super().keypress(k)
        if k == "PowerOff":
            self.power = "Ready"


class Hub:
    def __init__(self):
        self.sent = []

    async def broadcast(self, e):
        self.sent.append(e)


class Clock:
    def __init__(self):
        self.t = 1000.0
        self.now = dt.datetime(2026, 12, 16, 20, 0)

    def mono(self):
        return self.t

    def wall(self):
        return self.now

    def wait(self, minutes):
        self.t += minutes * 60
        self.now += dt.timedelta(minutes=minutes)


def daemon(tmp_path, clock, sleep=60, dim="00:00", values=None):
    tv = TV()
    state = StateStore(tmp_path)
    if values:
        state.update(tv_picture=values)
    prefs = {"tv_sleep_minutes": sleep, "night_dim": dim}
    picture = TvPicture(tv, load=lambda: state.get("tv_picture"), save=lambda v: state.update(tv_picture=v),
                        menu_gap=0, step_gap=0)
    d = SimpleNamespace(tv=tv, picture=picture, state=state, prefs=SimpleNamespace(get=prefs.get),
                        session=None, steam=SimpleNamespace(active=False), events=Hub(),
                        input_at=clock.t, last_played=0.0)
    return d, TvAuto(d, clock=clock.wall, mono=clock.mono)


def test_the_night_runs_from_its_time_until_six():
    at = lambda h, m=0: dt.datetime(2026, 12, 17, h, m)  # noqa: E731
    assert night_of(at(1)) == "2026-12-16" and night_of(at(6)) == "2026-12-17"
    assert in_dim_window(at(0), "00:00") and in_dim_window(at(5, 59), "00:00")
    assert not in_dim_window(at(23, 59), "00:00") and not in_dim_window(at(6), "00:00")
    assert in_dim_window(at(22, 30), "22:00") and in_dim_window(at(2), "22:00") and not in_dim_window(at(21), "22:00")


async def test_the_tv_sleeps_after_an_hour_of_nothing_with_a_warning_first(tmp_path):
    c = Clock()
    d, a = daemon(tmp_path, c)
    c.wait(58)
    assert await a.tick() is None
    c.wait(1.5)
    assert await a.tick() == "warned" and d.events.sent[-1]["type"] == "tv-sleep"
    assert await a.tick() is None  # one warning a stretch
    c.wait(1)
    assert await a.tick() == "slept" and d.tv.keys[-1] == "PowerOff"
    assert await a.tick() is None  # off stays off
    # turned back on with the TV's remote, no press in MEH.: a fresh hour, not straight off again
    d.tv.power = "PowerOn"
    assert await a.tick() is None
    c.wait(30)
    assert await a.tick() is None


async def test_no_sleep_while_playing_in_a_game_or_on_another_input(tmp_path):
    c = Clock()
    d, a = daemon(tmp_path, c)
    c.wait(61)
    d.session = SimpleNamespace(ended=False, paused=False)
    assert await a.tick() is None
    d.session = None
    d.steam.active = True
    assert await a.tick() is None
    d.steam.active = False
    d.tv.app = "12"  # one of the TV's own apps
    assert await a.tick() is None
    d.tv.app = "tvinput.hdmi2"
    d.input_at = c.t  # a press
    assert await a.tick() is None
    c.wait(61)
    d.session = SimpleNamespace(ended=False, paused=True)  # paused counts as nothing playing
    assert await a.tick() == "slept"


async def test_off_means_never(tmp_path):
    c = Clock()
    d, a = daemon(tmp_path, c, sleep=0, dim="off")
    c.wait(500)
    d.session = SimpleNamespace(ended=False, paused=False)
    assert await a.tick() is None and d.tv.keys == []


async def test_a_movie_still_on_at_midnight_dims_once_and_morning_puts_it_back(tmp_path):
    c = Clock()
    d, a = daemon(tmp_path, c, values={"backlight": 50, "brightness": 50})
    d.session = SimpleNamespace(ended=False, paused=False)
    c.now = dt.datetime(2026, 12, 16, 23, 59)
    assert await a.tick() is None
    c.now = dt.datetime(2026, 12, 17, 0, 1)
    assert await a.tick() == "dimmed" and d.picture.values["backlight"] == 0
    assert await a.tick() is None  # once a night
    d.session = None
    c.now = dt.datetime(2026, 12, 17, 19, 0)
    d.tv.power = "Ready"
    d.tv.app = None  # off: waits until the TV is on MEH.
    assert await a.tick() is None and d.picture.values["backlight"] == 0
    d.tv.power, d.tv.app = "PowerOn", "tvinput.hdmi2"
    assert await a.tick() == "restored" and d.picture.values == {"backlight": 50, "brightness": 50}
    assert await a.tick() is None


async def test_his_own_change_after_dimming_is_left_alone(tmp_path):
    c = Clock()
    d, a = daemon(tmp_path, c, values={"backlight": 50, "brightness": 50})
    d.session = SimpleNamespace(ended=False, paused=True)
    c.now = dt.datetime(2026, 12, 17, 1, 0)
    assert await a.tick() == "dimmed"
    await d.picture.set(backlight=20)  # "backlight to 20"
    c.now = dt.datetime(2026, 12, 17, 8, 0)
    assert await a.tick() is None and d.picture.values["backlight"] == 20


def test_settings_take_the_choices(tmp_path, plex_transport):
    from .test_app import linked_client
    with linked_client(tmp_path, plex_transport[0]) as c:
        s = c.get("/api/settings").json()
        assert s["tv_sleep_minutes"] == 60 and s["night_dim"] == "00:00"
        s = c.patch("/api/settings", json={"tv_sleep_minutes": 120, "night_dim": "off"}).json()
        assert s["tv_sleep_minutes"] == 120 and s["night_dim"] == "off"
        assert c.patch("/api/settings", json={"tv_sleep_minutes": 45}).status_code == 422
