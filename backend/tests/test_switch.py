import asyncio
import os
import time

from fastapi.testclient import TestClient

from mehd.app import create_app
from mehd.config import Settings
from mehd.remote import EVENT, KeyListener, SwitchButton, key_devices, key_label
from mehd.windows import Switcher, Window, classify

PLEX = Window(0x80000C, ("plex-bin", "Plex HTPC"), "Plex HTPC")
MEH = Window(0x600001, ("chromium", "meh-ui"), "MEH.")
MPV = Window(0x700001, ("mpv", "mpv"), "Gran Turismo")


class FakeWindows:
    def __init__(self, *wins: Window):
        self.wins = list(wins)
        self.active_id = wins[0].id if wins else None
        self.activated: list[int] = []

    def windows(self):
        return self.wins

    def active(self):
        return self.active_id

    def activate(self, wid):
        self.activated.append(wid)
        self.active_id = wid


def test_classify():
    assert [classify(w) for w in (PLEX, MEH, MPV)] == ["plex", "meh", "mpv"]
    assert classify(Window(1, ("firefox", "firefox"), "MEH. - Mozilla Firefox")) == "meh"
    assert classify(Window(2, ("xterm", "XTerm"), "bash")) is None


def test_switcher_without_x():
    sw = Switcher(None)
    assert sw.status()["available"] is False and sw.front() is None


class NoListener:
    def __init__(self, on_key, name_prefix=None):
        self.on_key = on_key
        self.running = False

    def start(self):
        self.running = True

    async def stop(self):
        self.running = False


def make(tmp_path, ws):
    settings = Settings(state_dir=tmp_path / "state", ui_dir=None, mpv_socket=tmp_path / "mpv.sock",
                        mpv_bin=str(tmp_path / "no-such-mpv"))
    return TestClient(create_app(settings, switcher=Switcher(ws), listener_factory=NoListener))


def test_flip_between_plex_and_meh(tmp_path):
    ws = FakeWindows(PLEX, MEH)
    with make(tmp_path, ws) as c:
        st = c.get("/api/switch").json()
        assert st["available"] and st["front"] == "plex" and st["running"] == ["meh", "plex"]
        assert st["key"] is None and st["label"] is None  # unbound until James picks a button
        assert c.post("/api/switch").json() == {"front": "meh"}
        assert c.post("/api/switch").json() == {"front": "plex"}
        assert ws.activated == [MEH.id, PLEX.id]
        ws.wins = [MEH]  # Plex HTPC gone from under the screen: MEH. takes it
        assert c.post("/api/switch").json() == {"front": "meh"}
        assert c.post("/api/switch").json() == {"front": None}  # and with nothing to flip to, stays


class StubSession:
    ended = False

    async def end(self, **_):
        self.ended = True


def test_back_in_mpv_stops_and_menu_shows_the_player_screen(tmp_path):
    ws = FakeWindows(MEH)
    with make(tmp_path, ws) as c:
        d = c.app.state.d
        d.session = s = StubSession()
        c.portal.call(d.on_player_message, ["controls"])  # Menu: the player screen, video keeps going
        assert not s.ended and ws.activated == [MEH.id]
        c.portal.call(d.on_player_message, ["back"])  # Back: stop now
        assert s.ended and d.session is None
        ws.wins = []  # Menu with no MEH. window to show: stop rather than strand the remote
        d.session = s = StubSession()
        c.portal.call(d.on_player_message, ["controls"])
        assert s.ended and d.session is None


def test_settings_taglines_and_switch_key(tmp_path):
    with make(tmp_path, FakeWindows(PLEX)) as c:
        s = c.get("/api/settings").json()
        assert s["taglines"] is True and s["switch"] == {"key": None, "label": None, "learning": False}
        assert c.patch("/api/settings", json={"taglines": False}).json()["taglines"] is False
        assert s["menu"] == "top"  # the bar of tabs unless James picks Plex's left-hand menu
        assert c.patch("/api/settings", json={"menu": "side"}).json()["menu"] == "side"
        assert c.patch("/api/settings", json={"menu": "sideways"}).status_code == 422
        assert s["animations"] is True  # focus moves slide unless turned off
        off = c.patch("/api/settings", json={"animations": False}).json()
        assert off["animations"] is False and off["menu"] == "side"  # nothing else changed
        assert c.get("/api/settings").json()["animations"] is False
        assert s["held_pace"] == "steady"  # a held arrow keeps one pace unless asked to speed up
        assert c.patch("/api/settings", json={"held_pace": "speedup"}).json()["held_pace"] == "speedup"
        assert c.patch("/api/settings", json={"held_pace": "warp"}).status_code == 422
        assert c.patch("/api/settings", json={"switch_key": 103}).status_code == 400  # Up arrow is taken
        s = c.patch("/api/settings", json={"switch_key": 172}).json()
        assert s["switch"]["label"] == "Home page"
        assert c.app.state.d.switch_button.listener.running
        assert c.patch("/api/settings", json={"switch_key": None}).json()["switch"]["key"] is None
        assert c.post("/api/switch/learn").json()["switch"]["learning"] is True
        assert c.delete("/api/switch/learn").json()["switch"]["learning"] is False
    with make(tmp_path, FakeWindows(PLEX)) as c:  # settings survive a restart
        assert c.get("/api/settings").json()["taglines"] is False
        assert c.get("/api/settings").json()["menu"] == "side"
    assert oct((tmp_path / "state" / "settings.json").stat().st_mode & 0o777) == "0o600"


async def test_switch_button_learns_rejects_taken_keys_and_debounces():
    flips, learned = [], []

    async def on_switch():
        flips.append(1)

    async def on_learned(code, err):
        learned.append((code, err))

    b = SwitchButton(on_switch, on_learned, listener_factory=NoListener)
    await b._on_key(172)
    assert flips == [] and learned == []  # unbound: nothing happens
    b.learn(timeout_s=5)
    assert b.listener.running
    await b._on_key(115)  # Volume up belongs to tvkeys
    assert learned[-1][0] is None and "already taken" in learned[-1][1] and b.learning
    await b._on_key(172)
    assert learned[-1] == (172, None) and b.code == 172 and not b.learning
    await b._on_key(172)  # right after learning: debounced
    assert flips == []
    b._last = time.monotonic() - 1
    await b._on_key(172)
    await b._on_key(172)
    assert flips == [1]
    await b.close()
    assert key_label(172) == "Home page" and key_label(999) == "Button 999" and key_label(150) == "Browser"


async def test_key_listener_reads_evdev_events(tmp_path):
    fifo = tmp_path / "event9"
    os.mkfifo(fifo)
    got = []

    async def on_key(code):
        got.append(code)

    fd = os.open(fifo, os.O_RDWR | os.O_NONBLOCK)  # stands in for the remote; RDWR never blocks on a FIFO
    lst = KeyListener(on_key, devices=lambda: [str(fifo)], rescan_s=0.05)
    lst.start()
    os.write(fd, EVENT.pack(0, 0, 1, 172, 1) + EVENT.pack(0, 0, 1, 172, 0) + EVENT.pack(0, 0, 0, 0, 0)
             + EVENT.pack(0, 0, 1, 139, 2) + EVENT.pack(0, 0, 1, 139, 1))
    for _ in range(100):
        if len(got) == 2:
            break
        await asyncio.sleep(0.01)
    os.close(fd)
    await lst.stop()
    assert got == [172, 139]  # presses only: no releases, no autorepeat, no sync events


def test_key_devices_filters_by_name_and_keys(tmp_path):
    proc = tmp_path / "devices"
    proc.write_text(
        'I: Bus=0003\nN: Name="2.4G Composite Devic"\nH: Handlers=sysrq kbd event3 leds\nB: EV=120013\n\n'
        'I: Bus=0003\nN: Name="2.4G Composite Devic Mouse"\nH: Handlers=mouse0 event4\nB: EV=17\n\n'
        'I: Bus=0019\nN: Name="Video Bus"\nH: Handlers=kbd event2\nB: EV=3\n\n'
        'I: Bus=0003\nN: Name="Accelerometer"\nH: Handlers=event7\nB: EV=9\n'
    )
    assert key_devices(None, proc) == ["/dev/input/event3", "/dev/input/event4", "/dev/input/event2"]
    assert key_devices("2.4G Composite", proc) == ["/dev/input/event3", "/dev/input/event4"]


def test_in_the_shell_the_video_is_meh_with_the_controls_put_away(tmp_path):
    ws = FakeWindows(MEH)
    with make(tmp_path, ws) as c:
        d = c.app.state.d
        d.mpv.embedded = True
        d.session = StubSession()
        got = []
        d.events.broadcast = lambda e: got.append(e) or asyncio.sleep(0)
        assert c.post("/api/player/front").json() == {"ok": True}
        assert got == [{"type": "ui", "show": "video"}] and ws.activated == [MEH.id]


BIG_PICTURE = Window(0x900001, ("steamwebhelper", "steam"), "Steam Big Picture Mode")
STEAM_DESKTOP = Window(0x900002, ("steamwebhelper", "steam"), "Steam")
GAME = Window(0xA00001, ("steam_app_1145360", "steam_app_1145360"), "Hades")


def test_classify_steam():
    assert [classify(w) for w in (BIG_PICTURE, STEAM_DESKTOP, GAME)] == ["steam", "steam-desktop", "game"]


def test_games_opens_big_picture_and_exit_to_desktop_brings_meh_back(tmp_path, monkeypatch):
    """James: "In steam BP exit to desktop to switch back to MEH." """
    import mehd.steam as steam_mod

    launched: list[tuple[str, ...]] = []

    async def fake_launch(self, *args):
        launched.append(args)
        ws.wins = [MEH, BIG_PICTURE]
        ws.active_id = BIG_PICTURE.id

    async def not_running(self):
        return False

    monkeypatch.setattr(steam_mod.Steam, "_launch", fake_launch)
    monkeypatch.setattr(steam_mod.Steam, "running", not_running)
    monkeypatch.setattr(steam_mod.Steam, "POLL_S", 0.02)
    ws = FakeWindows(MEH)
    settings = Settings(state_dir=tmp_path / "state", ui_dir=None, mpv_socket=tmp_path / "mpv.sock",
                        mpv_bin=str(tmp_path / "no-such-mpv"), steam_cmd=("steam",))
    with TestClient(create_app(settings, switcher=Switcher(ws), listener_factory=NoListener)) as c:
        assert c.get("/api/settings").json()["games"] == {"enabled": False, "installed": True, "installing": None}
        assert c.patch("/api/settings", json={"games": True}).json()["games"]["enabled"] is True
        assert c.post("/api/steam").json() == {"opened": "starting"} and launched == [("-gamepadui",)]
        assert c.get("/api/steam").json()["active"] is True
        idle = c.get("/api/idle").json()
        assert idle["idle"] is False and idle["why"] == "Steam has the screen"  # no deploy over a game
        time.sleep(0.1)
        ws.wins = [MEH, BIG_PICTURE, GAME]  # a game: still Steam's
        ws.active_id = GAME.id
        time.sleep(0.1)
        assert c.get("/api/steam").json()["active"] is True
        ws.wins = [MEH, STEAM_DESKTOP]  # Exit to desktop: Big Picture gone
        ws.active_id = STEAM_DESKTOP.id
        for _ in range(100):
            if not c.get("/api/steam").json()["active"]:
                break
            time.sleep(0.02)
        assert c.get("/api/steam").json()["active"] is False
        assert ws.active_id == MEH.id  # MEH. in front again, Steam's desktop window left behind it
        # Games again with Steam still up: Big Picture already there is just shown
        ws.wins = [MEH, STEAM_DESKTOP, BIG_PICTURE]
        assert c.post("/api/steam").json() == {"opened": "shown"} and ws.active_id == BIG_PICTURE.id
        # the switch button from Steam: MEH. back, Steam left running
        assert c.post("/api/switch").json() == {"front": "meh"} and ws.active_id == MEH.id
        assert c.get("/api/steam").json()["active"] is False



def test_a_game_from_meh_goes_straight_in_and_closing_it_brings_meh_back(tmp_path, monkeypatch):
    """James: "direct launching an installed game from MEH." Its close comes back to MEH., not Big Picture."""
    import mehd.steam as steam_mod

    launched: list[tuple[str, ...]] = []

    async def fake_launch(self, *args):
        launched.append(args)
        ws.wins = [MEH, BIG_PICTURE]
        ws.active_id = BIG_PICTURE.id

    async def running(self):
        return bool(launched)

    monkeypatch.setattr(steam_mod.Steam, "_launch", fake_launch)
    monkeypatch.setattr(steam_mod.Steam, "running", running)
    monkeypatch.setattr(steam_mod.Steam, "POLL_S", 0.02)
    monkeypatch.setattr(steam_mod.Steam, "GAME_GONE_S", 0.1)
    monkeypatch.setattr(steam_mod.Steam, "SETTLE_S", 0.05)
    ws = FakeWindows(MEH)
    settings = Settings(state_dir=tmp_path / "state", ui_dir=None, mpv_socket=tmp_path / "mpv.sock",
                        mpv_bin=str(tmp_path / "no-such-mpv"), steam_cmd=("steam",))
    with TestClient(create_app(settings, switcher=Switcher(ws), listener_factory=NoListener)) as c:
        assert c.post("/api/steam/games/1245620").json() == {"launched": "starting"}
        # Steam first; the game once Big Picture is up and settled (asked for mid-logon, it was lost)
        assert launched == [("-gamepadui",)]
        for _ in range(50):
            if len(launched) > 1:
                break
            time.sleep(0.02)
        assert launched == [("-gamepadui",), ("steam://rungameid/1245620",)]
        time.sleep(0.1)
        assert c.get("/api/steam").json()["active"] is True  # Big Picture first: still waiting on the game
        native = Window(0xA00001, ("eldenring.exe", "eldenring.exe"), "ELDEN RING")  # a class Steam didn't name
        ws.wins = [MEH, BIG_PICTURE, native]
        ws.active_id = native.id
        time.sleep(0.1)
        ws.wins = [MEH, BIG_PICTURE]  # a launcher handing over: a moment with no game
        ws.active_id = BIG_PICTURE.id
        time.sleep(0.04)
        ws.wins = [MEH, BIG_PICTURE, GAME]
        ws.active_id = GAME.id
        time.sleep(0.1)
        assert c.get("/api/steam").json()["active"] is True and ws.active_id == GAME.id
        ws.wins = [MEH, BIG_PICTURE]  # quit the game: Steam puts Big Picture up, MEH. takes the screen
        ws.active_id = BIG_PICTURE.id
        for _ in range(100):
            if not c.get("/api/steam").json()["active"]:
                break
            time.sleep(0.02)
        assert c.get("/api/steam").json()["active"] is False and ws.active_id == MEH.id
        # Steam already running: just the game
        assert c.post("/api/steam/games/413150").json() == {"launched": "launching"}
        assert launched[-1] == ("steam://rungameid/413150",)



def test_steam_gets_the_tv_at_its_own_rate(tmp_path, monkeypatch):
    """A film left the TV at 23.98 Hz and TEKKEN streamed at 24 fps: Steam gets 60 Hz."""
    import mehd.steam as steam_mod
    from .test_display import xrandr_at

    async def fake_launch(self, *args):
        ws.wins = [MEH, BIG_PICTURE]

    async def not_running(self):
        return False

    monkeypatch.setattr(steam_mod.Steam, "_launch", fake_launch)
    monkeypatch.setattr(steam_mod.Steam, "running", not_running)
    ws = FakeWindows(MEH)
    settings = Settings(state_dir=tmp_path / "state", ui_dir=None, mpv_socket=tmp_path / "mpv.sock",
                        mpv_bin=str(tmp_path / "no-such-mpv"), steam_cmd=("steam",))
    state = {"text": xrandr_at("23.98")}

    async def xrandr(args):
        if args[0] == "--output":
            state["text"] = xrandr_at(args[-1])
        return state["text"]

    with TestClient(create_app(settings, switcher=Switcher(ws), listener_factory=NoListener)) as c:
        c.app.state.d.display.run = xrandr
        assert c.post("/api/steam/games/1778820").json() == {"launched": "starting"}
        assert "60.00*+" in state["text"]


def test_no_steam_no_games(tmp_path):
    with make(tmp_path, FakeWindows(MEH)) as c:
        assert c.get("/api/settings").json()["games"] == {"enabled": False, "installed": False, "installing": None}
        assert c.post("/api/steam").status_code == 404
        assert c.patch("/api/settings", json={"games": True}).status_code == 409  # install first, with his yes


def test_turning_games_on_installs_steam_after_the_yes(tmp_path, monkeypatch):
    import mehd.steam as steam_mod

    ran: list[list[str]] = []

    async def fake_run_out(argv):
        ran.append(argv)
        return 0, ""

    monkeypatch.setattr(steam_mod, "_run_out", fake_run_out)
    monkeypatch.setattr(steam_mod.shutil, "which", lambda name: f"/usr/bin/{name}")
    monkeypatch.setattr(steam_mod, "find_command", lambda: ["flatpak", "run", steam_mod.FLATPAK_ID])
    with make(tmp_path, FakeWindows(MEH)) as c:
        assert c.post("/api/steam/install").json() == {"state": "installing"}
        for _ in range(100):
            g = c.get("/api/settings").json()["games"]
            if g["installed"] and not g["installing"]:
                break
            time.sleep(0.02)
        assert g == {"enabled": True, "installed": True, "installing": None}
        assert ["flatpak", "install", "--user", "-y", "--noninteractive", "flathub", steam_mod.FLATPAK_ID] in ran
        assert c.post("/api/steam/install").json() == {"state": "installed"}


def test_reboot_only_where_allowed(tmp_path, monkeypatch):
    import mehd.app as app_mod

    rebooted = []

    async def fake_reboot():
        rebooted.append(1)

    monkeypatch.setattr(app_mod, "reboot_box", fake_reboot)
    with make(tmp_path, FakeWindows(MEH)) as c:
        assert c.post("/api/system/reboot").status_code == 409  # a test's Settings never reboots
    settings = Settings(state_dir=tmp_path / "state2", ui_dir=None, mpv_socket=tmp_path / "mpv.sock",
                        mpv_bin=str(tmp_path / "no-such-mpv"), allow_reboot=True)
    with TestClient(create_app(settings, switcher=Switcher(FakeWindows(MEH)), listener_factory=NoListener)) as c:
        with c.websocket_connect("/api/events") as ws:
            assert c.post("/api/system/reboot").json() == {"ok": True}
            assert ws.receive_json() == {"type": "rebooting"}
        time.sleep(0.05)
    assert rebooted == [1]


def test_steam_gets_the_screen_mehd_is_on(monkeypatch):
    """The user manager has no DISPLAY on lilfucker: Steam started without one exited at once."""
    import mehd.steam as steam_mod

    seen = []

    async def fake_exec(*argv, **kw):
        seen.append(argv)

        class P:
            pass
        return P()

    monkeypatch.setenv("DISPLAY", ":0")
    monkeypatch.setenv("XAUTHORITY", "/home/x/.Xauthority")
    monkeypatch.setenv("XDG_RUNTIME_DIR", "/run/user/1000")
    monkeypatch.setattr(steam_mod.shutil, "which", lambda name: f"/usr/bin/{name}")
    monkeypatch.setattr(steam_mod.asyncio, "create_subprocess_exec", fake_exec)
    s = steam_mod.Steam(Switcher(None), lambda front: None, ["flatpak", "run", steam_mod.FLATPAK_ID])
    asyncio.run(s._launch("-gamepadui"))
    argv = seen[0]
    assert argv[:2] == ("systemd-run", "--user") and "--unit=meh-steam" in argv
    assert "--setenv=DISPLAY=:0" in argv and "--setenv=XAUTHORITY=/home/x/.Xauthority" in argv
    assert argv[-4:] == ("flatpak", "run", steam_mod.FLATPAK_ID, "-gamepadui")

