"""The TV on its own (James, 2026-12-17: "configurable sleep time for TV in MEH when nothing is
playing ... automatic dimming at configurable time when something is playing").

Sleep: with nothing playing (or paused), the TV off after 30 minutes, an hour or two with no press,
no playback and no turning the TV on. A minute before, the UI says so and any press keeps it on.
Never while Steam has the screen (MEH. can't see the controller there), and never when the TV is
on another input or one of its own apps: someone is using it.

Night dimming: from the chosen time (10 PM to 1 AM) until 6 AM, a movie or show still playing
(or started then) gets the TV's "night" picture (Settings > TV picture; backlight 0 unless he saved
his own), once a night. The first time the TV is on MEH. after 6 AM it goes back to what it was,
unless he changed it himself since: then it's his.
"""

import asyncio
import contextlib
import datetime as dt
import logging
import time
from collections.abc import Callable
from typing import Any

from .picture import SLIDERS, NotOnInput

log = logging.getLogger(__name__)

SLEEP_MINUTES = (0, 30, 60, 120)  # 0: never
DIM_AT = ("off", "22:00", "23:00", "00:00", "01:00")
MORNING_H = 6
WARN_S = 60
TICK_S = 15


def night_of(now: dt.datetime) -> str:
    """The night a moment belongs to: 1 AM on the 17th is the night of the 16th."""
    return (now - dt.timedelta(hours=MORNING_H)).date().isoformat()


def in_dim_window(now: dt.datetime, at: str) -> bool:
    """From `at` until 6 AM."""
    h, m = (int(x) for x in at.split(":"))
    shifted = now - dt.timedelta(hours=MORNING_H)
    return shifted.hour * 60 + shifted.minute >= (h - MORNING_H) % 24 * 60 + m


def input_app(tv: Any) -> str:
    """What the TV's active app is while it shows MEH.: "InputHDMI2" -> "tvinput.hdmi2"."""
    return str(tv.hdmi_input).lower().replace("input", "tvinput.")


class TvAuto:
    def __init__(self, d: Any, clock: Callable[[], dt.datetime] = dt.datetime.now,
                 mono: Callable[[], float] = time.monotonic, tick_s: float = TICK_S):
        self.d = d
        self.clock = clock
        self.mono = mono  # the same clock as d.input_at and d.last_played
        self.tick_s = tick_s
        self.tv_on: bool | None = None
        self.woke_at = mono()  # turning the TV on counts as using it
        self.warned_for: float | None = None  # the quiet stretch the warning went out for
        self._task: asyncio.Task | None = None

    def start(self) -> None:
        if self.d.tv is not None and self._task is None:
            self._task = asyncio.create_task(self._loop(), name="tv-auto")

    async def close(self) -> None:
        if self._task:
            self._task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await self._task
            self._task = None

    async def _loop(self) -> None:
        while True:
            await asyncio.sleep(self.tick_s)
            try:
                await self.tick()
            except Exception:
                log.exception("TV sleep / night dimming")

    async def tick(self) -> str | None:
        """One look. What it did, for the tests: "dimmed", "restored", "warned", "slept" or None."""
        if self.d.tv is None:
            return None
        return await self._night() or await self._sleep()

    # ---- what's going on ------------------------------------------------------------------------

    def _live(self) -> bool:
        s = self.d.session
        return s is not None and not s.ended

    def _playing(self) -> bool:
        return self._live() and not self.d.session.paused

    # ---- sleep ----------------------------------------------------------------------------------

    async def _sleep(self) -> str | None:
        minutes = self.d.prefs.get("tv_sleep_minutes")
        if not minutes:
            return None
        try:
            on = await self.d.tv.power_mode() == "PowerOn"
        except Exception:
            return None
        if on and self.tv_on is False:
            self.woke_at = self.mono()
        self.tv_on = on
        if not on or self._playing() or self.d.steam.active:
            return None
        since = max(self.d.input_at, self.d.last_played, self.woke_at)
        left = minutes * 60 - (self.mono() - since)
        if left > WARN_S:
            return None
        try:
            if await self.d.tv.active_app() != input_app(self.d.tv):
                return None
        except Exception:
            return None
        if left > 0:
            if self.warned_for == since:
                return None
            self.warned_for = since
            await self.d.events.broadcast({"type": "tv-sleep", "in_s": round(left)})
            return "warned"
        await self.d.tv.keypress("PowerOff")
        self.tv_on = False
        log.info("TV off: nothing playing and no press for %d min", minutes)
        await self.d.events.broadcast({"type": "tv-sleep", "in_s": 0})
        return "slept"

    # ---- night dimming --------------------------------------------------------------------------

    async def _night(self) -> str | None:
        p = self.d.picture
        if p is None or p.busy:
            return None
        st = self.d.state.get("night_dim") or {}
        now = self.clock()
        night = night_of(now)
        if st.get("dimmed") and st.get("night") != night:
            return await self._restore(p, st)
        at = self.d.prefs.get("night_dim")
        if not at or at == "off" or st.get("night") == night or not in_dim_window(now, at) or not self._live():
            return None
        before = {k: v for k, v in p.values.items() if k in SLIDERS}
        try:
            after = await p.preset("night")
        except NotOnInput:
            return None
        except Exception as e:
            log.warning("night dimming: the TV's menu didn't take it: %s", e)
            return None
        dimmed = {k: after[k] for k in SLIDERS if k in after}
        self.d.state.update(night_dim={"night": night, "before": before, "dimmed": dimmed})
        log.info("night dimming: %s -> %s", before, dimmed)
        return "dimmed"

    async def _restore(self, p: Any, st: dict[str, Any]) -> str | None:
        dimmed = st["dimmed"]
        if any(p.values.get(k) != v for k, v in dimmed.items()):
            self.d.state.update(night_dim={**st, "dimmed": None})  # he changed it since: his picture now
            return None
        back = st.get("before") or {}
        if not all(k in back for k in dimmed):
            back = {**p.presets().get("day", {}), **back}  # MEH. never knew it: the day preset
        if not any(k in back for k in SLIDERS):
            self.d.state.update(night_dim={**st, "dimmed": None})
            return None
        try:
            await p.set(**{k: back[k] for k in SLIDERS if k in back})
        except NotOnInput:
            return None  # off, or on something else: the next time it's on MEH.
        except Exception as e:
            log.warning("night dimming: couldn't put the picture back: %s", e)
            return None
        self.d.state.update(night_dim={**st, "dimmed": None})
        log.info("night dimming: picture back to %s", back)
        return "restored"
