import asyncio
import os

from mehd import pad as padmod
from mehd.pad import (ABS_HAT0X, ABS_HAT0Y, ABS_X, ABS_Y, BTN_EAST, BTN_LEFT, BTN_MODE, BTN_RIGHT, BTN_SOUTH, BTN_START, BTN_TL, BTN_TR, BTN_WEST, EV_ABS, EV_KEY,
                      KEY_DOWN, KEY_ENTER, KEY_PAGEDOWN, KEY_PAGEUP, KEY_ESC, KEY_LEFT, KEY_PLAYPAUSE, KEY_RIGHT, KEY_SLASH, KEY_UP, Pad, PadRemote,
                      air_mice, pads)
from mehd.remote import EVENT

PROC = '''I: Bus=0005 Vendor=045e Product=0b13 Version=0523
N: Name="Xbox Wireless Controller"
S: Sysfs=/devices/virtual/misc/uhid/0005:045E:0B13.0003/input/input14
H: Handlers=kbd event13 js0
B: EV=20001b

I: Bus=0003 Vendor=28de Product=11ff Version=0001
N: Name="Microsoft X-Box 360 pad 0"
S: Sysfs=/devices/virtual/input/input30
H: Handlers=event20 js1
B: EV=20000b

I: Bus=0006 Vendor=4d45 Product=4844 Version=0001
N: Name="MEH. controller keys"
S: Sysfs=/devices/virtual/input/input31
H: Handlers=sysrq kbd event21
B: EV=3

I: Bus=0003 Vendor=1234 Product=0001 Version=0001
N: Name="Air mouse"
S: Sysfs=/devices/pci0000:00/usb1/input/input5
H: Handlers=sysrq kbd event5 mouse0
B: EV=120013

I: Bus=0003 Vendor=1915 Product=1025 Version=0110
N: Name="XING WEI 2.4G USB USB Composite Device Mouse"
S: Sysfs=/devices/pci0000:00/usb1/1-2/1-2:1.3/input/input25
H: Handlers=mouse1 event14
B: EV=17

I: Bus=0003 Vendor=1915 Product=1025 Version=0110
N: Name="XING WEI 2.4G USB USB Composite Device Consumer Control"
S: Sysfs=/devices/pci0000:00/usb1/1-2/1-2:1.3/input/input26
H: Handlers=kbd event15
B: EV=1f
'''


def test_finds_real_controllers_not_steams_virtual_pads_or_ours(tmp_path):
    proc = tmp_path / "devices"
    proc.write_text(PROC)
    assert pads(proc) == {"/dev/input/event13": "Xbox Wireless Controller"}
    assert air_mice(proc=proc) == {"/dev/input/event14": "XING WEI 2.4G USB USB Composite Device Mouse"}


class FakeKeyboard:
    def __init__(self):
        self.keys: list[tuple[int, bool]] = []

    def key(self, code, down):
        self.keys.append((code, down))

    def close(self):
        pass


async def test_presses_become_remote_keys_only_while_meh_has_the_screen(tmp_path, monkeypatch):
    monkeypatch.setattr(asyncio, "sleep", _fast_sleep)
    fifo = tmp_path / "event13"
    os.mkfifo(fifo)
    devices = {str(fifo): "Xbox Wireless Controller"}
    kb = FakeKeyboard()
    meh_front = {"v": True}
    switched, connected = [], []

    async def gate():
        return meh_front["v"]

    async def on_switch():
        switched.append(1)

    async def on_connect(name):
        connected.append(name)

    r = PadRemote(gate, on_switch, on_connect, rescan_s=0.05, devices=lambda: dict(devices), keyboard=lambda: kb)
    r.start()
    writer = os.open(fifo, os.O_RDWR | os.O_NONBLOCK)  # O_WRONLY would block the loop until the reader opens
    try:
        await _until(lambda: r.connected == ["Xbox Wireless Controller"])
        assert connected == []  # already on when mehd started: no TV wake

        def send(*events):
            os.write(writer, b"".join(EVENT.pack(0, 0, t, c, v) for t, c, v in events))

        send((EV_KEY, BTN_SOUTH, 1), (EV_KEY, BTN_SOUTH, 0))
        await _until(lambda: kb.keys == [(KEY_ENTER, True), (KEY_ENTER, False)])
        send((EV_ABS, ABS_HAT0Y, -1), (EV_ABS, ABS_HAT0Y, 0), (EV_ABS, ABS_HAT0X, 1), (EV_ABS, ABS_HAT0X, -1),
             (EV_ABS, ABS_HAT0X, 0))
        await _until(lambda: len(kb.keys) == 8)
        assert kb.keys[2:] == [(KEY_UP, True), (KEY_UP, False), (KEY_RIGHT, True), (KEY_RIGHT, False),
                               (KEY_LEFT, True), (KEY_LEFT, False)]
        send((EV_KEY, BTN_EAST, 1), (EV_KEY, BTN_EAST, 0), (EV_KEY, BTN_START, 1), (EV_KEY, BTN_START, 0))
        await _until(lambda: len(kb.keys) == 12)
        assert kb.keys[8:] == [(KEY_ESC, True), (KEY_ESC, False), (KEY_PLAYPAUSE, True), (KEY_PLAYPAUSE, False)]
        # the shoulder buttons: the menu's previous and next tab
        send((EV_KEY, BTN_TL, 1), (EV_KEY, BTN_TL, 0), (EV_KEY, BTN_TR, 1), (EV_KEY, BTN_TR, 0))
        await _until(lambda: len(kb.keys) == 16)
        assert kb.keys[12:] == [(KEY_PAGEUP, True), (KEY_PAGEUP, False), (KEY_PAGEDOWN, True), (KEY_PAGEDOWN, False)]
        # Y: the screen's own Search
        send((EV_KEY, BTN_WEST, 1), (EV_KEY, BTN_WEST, 0))
        await _until(lambda: len(kb.keys) == 18)
        assert kb.keys[16:] == [(KEY_SLASH, True), (KEY_SLASH, False)]
        send((EV_KEY, BTN_MODE, 1), (EV_KEY, BTN_MODE, 0))
        await _until(lambda: switched == [1])
        # Steam has the screen: the controller is Steam's alone
        meh_front["v"] = False
        send((EV_KEY, BTN_SOUTH, 1), (EV_KEY, BTN_SOUTH, 0), (EV_KEY, BTN_MODE, 1))
        await asyncio.sleep(0.2)
        assert len(kb.keys) == 18 and switched == [1]
        # a second controller turns on: the TV wakes
        fifo2 = tmp_path / "event14"
        os.mkfifo(fifo2)
        w2 = os.open(fifo2, os.O_RDWR | os.O_NONBLOCK)
        devices[str(fifo2)] = "Xbox Wireless Controller 2"
        await _until(lambda: connected == ["Xbox Wireless Controller 2"])
        os.close(w2)
    finally:
        os.close(writer)
        await r.stop()


def test_stick_points_with_hysteresis():
    p = Pad.__new__(Pad)
    p.axes = {ABS_X: (0, 65535), ABS_Y: (0, 65535)}
    p.raw = {ABS_X: 32767, ABS_Y: 32767}
    p.stick = None
    assert p.stick_arrow() is None
    p.raw[ABS_X] = 65535 * 0.9
    assert p.stick_arrow() == KEY_RIGHT
    p.stick = KEY_RIGHT
    p.raw[ABS_X] = 65535 * 0.7  # eased off, still past "let go"
    assert p.stick_arrow() == KEY_RIGHT
    p.raw[ABS_X] = 32767
    p.raw[ABS_Y] = 65535 * 0.95
    assert p.stick_arrow() == KEY_DOWN
    p.stick = None
    p.raw[ABS_Y] = 32767 + 65535 * 0.25  # a nudge: nothing
    assert p.stick_arrow() is None


_real_sleep = asyncio.sleep


async def _fast_sleep(s, *a, **k):
    await _real_sleep(min(s, 0.01), *a, **k)


async def _until(cond, timeout=3.0):
    loop = asyncio.get_running_loop()
    end = loop.time() + timeout
    while not cond():
        assert loop.time() < end, "timed out"
        await _real_sleep(0.01)


async def test_the_voice_remotes_air_mouse_clicks_are_ok_and_back(tmp_path, monkeypatch):
    """With its air mouse on, the W3 sends OK and Back as mouse buttons (James: "Back button seems
    to not work. Same for ok button")."""
    monkeypatch.setattr(asyncio, "sleep", _fast_sleep)
    fifo = tmp_path / "event14"
    os.mkfifo(fifo)
    kb = FakeKeyboard()
    connected = []

    async def gate():
        return True

    async def nothing():
        pass

    async def on_connect(name):
        connected.append(name)

    r = PadRemote(gate, nothing, on_connect, rescan_s=0.05, devices=lambda: {}, keyboard=lambda: kb,
                  mice=lambda: {str(fifo): "XING WEI 2.4G USB USB Composite Device Mouse"})
    r.start()
    writer = os.open(fifo, os.O_RDWR | os.O_NONBLOCK)
    try:
        await _until(lambda: r.pads)
        assert r.connected == [] and connected == []  # it's no controller: not listed, no TV wake

        def send(*events):
            os.write(writer, b"".join(EVENT.pack(0, 0, t, c, v) for t, c, v in events))

        send((2, 0, 5), (2, 1, -3), (EV_KEY, BTN_LEFT, 1), (EV_KEY, BTN_LEFT, 0), (EV_KEY, BTN_RIGHT, 1), (EV_KEY, BTN_RIGHT, 0))
        await _until(lambda: len(kb.keys) == 4)
        assert kb.keys == [(KEY_ENTER, True), (KEY_ENTER, False), (KEY_ESC, True), (KEY_ESC, False)]
    finally:
        os.close(writer)
        await r.stop()
