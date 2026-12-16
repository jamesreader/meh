"""The TV's picture settings, driven through the TV's own menu: Roku has no API for them, only
keypresses (ECP). Mapped by hand with James on 2026-12-16 (Hisense 65R6+, Roku OS 16.0.4), on the
HDMI input:

    *                    the options menu
      Down, Right        Picture settings
        Right            Screen brightness: a list, darkest at the bottom; Select picks
        Down, Down, Right  Advanced picture settings
          Backlight      0-100, Left/Right by 1 (the first item)
          Down           Brightness 0-100

The menu closes itself after a few seconds, so every change replays the path from * in one go.
A slider is set exactly without knowing where it was: press toward the end nearer the target until
it must be there (110 presses, no pauses), then count back. From a value MEH. set itself, only the
difference is pressed (to an end: the difference plus a few). Measured on the TV: ~0.1 s a counted press, ~0.06 s an unpaused one. A Roku update that moves menu items breaks this
map; remap it the same way.
"""

import asyncio
import logging
from collections.abc import Callable
from typing import Any

log = logging.getLogger(__name__)

SLIDERS = ("backlight", "brightness")  # menu order under Advanced picture settings
TO_PICTURE = ("Info", "Down", "Right")
TO_SCREEN = TO_PICTURE + ("Right",)
TO_ADVANCED = TO_PICTURE + ("Down", "Down", "Right")
FULL = 100
CLAMP = FULL + 10  # to an end for sure, even if the TV drops a press or two at full speed
SPARE = 5  # extra presses when heading to an end from a known value
SCREEN_LIST = 10  # more presses than the screen-brightness list has choices
PRESETS = {"night": {"backlight": 0}, "day": {"backlight": 50, "brightness": 50}}


class NotOnInput(Exception):
    """The TV is off or showing something other than MEH.'s input: its menu would be a different one."""


class TvPicture:
    def __init__(self, tv: Any, load: Callable[[], dict[str, Any] | None], save: Callable[[dict[str, Any]], None],
                 presets: Callable[[], dict[str, Any] | None] = lambda: None,
                 menu_gap: float = 0.8, step_gap: float = 0.05):
        self.tv = tv
        self._load = load  # what MEH. last set: {"backlight": 50, ...}
        self._save = save
        self._presets = presets
        self.menu_gap = menu_gap  # the TV animates each panel in
        self.step_gap = step_gap
        self.lock = asyncio.Lock()
        self.busy = False
        self._tasks: set[asyncio.Task] = set()

    # ---- what's known -------------------------------------------------------------------------

    @property
    def values(self) -> dict[str, Any]:
        return dict(self._load() or {})

    def presets(self) -> dict[str, dict[str, Any]]:
        return {**PRESETS, **(self._presets() or {})}

    def _remember(self, **kw: Any) -> None:
        self._save({**self.values, **kw})

    # ---- keys -------------------------------------------------------------------------------

    async def _press(self, key: str, n: int = 1, gap: float | None = None) -> None:
        for _ in range(max(0, n)):
            await self.tv.keypress(key)
            await asyncio.sleep(self.step_gap if gap is None else gap)

    async def _path(self, keys: tuple[str, ...]) -> None:
        for k in keys:
            await self._press(k, 1, self.menu_gap)

    async def check_input(self) -> None:
        app = await self.tv.active_app()
        if app != self.tv.hdmi_input.lower().replace("input", "tvinput."):
            raise NotOnInput(app or "off")

    # ---- changes ----------------------------------------------------------------------------

    async def set(self, **want: Any) -> dict[str, Any]:
        """Backlight and Brightness to exact numbers (0-100) in one trip through the menu; or Screen
        brightness (Roku's own list) to "darkest" or "brightest", on its own."""
        sliders = {k: max(0, min(FULL, int(v))) for k, v in want.items() if k in SLIDERS and v is not None}
        screen = want.get("screen")
        if screen is not None and screen not in ("darkest", "brightest"):
            raise ValueError("screen brightness is darkest or brightest")
        if not sliders and not screen:
            raise ValueError("nothing to set")
        if sliders and screen:
            raise ValueError("screen brightness on its own")  # one trip through the menu each
        async with self._busy():
            await self.check_input()
            if screen in ("darkest", "brightest"):
                await self._path(TO_SCREEN)
                await self._press("Down" if screen == "darkest" else "Up", SCREEN_LIST)
                await self._press("Select", 1, self.menu_gap)
                self._remember(screen=screen)
            if sliders:
                await self._path(TO_ADVANCED)
                at = 0
                for i, name in enumerate(SLIDERS):
                    if name not in sliders:
                        continue
                    await self._press("Down", i - at, self.menu_gap / 2)
                    at = i
                    v = sliders[name]
                    known = self.values.get(name)
                    if known is None:
                        # to the nearer end without pausing (extra presses there do nothing),
                        # then count back: right wherever it was
                        end = "Left" if v <= FULL // 2 else "Right"
                        await self._press(end, CLAMP, 0)
                        await self._press("Right" if end == "Left" else "Left", v if end == "Left" else FULL - v)
                    elif v in (0, FULL):
                        # to an end from where MEH. left it, a few spare presses so it lands there even
                        # if the remote moved it a little (James: 110 every time took far too long)
                        await self._press("Left" if v == 0 else "Right", abs(v - int(known)) + SPARE, 0)
                    else:
                        # MEH. set it last: just the difference
                        await self._press("Right" if v > known else "Left", abs(v - int(known)))
                    self._remember(**{name: v})
        return self.values

    async def step(self, name: str, delta: int) -> dict[str, Any]:
        """Backlight / Brightness up or down by some steps, from wherever it is."""
        if name not in SLIDERS or not delta:
            raise ValueError("nothing to change")
        async with self._busy():
            await self.check_input()
            await self._path(TO_ADVANCED)
            await self._press("Down", SLIDERS.index(name), self.menu_gap / 2)
            await self._press("Right" if delta > 0 else "Left", abs(delta))
            if (old := self.values.get(name)) is not None:
                self._remember(**{name: max(0, min(FULL, int(old) + delta))})
        return self.values

    async def preset(self, name: str) -> dict[str, Any]:
        p = self.presets().get(name)
        if not p:
            raise ValueError(f"no preset {name!r}")
        return await self.set(**p)

    def background(self, coro: Any) -> None:
        """For voice: answer now, change the TV over the next few seconds."""
        async def run() -> None:
            try:
                await coro
            except NotOnInput as e:
                log.info("TV picture: not on MEH.'s input (%s)", e)
            except Exception as e:
                log.warning("TV picture change failed: %s", e)
        task = asyncio.create_task(run(), name="tv-picture")
        self._tasks.add(task)
        task.add_done_callback(self._tasks.discard)

    def _busy(self) -> "_Busy":
        return _Busy(self)


class _Busy:
    def __init__(self, p: TvPicture):
        self.p = p

    async def __aenter__(self) -> None:
        await self.p.lock.acquire()
        self.p.busy = True

    async def __aexit__(self, *exc: Any) -> None:
        self.p.busy = False
        self.p.lock.release()
