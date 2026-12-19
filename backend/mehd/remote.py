"""The remote's buttons, read straight from evdev: the Plex HTPC <-> MEH. test switch and the
voice remote's talk button.

mehd listens (never grabs) to key devices, so whichever app has the screen still gets every
key, and the switch works while Plex HTPC is in front. It only listens while a switch button
is bound or while Settings is learning one: unbound (the default), nothing is opened.
MEH_REMOTE_NAME narrows it to devices whose name starts with that text.
"""

import asyncio
import contextlib
import logging
import os
import struct
import time
from collections.abc import Awaitable, Callable
from pathlib import Path

log = logging.getLogger(__name__)

EV_KEY = 1
EVENT = struct.Struct("qqHHi")  # struct input_event on 64-bit Linux: timeval, type, code, value
PRESS = 1
RELEASE = 0

# Labels for the buttons a TV remote or air mouse is likely to have (linux/input-event-codes.h).
KEY_NAMES = {
    1: "Esc", 14: "Backspace", 28: "Enter", 57: "Space", 96: "Keypad Enter", 102: "Home", 103: "Up",
    105: "Left", 106: "Right", 108: "Down", 113: "Mute", 114: "Volume down", 115: "Volume up",
    116: "Power", 127: "Compose", 128: "Stop", 139: "Menu", 142: "Sleep", 158: "Back", 159: "Forward",
    163: "Next", 164: "Play/Pause", 165: "Previous", 166: "Stop", 168: "Rewind", 172: "Home page",
    173: "Refresh", 207: "Play", 208: "Fast forward", 217: "Search", 226: "Media", 240: "Unknown",
    352: "OK", 353: "Select", 358: "Info", 362: "Program guide", 365: "EPG", 368: "Language",
    370: "Subtitle", 377: "TV", 393: "Video", 402: "Channel up", 403: "Channel down",
    582: "Voice assistant", 0x18e: "Red", 0x18f: "Green", 0x190: "Yellow", 0x191: "Blue",
    59: "F1", 60: "F2", 61: "F3", 62: "F4", 63: "F5", 64: "F6", 65: "F7", 66: "F8",
    67: "F9", 68: "F10", 87: "F11", 88: "F12",
    # the odd buttons air mice have (2026-12-19: Settings said "Key 150" for the globe button)
    140: "Calculator", 148: "Prog 1", 149: "Prog 2", 150: "Browser", 152: "Screen lock", 155: "Mail",
    156: "Bookmarks", 157: "Computer", 171: "Settings",
}

# Buttons that already do something (navigation, the TV's power and volume via tvkeys, mouse
# clicks). Binding the switch to one would make that button do two things at once.
RESERVED = {1, 14, 28, 57, 96, 103, 105, 106, 108, 113, 114, 115, 116, 142, 158, 352, 353}


def key_label(code: int | None) -> str | None:
    if code is None:
        return None
    return KEY_NAMES.get(code, f"Button {code}")


def is_reserved(code: int) -> bool:
    return code in RESERVED or 0x110 <= code < 0x160  # BTN_LEFT... mouse and joystick buttons


def key_devices(name_prefix: str | None = None, proc: Path = Path("/proc/bus/input/devices")) -> list[str]:
    """/dev/input/eventN nodes of devices that have keys (and match the name prefix, if given)."""
    try:
        text = proc.read_text()
    except OSError:
        return []
    nodes = []
    for block in text.split("\n\n"):
        name = next((ln.split('"', 2)[1] for ln in block.splitlines() if ln.startswith("N: Name=")), "")
        handlers = next((ln for ln in block.splitlines() if ln.startswith("H: Handlers=")), "")
        ev_bits = next((ln.split("=", 1)[1] for ln in block.splitlines() if ln.startswith("B: EV=")), "0")
        if not int(ev_bits, 16) & (1 << EV_KEY):
            continue
        if name_prefix and not name.startswith(name_prefix):
            continue
        node = next((h for h in handlers.split("=", 1)[-1].split() if h.startswith("event")), None)
        if node:
            nodes.append(f"/dev/input/{node}")
    return nodes


OnKey = Callable[[int], Awaitable[None]]


class KeyListener:
    """Calls on_key(code) for every key press on the matching devices, and on_release(code) for
    every release when that's set. Rescans every few seconds."""

    def __init__(self, on_key: OnKey, name_prefix: str | None = None, rescan_s: float = 5.0,
                 devices: Callable[[], list[str]] | None = None):
        self.on_key = on_key
        self.on_release: OnKey | None = None
        self.name_prefix = name_prefix
        self.rescan_s = rescan_s
        self._devices = devices or (lambda: key_devices(self.name_prefix))
        self._fds: dict[str, int] = {}
        self._task: asyncio.Task | None = None
        self._queue: asyncio.Queue[tuple[int, int]] = asyncio.Queue()

    @property
    def running(self) -> bool:
        return self._task is not None and not self._task.done()

    def start(self) -> None:
        if not self.running:
            self._task = asyncio.create_task(self._run(), name="remote-keys")

    async def stop(self) -> None:
        if self._task:
            self._task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await self._task
            self._task = None
        self._close_all()

    def _close_all(self) -> None:
        loop = asyncio.get_running_loop()
        for fd in self._fds.values():
            with contextlib.suppress(Exception):
                loop.remove_reader(fd)
            with contextlib.suppress(OSError):
                os.close(fd)
        self._fds.clear()

    def _open_new(self) -> None:
        loop = asyncio.get_running_loop()
        for path in self._devices():
            if path in self._fds:
                continue
            try:
                fd = os.open(path, os.O_RDONLY | os.O_NONBLOCK)
            except OSError as e:
                log.debug("can't read %s: %s", path, e)
                continue
            self._fds[path] = fd
            loop.add_reader(fd, self._readable, path, fd)

    def _readable(self, path: str, fd: int) -> None:
        try:
            data = os.read(fd, EVENT.size * 64)
        except BlockingIOError:
            return
        except OSError:  # unplugged: drop it, the rescan picks it up again
            data = b""
        if not data:
            asyncio.get_running_loop().remove_reader(fd)
            with contextlib.suppress(OSError):
                os.close(fd)
            self._fds.pop(path, None)
            return
        for off in range(0, len(data) - EVENT.size + 1, EVENT.size):
            _, _, etype, code, value = EVENT.unpack_from(data, off)
            if etype == EV_KEY and (value == PRESS or (value == RELEASE and self.on_release)):
                self._queue.put_nowait((code, value))

    async def _run(self) -> None:
        try:
            while True:
                self._open_new()
                try:
                    code, value = await asyncio.wait_for(self._queue.get(), self.rescan_s)
                except asyncio.TimeoutError:
                    continue
                try:
                    if value == PRESS:
                        await self.on_key(code)
                    elif self.on_release:
                        await self.on_release(code)
                except Exception:
                    log.exception("remote key handler failed")
        finally:
            self._close_all()


class SwitchButton:
    """The test switch's button: bound, unbound, or learning the next press."""

    DEBOUNCE_S = 0.8

    def __init__(self, on_switch: Callable[[], Awaitable[None]], on_learned: Callable[[int | None, str | None], Awaitable[None]],
                 name_prefix: str | None = None, listener_factory=KeyListener):
        self.on_switch = on_switch
        self.on_learned = on_learned
        self.code: int | None = None
        self.learning = False
        self._last = 0.0
        self._learn_timeout: asyncio.Task | None = None
        self.listener = listener_factory(self._on_key, name_prefix)

    def bind(self, code: int | None) -> None:
        self.code = code
        self._sync()

    def _sync(self) -> None:
        if self.code is not None or self.learning:
            self.listener.start()
        elif self.listener.running:
            asyncio.create_task(self.listener.stop())

    def learn(self, timeout_s: float = 15.0) -> None:
        self.learning = True
        self._sync()
        if self._learn_timeout:
            self._learn_timeout.cancel()
        self._learn_timeout = asyncio.create_task(self._expire(timeout_s))

    async def cancel_learn(self) -> None:
        if self.learning:
            self.learning = False
            self._sync()
            await self.on_learned(None, "timeout")

    async def _expire(self, timeout_s: float) -> None:
        await asyncio.sleep(timeout_s)
        await self.cancel_learn()

    async def _on_key(self, code: int) -> None:
        if self.learning:
            if is_reserved(code):
                await self.on_learned(None, f"{key_label(code)} is already taken. Press another button.")
                return
            self.learning = False
            if self._learn_timeout:
                self._learn_timeout.cancel()
            self.code = code
            self._last = time.monotonic()  # the press that taught it doesn't also switch
            await self.on_learned(code, None)
            self._sync()
            return
        if code == self.code and time.monotonic() - self._last >= self.DEBOUNCE_S:
            self._last = time.monotonic()
            await self.on_switch()

    async def close(self) -> None:
        if self._learn_timeout:
            self._learn_timeout.cancel()
        await self.listener.stop()


class TalkButton:
    """The voice remote's talk button: held, it's push-to-talk (press starts listening, release
    stops); tapped, it starts listening and the end of speech stops it. Bound and learned like the
    switch button; unbound (the default), no device is opened for it."""

    def __init__(self, on_down: Callable[[], Awaitable[None]], on_up: Callable[[], Awaitable[None]],
                 on_learned: Callable[[int | None, str | None], Awaitable[None]],
                 name_prefix: str | None = None, listener_factory=KeyListener, taken: Callable[[], set[int]] = set):
        self.on_down = on_down
        self.on_up = on_up
        self.on_learned = on_learned
        self.taken = taken  # other buttons' codes (the switch), which the talk button can't share
        self.code: int | None = None
        self.learning = False
        self._learn_timeout: asyncio.Task | None = None
        self.listener = listener_factory(self._on_key, name_prefix)
        self.listener.on_release = self._on_release

    def bind(self, code: int | None) -> None:
        self.code = code
        self._sync()

    def _sync(self) -> None:
        if self.code is not None or self.learning:
            self.listener.start()
        elif self.listener.running:
            asyncio.create_task(self.listener.stop())

    def learn(self, timeout_s: float = 15.0) -> None:
        self.learning = True
        self._sync()
        if self._learn_timeout:
            self._learn_timeout.cancel()
        self._learn_timeout = asyncio.create_task(self._expire(timeout_s))

    async def cancel_learn(self) -> None:
        if self.learning:
            self.learning = False
            self._sync()
            await self.on_learned(None, "timeout")

    async def _expire(self, timeout_s: float) -> None:
        await asyncio.sleep(timeout_s)
        await self.cancel_learn()

    async def _on_key(self, code: int) -> None:
        if self.learning:
            if is_reserved(code) or code in self.taken():
                await self.on_learned(None, f"{key_label(code)} is already taken. Press another button.")
                return
            self.learning = False
            if self._learn_timeout:
                self._learn_timeout.cancel()
            self.code = code
            self._ignore_release = True  # the press that taught it doesn't also start listening
            await self.on_learned(code, None)
            self._sync()
            return
        if code == self.code:
            await self.on_down()

    async def _on_release(self, code: int) -> None:
        if code == self.code:
            if getattr(self, "_ignore_release", False):
                self._ignore_release = False
                return
            await self.on_up()

    async def close(self) -> None:
        if self._learn_timeout:
            self._learn_timeout.cancel()
        await self.listener.stop()
