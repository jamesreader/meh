"""Hand-picked YouTube lists, each a row on Home and on YouTube's tab (James, 2026-12-19: "a
curated list of videos ... Put it on the homepage, and on the youtube page").

They live on the box, not in the repo: ~/.config/meh/youtube-lists.json, read again whenever it
changes. Titles, channels and lengths are kept in the file, so the rows come up at once, with no
call to YouTube and nothing to go stale but the view counts nobody needs for a fireplace.

    {"lists": [{"id": "cozy", "title": "Cozy fireplaces", "show": ["home", "youtube"],
                "videos": [{"id": "PyME9McPhzI", "title": "...", "channel": "...",
                            "channel_id": "UC...", "duration": 42897}]}]}

`show` says where the row goes (both when it's left out). `season`, ["11-15", "01-06"] (month-day,
first and last day, across New Year too), shows it only then: a Christmas row for the holidays
(James, 2026-12-19: "a seasonal Christmas specific home row").

Stars (James, 2026-12-19: "add a star ... and have them bumped up to the front of the row so Kara
can find her favorites easily"): the player's Star button on a video from these lists. Starred
videos lead their row, the latest starred first, with a star on the card. They're kept apart from
the lists, in MEH.'s state (youtube-stars.json), so rewriting a list keeps them.
"""

import datetime as dt
import json
import logging
import random
import re
from pathlib import Path
from typing import Any

from .client import still

log = logging.getLogger(__name__)

FILE = Path.home() / ".config" / "meh" / "youtube-lists.json"
PLACES = ("home", "youtube")
VIDEO_ID = re.compile(r"[A-Za-z0-9_-]{11}")


def item(v: dict[str, Any]) -> dict[str, Any]:
    """A list's video as a MEH. item (the shape of client.normalize_video)."""
    vid = str(v["id"])
    pic = still(vid)
    channel = str(v.get("channel") or "")
    secs = v.get("duration") if isinstance(v.get("duration"), (int, float)) else None
    return {
        "source": "youtube", "id": vid, "type": "video", "title": str(v.get("title") or ""),
        "subtitle": channel,  # the card and the hero say how long it runs
        "summary": "", "poster": None, "still": pic, "backdrop": pic,
        "duration_ms": int(secs * 1000) if secs else 0, "view_offset_ms": 0, "progress": 0, "watched": False,
        "channel": channel, "channel_id": v.get("channel_id"), "verified": False, "timestamp": None,
    }


class Lists:
    def __init__(self, path: Path | None = None, stars: Path | None = None) -> None:
        self.path = path or FILE
        self._stamp: int | None = None
        self._lists: list[dict[str, Any]] = []
        self.stars_path = stars  # None: stars last as long as mehd runs (tests)
        self._stars: list[str] = self._read_stars()  # newest first

    # ---- stars --------------------------------------------------------------------------------

    def _read_stars(self) -> list[str]:
        if not self.stars_path:
            return []
        try:
            ids = json.loads(self.stars_path.read_text()).get("starred")
        except (OSError, ValueError, AttributeError):
            return []
        return [str(x) for x in ids if VIDEO_ID.fullmatch(str(x))] if isinstance(ids, list) else []

    def starred(self, vid: str) -> bool:
        return vid in self._stars

    def list_of(self, vid: str) -> dict[str, Any] | None:
        """The hand-picked list a video is in (the first, if it's in more than one)."""
        self._load()
        return next((x for x in self._lists if any(isinstance(v, dict) and v.get("id") == vid for v in x["videos"])), None)

    def star(self, vid: str, on: bool) -> None:
        self._stars = ([vid] if on else []) + [x for x in self._stars if x != vid]
        if self.stars_path:
            self.stars_path.parent.mkdir(parents=True, exist_ok=True)
            tmp = self.stars_path.with_suffix(".tmp")
            tmp.write_text(json.dumps({"starred": self._stars}))
            tmp.replace(self.stars_path)

    def _load(self) -> None:
        try:
            stamp = self.path.stat().st_mtime_ns
        except FileNotFoundError:
            self._stamp, self._lists = None, []
            return
        if stamp == self._stamp:
            return
        try:
            data = json.loads(self.path.read_text())
        except (OSError, ValueError) as e:
            log.warning("YouTube lists: couldn't read %s (%s); keeping what was there", self.path, e)
            return
        lists = data.get("lists") if isinstance(data, dict) else None
        self._lists = [x for x in lists or [] if isinstance(x, dict) and x.get("id") and isinstance(x.get("videos"), list)]
        self._stamp = stamp

    def pick(self, query: str | None = None, rand: random.Random | None = None) -> dict[str, Any] | None:
        """One video from the lists in season, at random, for "pick a rainstorm ambience video" (James,
        2026-12-19): those matching the most of what was asked (in their list's title or their own),
        all of them when nothing matches; starred ones come up three times as often."""
        seen: dict[str, tuple[str, dict[str, Any]]] = {}
        for row in self.rows("home") + self.rows("youtube"):
            for it in row["items"]:
                seen.setdefault(it["id"], (row["title"].lower(), it))
        if not seen:
            return None
        groups = mood_words(query)
        scored = [(sum(any(w in f"{where} {it['title'].lower()}" for w in g) for g in groups), it) for where, it in seen.values()]
        best = max(n for n, _ in scored)
        pool = [it for n, it in scored if n == best]
        weights = [3 if it.get("starred") else 1 for it in pool]
        return (rand or random).choices(pool, weights)[0]

    def rows(self, place: str, today: dt.date | None = None) -> list[dict[str, Any]]:
        """The lists that show in `place` (home or youtube) and are in season `today`, each as a
        row; a list with no playable videos is left out."""
        self._load()
        out = []
        for x in self._lists:
            show = x.get("show") if isinstance(x.get("show"), list) else PLACES
            if place not in show or not in_season(x.get("season"), today or dt.date.today()):
                continue
            items = [item(v) for v in x["videos"] if isinstance(v, dict) and VIDEO_ID.fullmatch(str(v.get("id", "")))]
            rank = {vid: i for i, vid in enumerate(self._stars)}
            for it in items:
                it["starred"] = it["id"] in rank
            # starred first, the latest starred leading; the rest as the list has them
            items.sort(key=lambda it: rank.get(it["id"], len(rank)))
            if items:
                out.append({"id": f"yt.list.{x['id']}", "title": str(x.get("title") or x["id"]), "items": items})
        return out


def in_season(season: Any, today: dt.date) -> bool:
    """A list's `season`, ["MM-DD", "MM-DD"] first and last day (wrapping past New Year): is
    `today` in it? No season, or one that doesn't parse: always."""
    try:
        first, last = (tuple(int(n) for n in str(d).split("-")) for d in season)
    except (TypeError, ValueError):
        return True
    day = (today.month, today.day)
    return first <= day <= last if first <= last else (day >= first or day <= last)


# What people say for a mood, and the words that mark it in list and video titles. A word said
# that isn't here, and isn't filler, is looked for as it is ("ocean", "cabin").
MOODS = {
    "rain": ("rain", "storm", "thunder"), "storm": ("storm", "thunder", "rain"), "thunder": ("thunder", "storm"),
    "snow": ("snow", "blizzard"), "blizzard": ("blizzard", "snow"), "winter": ("winter", "snow"),
    "jazz": ("jazz",), "music": ("music", "jazz", "piano"), "piano": ("piano",),
    "christmas": ("christmas", "xmas", "holiday", "yule"), "xmas": ("christmas", "xmas", "holiday", "yule"),
    "holiday": ("christmas", "xmas", "holiday", "yule"),
    "fire": ("fire",), "fireplace": ("fire",), "ocean": ("ocean", "sea", "beach", "wave"), "beach": ("beach", "ocean", "wave"),
    "coffee": ("coffee", "cafe"), "cafe": ("cafe", "coffee"),
}
FILLER = set("""a an the some any me us her him for of with and or to on in by video videos one ambience ambiance ambient
    random pick play put start find choose give get something anything kind sort cozy cosy nice good please kara's karas
    sound sounds noise background""".split())


def mood_words(query: str | None) -> list[tuple[str, ...]]:
    """"pick a rainstorm ambience video" -> [("rain", "storm", "thunder"), ("storm", "thunder", "rain")]: one
    group per thing asked for; a title matching any word of a group matches that group."""
    groups: list[tuple[str, ...]] = []
    for w in re.findall(r"[a-z']+", (query or "").lower()):
        if w in FILLER:
            continue
        found = [MOODS[k] for k in MOODS if k in w]  # "rainstorm", "thunderstorms", "snowy"
        groups += found or ([(w.rstrip("s"),)] if len(w) > 2 else [])
    return list(dict.fromkeys(groups))
