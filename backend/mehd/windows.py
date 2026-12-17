"""Which app has the TV: MEH.'s UI, mpv playing for MEH., Steam's Big Picture (or a game), Plex HTPC.

The kiosk is plain Xorg with matchbox: one full-screen window at a time. We find windows by
WM_CLASS / title in the EWMH client list and bring one to the front with _NET_ACTIVE_WINDOW,
which matchbox honours. libX11 is called through ctypes, so the box needs no extra packages.
Everything here is blocking: call it from a thread (asyncio.to_thread).
"""

import ctypes
import ctypes.util
import logging
import os
from dataclasses import dataclass
from typing import Protocol

log = logging.getLogger(__name__)

APPS = ("plex", "meh", "mpv", "steam")
BIG_PICTURE = "Steam Big Picture Mode"


@dataclass(frozen=True)
class Window:
    id: int
    wm_class: tuple[str, ...]
    title: str


def classify(w: Window) -> str | None:
    """plex, meh (the UI's kiosk browser window), mpv, steam (Big Picture), game (one Steam
    started: steam_app_<id>) or steam-desktop (Steam's other windows: no use on a TV)."""
    classes = {c.lower() for c in w.wm_class}
    if w.title == BIG_PICTURE:
        return "steam"
    if any(c.startswith("steam_app_") for c in classes):
        return "game"
    if classes & {"steam", "steamwebhelper"}:
        return "steam-desktop"
    if classes & {"plex-bin", "plex htpc"} or w.title == "Plex HTPC":
        return "plex"
    if "mpv" in classes:
        return "mpv"
    # The kiosk launcher starts the browser with --class=meh-ui; the page title is "MEH." either way.
    if "meh-ui" in classes or w.title.startswith("MEH."):
        return "meh"
    return None


class WindowSystem(Protocol):
    def windows(self) -> list[Window]: ...
    def active(self) -> int | None: ...
    def activate(self, window_id: int) -> None: ...


class Unavailable(RuntimeError):
    pass


# ---- libX11 via ctypes ---------------------------------------------------------------------------

class _XClientMessageEvent(ctypes.Structure):
    _fields_ = [
        ("type", ctypes.c_int), ("serial", ctypes.c_ulong), ("send_event", ctypes.c_int),
        ("display", ctypes.c_void_p), ("window", ctypes.c_ulong), ("message_type", ctypes.c_ulong),
        ("format", ctypes.c_int), ("data", ctypes.c_long * 5),
    ]


class _XEvent(ctypes.Union):
    _fields_ = [("xclient", _XClientMessageEvent), ("pad", ctypes.c_long * 24)]


ClientMessage = 33
SubstructureRedirectMask = 1 << 20
SubstructureNotifyMask = 1 << 19
AnyPropertyType = 0


class X11(WindowSystem):
    """A short-lived connection per call: the X server can restart under us (kiosk relaunch)."""

    def __init__(self, display: str | None = None):
        self.display_name = display or os.environ.get("DISPLAY")
        path = ctypes.util.find_library("X11")
        if not path:
            raise Unavailable("libX11 not found")
        x = ctypes.CDLL(path)
        x.XOpenDisplay.restype = ctypes.c_void_p
        x.XOpenDisplay.argtypes = [ctypes.c_char_p]
        x.XDefaultRootWindow.restype = ctypes.c_ulong
        x.XDefaultRootWindow.argtypes = [ctypes.c_void_p]
        x.XInternAtom.restype = ctypes.c_ulong
        x.XInternAtom.argtypes = [ctypes.c_void_p, ctypes.c_char_p, ctypes.c_int]
        x.XGetWindowProperty.argtypes = [
            ctypes.c_void_p, ctypes.c_ulong, ctypes.c_ulong, ctypes.c_long, ctypes.c_long, ctypes.c_int,
            ctypes.c_ulong, ctypes.POINTER(ctypes.c_ulong), ctypes.POINTER(ctypes.c_int),
            ctypes.POINTER(ctypes.c_ulong), ctypes.POINTER(ctypes.c_ulong), ctypes.POINTER(ctypes.c_void_p),
        ]
        x.XFree.argtypes = [ctypes.c_void_p]
        x.XSendEvent.argtypes = [ctypes.c_void_p, ctypes.c_ulong, ctypes.c_int, ctypes.c_long,
                                 ctypes.POINTER(_XEvent)]
        x.XRaiseWindow.argtypes = [ctypes.c_void_p, ctypes.c_ulong]
        x.XFlush.argtypes = [ctypes.c_void_p]
        x.XCloseDisplay.argtypes = [ctypes.c_void_p]
        x.XSetErrorHandler.restype = ctypes.c_void_p
        self.x = x
        # A window can vanish between listing and reading it; don't let Xlib's default handler exit().
        self._on_error = ctypes.CFUNCTYPE(ctypes.c_int, ctypes.c_void_p, ctypes.c_void_p)(lambda d, e: 0)
        x.XSetErrorHandler(self._on_error)

    def _open(self) -> ctypes.c_void_p:
        if not self.display_name:
            raise Unavailable("no DISPLAY")
        d = self.x.XOpenDisplay(self.display_name.encode())
        if not d:
            raise Unavailable(f"can't open X display {self.display_name}")
        return d

    def _prop(self, d, win: int, name: str, kind: str) -> list[int] | bytes | None:
        atom = self.x.XInternAtom(d, name.encode(), 0)
        actual_type, actual_format = ctypes.c_ulong(), ctypes.c_int()
        nitems, after, data = ctypes.c_ulong(), ctypes.c_ulong(), ctypes.c_void_p()
        status = self.x.XGetWindowProperty(
            d, win, atom, 0, 4096, 0, AnyPropertyType, ctypes.byref(actual_type), ctypes.byref(actual_format),
            ctypes.byref(nitems), ctypes.byref(after), ctypes.byref(data),
        )
        if status != 0 or not data.value:
            return None
        try:
            n = nitems.value
            if kind == "ids":  # format-32 items are C longs in Xlib's buffer
                return list(ctypes.cast(data, ctypes.POINTER(ctypes.c_ulong))[:n])
            return ctypes.string_at(data, n)
        finally:
            self.x.XFree(data)

    def windows(self) -> list[Window]:
        d = self._open()
        try:
            root = self.x.XDefaultRootWindow(d)
            out = []
            for wid in self._prop(d, root, "_NET_CLIENT_LIST", "ids") or []:
                raw_class = self._prop(d, wid, "WM_CLASS", "bytes") or b""
                title = self._prop(d, wid, "_NET_WM_NAME", "bytes") or self._prop(d, wid, "WM_NAME", "bytes") or b""
                out.append(Window(
                    id=wid,
                    wm_class=tuple(p.decode(errors="replace") for p in raw_class.split(b"\0") if p),
                    title=title.decode(errors="replace"),
                ))
            return out
        finally:
            self.x.XCloseDisplay(d)

    def active(self) -> int | None:
        d = self._open()
        try:
            ids = self._prop(d, self.x.XDefaultRootWindow(d), "_NET_ACTIVE_WINDOW", "ids")
            return ids[0] if ids else None
        finally:
            self.x.XCloseDisplay(d)

    def activate(self, window_id: int) -> None:
        d = self._open()
        try:
            root = self.x.XDefaultRootWindow(d)
            ev = _XEvent()
            ev.xclient.type = ClientMessage
            ev.xclient.send_event = 1
            ev.xclient.window = window_id
            ev.xclient.message_type = self.x.XInternAtom(d, b"_NET_ACTIVE_WINDOW", 0)
            ev.xclient.format = 32
            ev.xclient.data[0] = 2  # source: a pager, i.e. the user asked for it
            self.x.XSendEvent(d, root, 0, SubstructureRedirectMask | SubstructureNotifyMask, ctypes.byref(ev))
            self.x.XRaiseWindow(d, window_id)
            self.x.XFlush(d)
        finally:
            self.x.XCloseDisplay(d)


# ---- the switcher --------------------------------------------------------------------------------

class Switcher:
    """Finds the three apps' windows and brings one to the front."""

    def __init__(self, ws: WindowSystem | None):
        self.ws = ws

    @classmethod
    def from_env(cls) -> "Switcher":
        if not os.environ.get("DISPLAY"):
            return cls(None)
        try:
            return cls(X11())
        except Unavailable as e:
            log.info("window switching off: %s", e)
            return cls(None)

    def find(self) -> dict[str, Window]:
        if not self.ws:
            raise Unavailable("no X display")
        found: dict[str, Window] = {}
        for w in self.ws.windows():
            app = classify(w)
            if app and app not in found:
                found[app] = w
        return found

    def front(self) -> str | None:
        """Which app has the screen right now: "other" for a window none of ours (a game Steam
        didn't name), None when nothing has it."""
        if not self.ws:
            return None
        active = self.ws.active()
        if not active:
            return None
        for app, w in self.find().items():
            if w.id == active:
                return app
        return "other"

    def status(self) -> dict[str, object]:
        try:
            found = self.find()
            return {"available": True, "front": self.front(), "running": sorted(found)}
        except Exception as e:
            return {"available": False, "front": None, "running": [], "reason": str(e)}

    def show(self, app: str) -> bool:
        """Bring plex, meh, mpv or steam to the front. False if that app has no window."""
        if app not in APPS:
            raise ValueError(app)
        w = self.find().get(app)
        if not w or not self.ws:
            return False
        self.ws.activate(w.id)
        return True
