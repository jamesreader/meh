"""Small persistent state: client identity and the Plex link. Stored 0600, never logged."""

import json
import os
import uuid
from pathlib import Path
from typing import Any


class StateStore:
    def __init__(self, state_dir: Path, name: str = "state.json"):
        self.path = state_dir / name
        self._data: dict[str, Any] = {}
        if self.path.exists():
            self._data = json.loads(self.path.read_text())

    def get(self, key: str, default: Any = None) -> Any:
        return self._data.get(key, default)

    def update(self, **values: Any) -> None:
        self._data.update(values)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.path.with_suffix(".tmp")
        fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(fd, "w") as f:
            json.dump(self._data, f, indent=2)
        os.replace(tmp, self.path)

    def client_id(self) -> str:
        """Stable X-Plex-Client-Identifier for this install."""
        cid = self.get("client_id")
        if not cid:
            cid = f"meh-{uuid.uuid4()}"
            self.update(client_id=cid)
        return cid


class Prefs:
    """User settings (Settings screen). A separate file from state.json: no secrets in here."""

    DEFAULTS: dict[str, Any] = {
        "taglines": True,  # joke microcopy on; off swaps every line for its plain twin
        "switch_key": None,
        "talk_key": None,  # evdev key code of the voice remote's talk button; unbound until James picks  # evdev key code of the Plex HTPC <-> MEH. button; unbound until James picks
        "subtitle_languages": ["en"],
        "menu": "top",  # "top": a bar of tabs across the top; "side": Plex's left-hand menu
        "match_frame_rate": False,  # the TV switches to the video's rate while it plays (off until tried on the TV)
        "audio_passthrough": "off",  # "off", "dd" (AC3), "ddp" (AC3 + E-AC3): sent to the TV to decode
        "audio_channels": "auto",  # "auto", "stereo", "5.1", "7.1": what mpv mixes PCM to
        # Reclinarr defaults for Get It; None = worked out from Radarr/Sonarr (see Reclinarr.defaults)
        "reclinarr_movie_profile": None,
        "reclinarr_movie_root": None,
        "reclinarr_show_profile": None,
        "reclinarr_show_root": None,
        "reclinarr_tv_monitor": "all",
        "sponsorblock": "button",
        "youtube_autoplay": True,  # the next video in the row starts when one ends (James, 2026-12-19)
        "screensaver": True,  # backdrops from the library after a while with no key pressed (or paused that long)
        "screensaver_minutes": 5,
        # OK on the screensaver opens the title it shows; off, every button only wakes it (Kara didn't
        # like being sent off to a title page: James, 2026-12-20)
        "screensaver_opens": False,
        "animations": True,  # focus moves slide, focus rings ease (James, 2026-12-16); off: they jump
        # a held arrow's pace: one steady pace (James: "consistent instead of accelerating (or make
        # it an option better yet)"), or speeding up the longer it's held
        "held_pace": "steady",
        "games": False,  # Games in the menu (Steam): off until he turns it on in Settings
        "pad_remote": True,
        "spoken_replies": False,  # the voice reply said out loud too (needs MEH_TTS_URL)  # a game controller works as the remote in MEH. and wakes the TV
        # the TV off after this long with nothing playing (0: never), and dimmed from this time
        # while something plays ("off": never): mehd/tv/auto.py
        "tv_sleep_minutes": 60,
        "night_dim": "00:00",
        "tv_picture_presets": None,  # {"night": {"backlight": 0}, ...}; None = mehd.tv.picture.PRESETS
        "match_autofix": False,  # Match check fixes the clear cases itself (off: it only reports; James's call)  # "off", "button" (Skip shows up), "auto" (sponsors skip themselves)  # "all" (Everything), "latest" (Latest season), "future" (Just new episodes)
    }

    def __init__(self, state_dir: Path):
        self.store = StateStore(state_dir, "settings.json")

    def all(self) -> dict[str, Any]:
        return {k: self.store.get(k, v) for k, v in self.DEFAULTS.items()}

    def get(self, key: str) -> Any:
        return self.store.get(key, self.DEFAULTS[key])

    def update(self, **values: Any) -> None:
        unknown = set(values) - set(self.DEFAULTS)
        if unknown:
            raise KeyError(", ".join(sorted(unknown)))
        self.store.update(**values)
