"""Is this copy worth replacing? Cinema copies (cams, telesyncs...) and SD files, for the title page's
Upgrade button. James, 2026-12-19: "detects cams and telesyncs and just low quality videos and puts
a button to upgrade them in the individual title screens".

Two witnesses, each trusted for what it knows:
- Radarr's parse of the release (its quality "source"): a cam renamed to "Dune Part Two (2024).mp4"
  is still a telesync to Radarr. Its resolution is not trusted: it calls some 2160p WEB files
  "Bluray-576p" (found in James's library, 2026-12-19).
- Plex's look at the file itself: the real resolution, and the file name's release words.
- The calendar: a file Radarr got before the movie was out at home can't be the WEB or BluRay copy
  its name says (Superman (2025), "Superman.2025.1080p.BluRay-LAMA", grabbed the day after it hit
  cinemas: James, 2026-12-19, "pretty sure it's a telesync").
"""

import datetime as dt
import re
from pathlib import PurePath
from typing import Any

# Radarr's quality sources for copies made in or near a cinema; DVDSCR is source "dvd", so by name
ARR_SOURCES = {"cam": "Cam", "telesync": "Telesync", "telecine": "Telecine", "workprint": "Workprint"}
ARR_NAMES = {"DVDSCR": "Screener", "REGIONAL": "Screener"}

# The same, as release words in a file name. Only after the year (or S01E02): "Cam (2018)" is a film.
WORDS = [
    ("Cam", re.compile(r"^(?:hd)?cam(?:rip)?$|^hqcam$")),
    ("Telesync", re.compile(r"^(?:hd)?ts$|^telesync$|^hdts$|^pdvd$|^predvd(?:rip)?$")),
    ("Telecine", re.compile(r"^(?:hd)?tc$|^telecine$")),
    ("Workprint", re.compile(r"^workprint$")),
    ("Screener", re.compile(r"^(?:dvd|bd|web)?scr(?:eener)?$")),
]
EARLY_BY = dt.timedelta(days=7)  # a WEB copy a few days ahead of the home release can be real
CINEMA_RUN = dt.timedelta(days=180)  # got later than this after the cinema release: a later download, not a leak
MARK = re.compile(r"^(?:19|20)\d\d$|^s\d{1,2}e\d{1,3}$", re.I)
SD = {"SD", "480p", "576p"}


def from_name(file: str | None) -> str | None:
    """The cinema-copy word in a release name, if any: "Thunderbolts.2025.1080p.HDTS.x264" → Telesync."""
    if not file:
        return None
    words = [w for w in re.split(r"[\s._\-\[\]()]+", PurePath(file).stem.lower()) if w]
    at = next((i for i, w in enumerate(words) if MARK.match(w)), None)
    for w in words[at + 1:] if at is not None else words:
        for label, pat in WORDS:
            if pat.match(w):
                return label
    return None


def from_arr(quality: dict[str, Any] | None) -> str | None:
    """Radarr's movieFile.quality.quality: its cinema-copy label, if it is one."""
    q = quality or {}
    return ARR_SOURCES.get(str(q.get("source") or "").lower()) or ARR_NAMES.get(str(q.get("name") or "").upper())


def _when(s: Any) -> dt.datetime | None:
    try:
        return dt.datetime.fromisoformat(str(s).replace("Z", "+00:00")) if s else None
    except ValueError:
        return None


def too_early(movie: dict[str, Any] | None) -> bool:
    """Radarr's movie: its file came in while the film was only in cinemas, well before its digital
    or disc release, whatever the release name claims. A film long out of cinemas when the file came
    is a later download (Radarr's home dates can be a recent re-release), so it doesn't count."""
    m = movie or {}
    added = _when((m.get("movieFile") or {}).get("dateAdded"))
    cinema = _when(m.get("inCinemas"))
    home = [d for d in (_when(m.get("digitalRelease")), _when(m.get("physicalRelease"))) if d]
    if not added or not cinema or not home or added > cinema + CINEMA_RUN:
        return False
    return added < min(home) - EARLY_BY


def assess(media: dict[str, Any] | None, arr_quality: dict[str, Any] | None = None,
           early: bool = False) -> dict[str, Any] | None:
    """What's wrong with this copy, worst first: {"kind": "cinema", "label": "Telesync"} (or
    "Pre-release", `early`: too_early) or {"kind": "sd", "label": "480p"}; None for a good one."""
    m = media or {}
    if label := from_arr(arr_quality) or from_name(m.get("file")) or ("Pre-release" if early else None):
        return {"kind": "cinema", "label": label}
    if m.get("resolution") in SD:
        return {"kind": "sd", "label": m["resolution"]}
    return None
