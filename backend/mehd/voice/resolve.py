"""Which title in the library a spoken name means. Speech-to-text gets the words mostly right and
the spelling often not ("doon part 3"), so names are compared loosely: accents, punctuation, a
leading "the", number words and Roman numerals don't count."""

import re
import unicodedata
from difflib import SequenceMatcher
from typing import Any

WORDS = {"one": "1", "two": "2", "three": "3", "four": "4", "five": "5", "six": "6", "seven": "7", "eight": "8",
         "nine": "9", "ten": "10", "eleven": "11", "twelve": "12", "first": "1", "second": "2", "third": "3",
         "ii": "2", "iii": "3", "iv": "4", "vi": "6", "vii": "7", "viii": "8", "and": "", "the": "", "a": "", "of": ""}

ACCEPT = 0.86
CLOSE = 0.78  # accepted too when nothing else in the library is anywhere near ("doon part 2")


def norm(title: str) -> str:
    t = unicodedata.normalize("NFKD", title).encode("ascii", "ignore").decode().lower().replace("&", " and ")
    t = re.sub(r"[^a-z0-9]+", " ", t)
    t = re.sub(r"(?<=[a-z])(?=\d)|(?<=\d)(?=[a-z])", " ", t)  # "Alien³" is "alien 3"
    return " ".join(w for w in (WORDS.get(w, w) for w in t.split()) if w)


def score(spoken: str, title: str) -> float:
    """How surely `spoken` names `title`. A library title's trailing note ("The Office (US)",
    "Animal Kingdom (2016)") needn't be said."""
    bare = re.sub(r"\s*\([^)]*\)\s*$", "", title)
    if bare != title and bare:
        return max(_score(spoken, title), _score(spoken, bare))
    return _score(spoken, title)


def _score(spoken: str, title: str) -> float:
    a, b = norm(spoken), norm(title)
    if not a or not b:
        return 0.0
    if a == b:
        return 1.0
    # a sequel's number is the whole point: "Dune Part 3" is never "Dune: Part Two"
    na, nb = {w for w in a.split() if w.isdigit()}, {w for w in b.split() if w.isdigit()}
    if na and nb and na != nb:
        return 0.0
    ratio = SequenceMatcher(None, a, b).ratio()
    if na != nb or min(len(a), len(b)) <= 6:  # short names: one letter is a different film ("Alien", "Aliens")
        ratio *= 0.85
    return ratio  # a number on one side only: probably another film


def best_title(titles: list[dict[str, Any]], name: str, year: int | None = None, kind: str | None = None) -> dict[str, Any] | None:
    """The library title that is this name, or None if nothing is close enough. Among equals
    (Dune 1984 and Dune 2021): the year said, else the newest."""
    if not name:
        return None
    scored = []
    for t in titles:
        s = score(name, t["title"])
        if s < CLOSE:
            continue
        if kind and t["kind"] != kind:
            s -= 0.05
        if year and t.get("year"):
            s += 0.03 if abs(int(t["year"]) - year) <= 1 else -0.03
        scored.append((s, t.get("year") or 0, t))
    if not scored:
        return None
    scored.sort(key=lambda x: (x[0], x[1]), reverse=True)
    top, best = scored[0][0], scored[0][2]
    if top >= ACCEPT:
        return best
    # close only: the same word shapes ("doon part 2" / "Dune: Part Two"), and nothing else near
    # ("severence" is not "Deliverance")
    if initials(name) == initials(best["title"]) and (len(scored) == 1 or scored[1][0] < top - 0.08):
        return best
    return None


def initials(title: str) -> str:
    return "".join(w[0] for w in norm(title).split())


def sounds_like(titles: list[dict[str, Any]], words: str, n: int = 8) -> list[dict[str, Any]]:
    """The library titles closest to these words, best first: hints for the LLM, so it fixes a
    mishearing toward what's actually here ("the bare" -> The Bear, not Barefoot)."""
    w = norm(words)
    if not w:
        return []
    scored = sorted(((SequenceMatcher(None, w, norm(t["title"])).ratio(), t) for t in titles), key=lambda x: x[0], reverse=True)
    return [t for s, t in scored[:n] if s >= 0.45]


def up_next(episodes: list[dict[str, Any]], season: int | None = None, episode: int | None = None) -> dict[str, Any] | None:
    """The episode to play: the one asked for; else one in progress; else the one after the last
    watched; else the first. Episodes as Plex's allLeaves lists them (in order)."""
    if not episodes:
        return None
    if season is not None:
        in_season = [e for e in episodes if e.get("parentIndex") == season]
        if episode is not None:
            return next((e for e in in_season if e.get("index") == episode), None)
        return next((e for e in in_season if not e.get("viewCount")), in_season[0] if in_season else None)
    going = [e for e in episodes if e.get("viewOffset")]
    if going:
        return max(going, key=lambda e: e.get("lastViewedAt") or 0)
    watched = [i for i, e in enumerate(episodes) if e.get("viewCount")]
    if watched and watched[-1] + 1 < len(episodes):
        return episodes[watched[-1] + 1]
    return episodes[0]
