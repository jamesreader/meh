"""Steam's installed games, read from Steam's own files (James, 2026-12-16: "Library and store stay in
steam, but I did like the idea of direct launching an installed game from MEH.").

What's installed comes from each library's appmanifest_<appid>.acf; when he last played it, from
the manifest or his localconfig.vdf. Art is Steam's own: its library cache on the box, else
Steam's CDN. Steam's tools (Proton, the Linux runtimes, the redistributables) aren't games.
"""

import re
import time
from datetime import datetime
from pathlib import Path
from typing import Any

ROOTS = (
    Path.home() / ".var/app/com.valvesoftware.Steam/.local/share/Steam",  # Flathub's Steam
    Path.home() / ".local/share/Steam",
    Path.home() / ".steam/steam",
)
TOOL_IDS = {228980}  # Steamworks Common Redistributables
NOT_GAMES = re.compile(r"^(Proton|Steam Linux Runtime|Steamworks Common|SteamVR)", re.I)
FULLY_INSTALLED = 4  # StateFlags bit

# kind: the file Steam names it, in its library cache and on its CDN
ART = {"portrait": "library_600x900.jpg", "header": "header.jpg", "hero": "library_hero.jpg", "logo": "logo.png"}
CDN = (
    "https://shared.steamstatic.com/store_item_assets/steam/apps/{appid}/{file}",
    "https://cdn.cloudflare.steamstatic.com/steam/apps/{appid}/{file}",
)

_TOKEN = re.compile(r'"((?:[^"\\]|\\.)*)"|([{}])')


def parse_vdf(text: str) -> dict[str, Any]:
    """Valve's KeyValues text: "key" "value" pairs and "key" { ... } blocks."""
    root: dict[str, Any] = {}
    stack = [root]
    key: str | None = None
    for m in _TOKEN.finditer(text):
        word, brace = m.group(1), m.group(2)
        if brace == "{":
            block: dict[str, Any] = {}
            stack[-1][key or ""] = block
            stack.append(block)
            key = None
        elif brace == "}":
            if len(stack) > 1:
                stack.pop()
            key = None
        elif key is None:
            key = re.sub(r"\\(.)", r"\1", word)
        else:
            stack[-1][key] = re.sub(r"\\(.)", r"\1", word)
            key = None
    return root


def _get(d: Any, *keys: str) -> Any:
    """d[k1][k2]..., Steam's keys in any case ("apps" and "Apps" both turn up)."""
    for k in keys:
        if not isinstance(d, dict):
            return None
        d = next((v for kk, v in d.items() if kk.lower() == k.lower()), None)
    return d


def _int(v: Any) -> int:
    try:
        return int(v)
    except (TypeError, ValueError):
        return 0


def find_root() -> Path | None:
    for r in ROOTS:
        if (r / "steamapps").is_dir():
            return r.resolve()
    return None


def signed_in(root: Path) -> bool:
    try:
        return bool(_get(parse_vdf((root / "config/loginusers.vdf").read_text(errors="replace")), "users"))
    except OSError:
        return False


def library_dirs(root: Path) -> list[Path]:
    dirs = [(root / "steamapps").resolve()]
    try:
        vdf = parse_vdf((root / "steamapps/libraryfolders.vdf").read_text(errors="replace"))
    except OSError:
        return dirs
    for v in (_get(vdf, "libraryfolders") or {}).values():
        if isinstance(v, dict) and v.get("path"):
            d = (Path(v["path"]) / "steamapps").resolve()
            if d.is_dir() and d not in dirs:
                dirs.append(d)
    return dirs


def last_played(root: Path) -> dict[int, int]:
    out: dict[int, int] = {}
    for cfg in (root / "userdata").glob("*/config/localconfig.vdf"):
        try:
            vdf = parse_vdf(cfg.read_text(errors="replace"))
        except OSError:
            continue
        for k, v in (_get(vdf, "UserLocalConfigStore", "Software", "Valve", "Steam", "apps") or {}).items():
            if k.isdigit() and isinstance(v, dict):
                out[int(k)] = max(out.get(int(k), 0), _int(_get(v, "LastPlayed")))
    return out


def games(root: Path | None = None) -> list[dict[str, Any]]:
    """Installed (or installing) games, the one played last first."""
    root = root or find_root()
    if not root:
        return []
    played = last_played(root)
    out: dict[int, dict[str, Any]] = {}
    for d in library_dirs(root):
        for m in sorted(d.glob("appmanifest_*.acf")):
            try:
                st = _get(parse_vdf(m.read_text(errors="replace")), "AppState")
            except OSError:
                continue
            appid = _int(_get(st, "appid"))
            name = (_get(st, "name") or "").strip()
            if not appid or appid in out or appid in TOOL_IDS or not name or NOT_GAMES.match(name):
                continue
            flags = _int(_get(st, "StateFlags"))
            want, got = _int(_get(st, "BytesToDownload")), _int(_get(st, "BytesDownloaded"))
            out[appid] = {
                "appid": appid,
                "name": name,
                "ready": bool(flags & FULLY_INSTALLED),
                "progress": round(got / want, 3) if 0 < want and got < want and flags != FULLY_INSTALLED else None,
                "size": _int(_get(st, "SizeOnDisk")),
                "last_played": max(played.get(appid, 0), _int(_get(st, "LastPlayed"))),
            }
    return sorted(out.values(), key=lambda g: (-g["last_played"], g["name"].lower()))


def played_text(ts: int, now: float | None = None) -> str:
    if not ts:
        return "Not played yet"
    today = datetime.fromtimestamp(now or time.time()).date()
    day = datetime.fromtimestamp(ts).date()
    days = (today - day).days
    if days <= 0:
        return "Played today"
    if days == 1:
        return "Played yesterday"
    if days < 14:
        return f"Played {days} days ago"
    return f"Played in {day:%B}" if day.year == today.year else f"Played {day:%b %Y}"


def plain_name(name: str) -> str:
    """A store name without its ™ and ® ("Street Fighter™ 6" is "Street Fighter 6" on a TV)."""
    return " ".join(name.replace("™", " ").replace("®", " ").split())


def card(appid: int, name: str, subtitle: str, progress: float = 0, **extra: Any) -> dict[str, Any]:
    """A game as one of MEH.'s cards, installed here or on another PC (remoteplay)."""
    art = f"/api/steam/art/{appid}"
    return {
        "source": "steam", "id": f"steam:{appid}", "type": "game", "title": plain_name(name), "subtitle": subtitle,
        "summary": "", "year": None, "poster": f"{art}/portrait", "still": f"{art}/header", "backdrop": f"{art}/hero",
        "duration_ms": 0, "view_offset_ms": 0, "progress": progress, "watched": False, **extra,
    }


def item(g: dict[str, Any], now: float | None = None) -> dict[str, Any]:
    """A game as one of MEH.'s cards (a download in progress shows as the card's bar)."""
    a = g["appid"]
    if g["progress"] is not None:
        sub = f"Downloading · {round(g['progress'] * 100)}%"
    elif not g["ready"]:
        sub = "Not ready yet"
    else:
        sub = played_text(g["last_played"], now)
    if g["size"] >= 1e9:
        sub += f" · {g['size'] / 1e9:.0f} GB"
    return card(a, g["name"], sub, progress=g["progress"] or 0)


def local_art(root: Path, appid: int, kind: str) -> Path | None:
    """Steam's library cache: <appid>/<file>, <appid>/<hash>/<file> (newer Steam) or <appid>_<file>."""
    file = ART[kind]
    stem = file.rsplit(".", 1)[0]
    base = root / "appcache/librarycache"
    for pat in (f"{appid}/{stem}.*", f"{appid}/*/{stem}.*", f"{appid}_{stem}.*"):
        for p in sorted(base.glob(pat)):
            if p.suffix.lower() in (".jpg", ".jpeg", ".png", ".webp") and p.is_file() and p.stat().st_size:
                return p
    return None
