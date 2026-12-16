"""Audio and subtitle tracks: matching mpv's track list to Plex's streams, and the default picks.

Subtitles default ON. James reads them even when he can hear fine, so MEH. never starts a
video without subtitles when the file has any. The pick order:

1. The subtitle Plex has selected for this file (Plex remembers choices across all its apps),
   unless it is forced-only and a full track in a preferred language exists.
2. A full (not forced) track in a preferred language.
3. A forced track in a preferred language.
4. Any full track, then any track at all.
"""

from typing import Any

# ISO 639-2 (what MKV files carry) to 639-1 (what people type), for the languages likely here.
ISO3_TO_1 = {
    "eng": "en", "spa": "es", "fre": "fr", "fra": "fr", "ger": "de", "deu": "de", "ita": "it",
    "por": "pt", "jpn": "ja", "kor": "ko", "chi": "zh", "zho": "zh", "rus": "ru", "dut": "nl",
    "nld": "nl", "swe": "sv", "nor": "no", "dan": "da", "fin": "fi", "pol": "pl", "hin": "hi",
}

DEFAULT_SUB_LANGS = ("en",)


def lang2(code: str | None) -> str | None:
    if not code:
        return None
    c = code.lower().split("-")[0]
    return ISO3_TO_1.get(c, c)


def _match_plex(track: dict[str, Any], streams: list[dict[str, Any]], kind: str) -> dict[str, Any] | None:
    """The Plex stream behind an mpv track: by container index, or by sidecar URL for external subs."""
    for s in streams:
        if s["kind"] != kind:
            continue
        if track.get("external"):
            if s.get("key") and s["key"] in (track.get("external-filename") or ""):
                return s
        elif s.get("index") is not None and track.get("ff-index") == s["index"]:
            return s
    return None


def describe(track: dict[str, Any], plex: dict[str, Any] | None) -> str:
    if plex:
        return plex["label"]
    parts = [track.get("title") or track.get("lang") or f"Track {track.get('id')}"]
    if track.get("codec"):
        parts.append(str(track["codec"]).upper())
    if track.get("forced"):
        parts.append("Forced")
    if track.get("external"):
        parts.append("External")
    return " · ".join(parts)


def merge(track_list: list[dict[str, Any]], streams: list[dict[str, Any]]) -> dict[str, list[dict[str, Any]]]:
    """mpv's track-list (what can play) labelled with Plex's stream info (how people name it)."""
    out: dict[str, list[dict[str, Any]]] = {"audio": [], "subtitle": []}
    for t in track_list:
        kind = {"audio": "audio", "sub": "subtitle"}.get(t.get("type", ""))
        if not kind:
            continue
        plex = _match_plex(t, streams, kind)
        out[kind].append({
            "id": t["id"],
            "label": describe(t, plex),
            "language": lang2((plex or {}).get("language_code") or t.get("lang")),
            "forced": bool(t.get("forced") or (plex or {}).get("forced")),
            "external": bool(t.get("external")),
            "selected": bool(t.get("selected")),
            "plex_id": plex["id"] if plex else None,
        })
    return out


def pick_subtitle(subs: list[dict[str, Any]], prefer: tuple[str, ...] = DEFAULT_SUB_LANGS,
                  plex_selected: int | None = None) -> dict[str, Any] | None:
    """The subtitle to show by default (see the module docstring). None only if there are none."""
    if not subs:
        return None
    preferred = {lang2(p) for p in prefer}
    full_pref = [s for s in subs if not s["forced"] and s["language"] in preferred]
    if plex_selected is not None:
        chosen = next((s for s in subs if s["plex_id"] == plex_selected), None)
        if chosen and not (chosen["forced"] and full_pref):
            return chosen
    forced_pref = [s for s in subs if s["forced"] and s["language"] in preferred]
    full_any = [s for s in subs if not s["forced"]]
    for group in (full_pref, forced_pref, full_any, subs):
        if group:
            return group[0]
    return None


def pick_audio(audio: list[dict[str, Any]], plex_selected: int | None = None) -> dict[str, Any] | None:
    """Plex's remembered audio choice, if mpv has it; otherwise leave mpv's default alone."""
    if plex_selected is None:
        return None
    return next((a for a in audio if a["plex_id"] == plex_selected), None)
