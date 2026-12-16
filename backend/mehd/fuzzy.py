"""Typos in a search: "spacdball" is Spaceballs. When Plex finds nothing for what was typed, the
closest title MEH. knows (the Plex library, and what Radarr and Sonarr have) is searched instead."""

from collections.abc import Iterable
from difflib import SequenceMatcher

from .voice.resolve import norm

MIN_LETTERS = 4  # "spa" could be anything
CLOSE = 0.75


def score(typed: str, title: str) -> float:
    """How close what was typed (normalized) is to a title: as a whole, or to as much of the title
    as has been typed so far (a search runs on every letter)."""
    t = norm(title)
    if not t:
        return 0.0
    whole = SequenceMatcher(None, typed, t).ratio()
    start = SequenceMatcher(None, typed, t[: len(typed) + 1]).ratio() if len(t) > len(typed) + 1 else 0.0
    return max(whole, start)


def closest(typed: str, titles: Iterable[str]) -> str | None:
    """The title this was probably meant to be, or None (too short, nothing close, or exact)."""
    q = norm(typed)
    if len(q.replace(" ", "")) < MIN_LETTERS:
        return None
    best, best_s = None, 0.0
    for title in titles:
        s = score(q, title)
        if s > best_s:
            best, best_s = title, s
    if best is None or best_s < CLOSE or norm(best) == q:
        return None
    return best
