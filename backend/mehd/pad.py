"""A game controller as MEH.'s remote (James, 2026-12-16: "use the controller as a remote in MEH just
like in SBP", and "waking the box/TV when a controller is turned on and reconnects").

mehd reads each controller's evdev node and, while MEH. (or its video) has the screen, presses the
keys the TV remote would on a virtual keyboard (uinput): the D-pad or left stick are the arrows,
A is OK (Enter), B is Back (Esc), Start is Play/Pause, Y is the screen's Search (/). The Xbox button
switches to Steam. While
Steam has the screen the controller is Steam's alone. A controller that connects (turned on)
wakes the TV to the box's input.

Raw evdev and uinput, like remote.py: no new dependencies. Steam's own virtual pads (uinput, under
/devices/virtual/input) are left alone, or every press would come twice.

A voice remote's air mouse is read the same way (James, 2026-12-19: "handle mouse mode"). With its
air mouse on, the W3 sends OK and Back as the left and right mouse buttons, which MEH. never saw, and
the pointer wandered over the screen. Its mouse node is taken (grabbed) so the pointer stays put, and
its clicks are OK and Back.
"""

import asyncio
import contextlib
import fcntl
import logging
import os
import struct
from collections.abc import Awaitable, Callable
from pathlib import Path

from .remote import EVENT

log = logging.getLogger(__name__)

EV_SYN, EV_KEY, EV_ABS = 0, 1, 3
ABS_X, ABS_Y, ABS_HAT0X, ABS_HAT0Y = 0x00, 0x01, 0x10, 0x11
BTN_SOUTH, BTN_EAST, BTN_NORTH, BTN_WEST = 0x130, 0x131, 0x133, 0x134
BTN_TL, BTN_TR, BTN_SELECT, BTN_START, BTN_MODE = 0x136, 0x137, 0x13A, 0x13B, 0x13C
KEY_ESC, KEY_ENTER, KEY_UP, KEY_LEFT, KEY_RIGHT, KEY_DOWN, KEY_PLAYPAUSE = 1, 28, 103, 105, 106, 108, 164
KEY_PAGEUP, KEY_PAGEDOWN, KEY_SLASH = 104, 109, 53
BTN_LEFT, BTN_RIGHT = 0x110, 0x111

# controller button -> remote key
# the shoulder buttons: the menu's previous and next tab (James, 2026-12-18: "use the shoulder buttons
# to slide between tabs"); PageUp/PageDown, which nothing else in MEH. uses
# Y (BTN_WEST, 0x134, under both xpad and Bluetooth's hid-microsoft) opens the screen's own Search
# (James, 2026-12-19): "/", the web's usual search key, which nothing else in MEH. uses
BUTTONS = {BTN_SOUTH: KEY_ENTER, BTN_EAST: KEY_ESC, BTN_START: KEY_PLAYPAUSE, BTN_TL: KEY_PAGEUP, BTN_TR: KEY_PAGEDOWN,
           BTN_WEST: KEY_SLASH}
SWITCH = BTN_MODE  # the Xbox button: over to Steam
MOUSE_BUTTONS = {BTN_LEFT: KEY_ENTER, BTN_RIGHT: KEY_ESC}  # an air mouse's clicks: OK and Back
AIR_MICE = ("XING WEI 2.4G",)  # remotes whose air mouse is MEH.'s, by the start of their name (the W3)
EVIOCGRAB = 0x40044590
HAT = {(ABS_HAT0X, -1): KEY_LEFT, (ABS_HAT0X, 1): KEY_RIGHT, (ABS_HAT0Y, -1): KEY_UP, (ABS_HAT0Y, 1): KEY_DOWN}
STICK_ON, STICK_OFF = 0.6, 0.35  # of full tilt: press past this, let go under that

VIRTUAL_NAME = "MEH. controller keys"

# ioctls (linux/uinput.h, linux/input.h)
UI_SET_EVBIT, UI_SET_KEYBIT = 0x40045564, 0x40045565
UI_DEV_SETUP, UI_DEV_CREATE, UI_DEV_DESTROY = 0x405C5503, 0x5501, 0x5502
BUS_VIRTUAL = 0x06


def eviocgabs(axis: int) -> int:
    return 0x80184540 + axis  # _IOR('E', 0x40 + axis, struct input_absinfo)


def pads(proc: Path = Path("/proc/bus/input/devices")) -> dict[str, str]:
    """{/dev/input/eventN: name} for game controllers (a joystick handler), not Steam's or ours."""
    try:
        text = proc.read_text()
    except OSError:
        return {}
    out = {}
    for block in text.split("\n\n"):
        lines = block.splitlines()
        name = next((ln.split('"', 2)[1] for ln in lines if ln.startswith("N: Name=")), "")
        sysfs = next((ln for ln in lines if ln.startswith("S: Sysfs=")), "")
        handlers = next((ln.split("=", 1)[1] for ln in lines if ln.startswith("H: Handlers=")), "").split()
        if not any(h.startswith("js") for h in handlers) or name == VIRTUAL_NAME:
            continue
        if "/devices/virtual/input/" in sysfs:  # uinput: Steam's virtual pads (the real one is already read)
            continue
        node = next((h for h in handlers if h.startswith("event")), None)
        if node:
            out[f"/dev/input/{node}"] = name
    return out


def air_mice(prefixes: tuple[str, ...] = AIR_MICE, proc: Path = Path("/proc/bus/input/devices")) -> dict[str, str]:
    """{/dev/input/eventN: name} for the air mouse of a remote MEH. knows."""
    try:
        text = proc.read_text()
    except OSError:
        return {}
    out = {}
    for block in text.split("\n\n"):
        lines = block.splitlines()
        name = next((ln.split('"', 2)[1] for ln in lines if ln.startswith("N: Name=")), "")
        handlers = next((ln.split("=", 1)[1] for ln in lines if ln.startswith("H: Handlers=")), "").split()
        if not name.endswith("Mouse") or not name.startswith(prefixes) or not any(h.startswith("mouse") for h in handlers):
            continue
        node = next((h for h in handlers if h.startswith("event")), None)
        if node:
            out[f"/dev/input/{node}"] = name
    return out


class Keyboard:
    """A virtual keyboard that presses the remote's keys."""

    KEYS = (KEY_ESC, KEY_ENTER, KEY_UP, KEY_LEFT, KEY_RIGHT, KEY_DOWN, KEY_PLAYPAUSE, KEY_PAGEUP, KEY_PAGEDOWN, KEY_SLASH)

    def __init__(self, path: str = "/dev/uinput"):
        self.fd = os.open(path, os.O_WRONLY | os.O_NONBLOCK)
        try:
            fcntl.ioctl(self.fd, UI_SET_EVBIT, EV_KEY)
            for k in range(1, 256):  # a whole keyboard, so X takes it for one
                fcntl.ioctl(self.fd, UI_SET_KEYBIT, k)
            setup = struct.pack("HHHH80sI", BUS_VIRTUAL, 0x4D45, 0x4844, 1, VIRTUAL_NAME.encode(), 0)
            fcntl.ioctl(self.fd, UI_DEV_SETUP, setup)
            fcntl.ioctl(self.fd, UI_DEV_CREATE)
        except OSError:
            os.close(self.fd)
            raise

    def key(self, code: int, down: bool) -> None:
        os.write(self.fd, EVENT.pack(0, 0, EV_KEY, code, 1 if down else 0) + EVENT.pack(0, 0, EV_SYN, 0, 0))

    def close(self) -> None:
        with contextlib.suppress(OSError):
            fcntl.ioctl(self.fd, UI_DEV_DESTROY)
        with contextlib.suppress(OSError):
            os.close(self.fd)


class Pad:
    """One controller's state: which remote keys it holds down, the stick's range."""

    def __init__(self, path: str, name: str, fd: int, mouse: bool = False):
        self.path, self.name, self.fd, self.mouse = path, name, fd, mouse
        self.hat: dict[int, int] = {}
        self.stick: int | None = None  # the arrow the stick holds
        self.axes: dict[int, tuple[int, int]] = {}
        for axis in (ABS_X, ABS_Y):
            try:
                buf = fcntl.ioctl(fd, eviocgabs(axis), b"\0" * 24)
                _, lo, hi, *_ = struct.unpack("6i", buf)
                if hi > lo:
                    self.axes[axis] = (lo, hi)
            except OSError:
                pass
        self.raw = {axis: (lo + hi) // 2 for axis, (lo, hi) in self.axes.items()}

    def tilt(self, axis: int) -> float:
        lo, hi = self.axes.get(axis, (-1, 1))
        return (self.raw.get(axis, 0) - (lo + hi) / 2) / ((hi - lo) / 2)

    def stick_arrow(self) -> int | None:
        """The arrow the left stick points at, with hysteresis (STICK_ON to press, STICK_OFF to let go)."""
        x, y = self.tilt(ABS_X), self.tilt(ABS_Y)
        held = self.stick is not None
        limit = STICK_OFF if held else STICK_ON
        if max(abs(x), abs(y)) < limit:
            return None
        if abs(x) >= abs(y):
            arrow = KEY_RIGHT if x > 0 else KEY_LEFT
        else:
            arrow = KEY_DOWN if y > 0 else KEY_UP
        if held and arrow != self.stick and max(abs(x), abs(y)) < STICK_ON:
            return self.stick  # swinging through the middle: keep the one held until it's clear
        return arrow


Gate = Callable[[], Awaitable[bool]]


class PadRemote:
    """Watches for controllers (rescanning), wakes the TV when one connects, and turns presses
    into remote keys while `gate()` says MEH. has the screen."""

    def __init__(self, gate: Gate, on_switch: Callable[[], Awaitable[None]],
                 on_connect: Callable[[str], Awaitable[None]], rescan_s: float = 2.0,
                 devices: Callable[[], dict[str, str]] | None = None, keyboard: Callable[[], "Keyboard"] | None = None,
                 mice: Callable[[], dict[str, str]] | None = None):
        self.gate = gate
        self.on_switch = on_switch
        self.on_connect = on_connect
        self.rescan_s = rescan_s
        # looked up late, so tests can swap the module's pads/Keyboard out
        self._devices = devices or (lambda: pads())
        self._mice = mice or (lambda: air_mice())
        self._make_keyboard = keyboard or (lambda: Keyboard())
        self.keyboard: Keyboard | None = None
        self.pads: dict[str, Pad] = {}
        self.down: set[int] = set()  # remote keys held on the virtual keyboard
        self._queue: asyncio.Queue[tuple[str, int, int, int]] = asyncio.Queue()
        self._task: asyncio.Task | None = None
        self._first_scan = True

    @property
    def connected(self) -> list[str]:
        return sorted({p.name for p in self.pads.values() if not p.mouse})

    @property
    def running(self) -> bool:
        return self._task is not None and not self._task.done()

    def start(self) -> None:
        if not self.running:
            self._first_scan = True
            self._task = asyncio.create_task(self._run(), name="pad-remote")

    async def stop(self) -> None:
        if self._task:
            self._task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await self._task
            self._task = None
        self._release_all()
        loop = asyncio.get_running_loop()
        for p in list(self.pads.values()):
            self._drop(p, loop)
        if self.keyboard:
            self.keyboard.close()
            self.keyboard = None

    def _drop(self, p: Pad, loop: asyncio.AbstractEventLoop) -> None:
        with contextlib.suppress(Exception):
            loop.remove_reader(p.fd)
        with contextlib.suppress(OSError):
            os.close(p.fd)
        self.pads.pop(p.path, None)

    def _scan(self) -> list[str]:
        """Open controllers that turned up; the names of the new ones."""
        loop = asyncio.get_running_loop()
        new = []
        found = [(path, name, False) for path, name in self._devices().items()]
        found += [(path, name, True) for path, name in self._mice().items()]
        for path, name, mouse in found:
            if path in self.pads:
                continue
            try:
                fd = os.open(path, os.O_RDONLY | os.O_NONBLOCK)
            except OSError as e:
                log.debug("pad: can't read %s: %s", path, e)
                continue
            if mouse:  # the pointer stays put, and the clicks reach nothing else
                try:
                    fcntl.ioctl(fd, EVIOCGRAB, 1)
                except OSError as e:
                    log.debug("pad: can't take %s's air mouse: %s", name, e)
            self.pads[path] = Pad(path, name, fd, mouse)
            loop.add_reader(fd, self._readable, path)
            log.info("pad: %s connected (%s)", name, path)
            if not mouse:
                new.append(name)
        return new

    def _readable(self, path: str) -> None:
        p = self.pads.get(path)
        if not p:
            return
        try:
            data = os.read(p.fd, EVENT.size * 64)
        except BlockingIOError:
            return
        except OSError:
            data = b""
        if not data:  # turned off or out of range
            log.info("pad: %s gone", p.name)
            self._drop(p, asyncio.get_running_loop())
            self._queue.put_nowait((path, -1, 0, 0))
            return
        for off in range(0, len(data) - EVENT.size + 1, EVENT.size):
            _, _, etype, code, value = EVENT.unpack_from(data, off)
            if etype in (EV_KEY, EV_ABS):
                self._queue.put_nowait((path, etype, code, value))

    async def _run(self) -> None:
        try:
            while True:
                new = self._scan()
                if new and not self._first_scan:
                    with contextlib.suppress(Exception):
                        await self.on_connect(new[0])
                self._first_scan = False
                try:
                    path, etype, code, value = await asyncio.wait_for(self._queue.get(), self.rescan_s)
                except asyncio.TimeoutError:
                    continue
                try:
                    await self._event(path, etype, code, value)
                except Exception:
                    log.exception("pad event failed")
        finally:
            self._release_all()

    async def _event(self, path: str, etype: int, code: int, value: int) -> None:
        if etype == -1:  # a controller went away: let go of whatever it held
            self._release_all()
            return
        p = self.pads.get(path)
        if not p:
            return
        if etype == EV_KEY:
            if code == SWITCH:
                if value == 1 and await self.gate():
                    await self.on_switch()
                return
            key = (MOUSE_BUTTONS if p.mouse else BUTTONS).get(code)
            if key is None:
                if value == 1:
                    log.debug("pad: %s button %#x does nothing in MEH.", p.name, code)
                return
            await self._set(key, value != 0)
        elif code in (ABS_HAT0X, ABS_HAT0Y):
            old = p.hat.get(code, 0)
            p.hat[code] = value
            if old and old != value:
                await self._set(HAT[(code, old)], False)
            if value:
                await self._set(HAT[(code, 1 if value > 0 else -1)], True)
        elif code in (ABS_X, ABS_Y) and code in p.axes:
            p.raw[code] = value
            arrow = p.stick_arrow()
            if arrow != p.stick:
                if p.stick is not None:
                    await self._set(p.stick, False)
                p.stick = arrow
                if arrow is not None:
                    await self._set(arrow, True)

    async def _set(self, key: int, down: bool) -> None:
        if down:
            if key in self.down or not await self.gate():
                return
            if not self.keyboard:
                self.keyboard = self._make_keyboard()
                await asyncio.sleep(0.3)  # X picks the new keyboard up before its first key
            self.keyboard.key(key, True)
            self.down.add(key)
        elif key in self.down:
            self.down.discard(key)
            if self.keyboard:
                self.keyboard.key(key, False)

    def _release_all(self) -> None:
        if self.keyboard:
            for key in list(self.down):
                with contextlib.suppress(OSError):
                    self.keyboard.key(key, False)
        self.down.clear()
