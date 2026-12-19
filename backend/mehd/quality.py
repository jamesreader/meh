"""Is this copy worth replacing? Cinema copies (cams, telesyncs...) and SD files, for the title page's
Upgrade button. James, 2026-12-19: "detects cams and telesyncs and just low quality videos and puts
a button to upgrade them in the individual title screens".

Two witnesses, each trusted for what it knows:
- Radarr's parse of the release (its quality "source"): a cam renamed to "Dune Part Two (2024).mp4"
  is still a telesync to Radarr. Its resolution is not trusted: it calls some 2160p WEB files
  "Bluray-576p" (found in James's library, 2026-12-19).
- Plex's look at the file itself: the real resolution, and the file name's release words.
"""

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


def assess(media: dict[str, Any] | None, arr_quality: dict[str, Any] | None = None) -> dict[str, Any] | None:
    """What's wrong with this copy, worst first: {"kind": "cinema", "label": "Telesync"} or
    {"kind": "sd", "label": "480p"}; None for a good one (or nothing to judge)."""
    m = media or {}
    if label := from_arr(arr_quality) or from_name(m.get("file")):
        return {"kind": "cinema", "label": label}
    if m.get("resolution") in SD:
        return {"kind": "sd", "label": m["resolution"]}
    return None
