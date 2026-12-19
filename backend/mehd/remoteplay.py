"""Games on his other PCs, streamed with Steam Remote Play (James, 2026-12-18: "I need the games
screen to show games available to stream from other PCs on my network").

- What each PC has installed: Steam on this box keeps it in config/remoteclients.vdf
  (RemoteClientCache: per PC, its Steam client id, hostname and installed app ids; Steam
  refreshes it while it runs here, so it can be a day old).
- Which PCs are up right now: Steam's own LAN discovery. A broadcast to UDP 27036 that every
  running Steam answers with its client id, hostname and whether a game is running there
  (steammessages_remoteclient_discovery.proto; checked against lostandfound 2026-12-18). It
  needs nothing from the other PC but Steam running with Remote Play on.
- Names: the Steam store's appdetails (Proton, the Linux runtimes and the redistributables
  aren't in it, so they drop out), kept in the state dir.

Starting one is steam://rungameid/<appid> like a local game: with the game installed only on
the other PC, Steam streams it from there.
"""

import asyncio
import json
import logging
import random
import socket
import struct
import time
from pathlib import Path
from typing import Any

import httpx

from . import steamlib

log = logging.getLogger(__name__)

PORT = 27036
SIGNATURE = b"\xff\xff\xff\xff\x21\x4c\x5f\xa0"
DISCOVERY, STATUS = 0, 1  # ERemoteClientBroadcastMsg
# CMsgRemoteClientBroadcastHeader: client_id 1, msg_type 2, instance_id 3
# CMsgRemoteClientBroadcastStatus: hostname 4, games_running 14
HOSTNAME, GAMES_RUNNING = 4, 14
STORE = "https://store.steampowered.com/api/appdetails?appids={appid}&filters=basic"
RECHECK_S = 7 * 86400  # a store "no" (a tool, or a hiccup) is asked again after a week


# ---- what each PC has --------------------------------------------------------------------------

def cache(root: Path) -> list[dict[str, Any]]:
    """Steam's list of his other PCs and their installed apps, as this box's Steam last heard it."""
    try:
        data = steamlib.parse_vdf((root / "config/remoteclients.vdf").read_text(errors="replace"))
    except OSError:
        return []
    out = []
    for cid, c in (steamlib._get(data, "RemoteClientCache") or {}).items():
        if not isinstance(c, dict):
            continue
        apps = steamlib._get(c, "apps") or {}
        ids = [steamlib._int(v) for v in apps.values()] if isinstance(apps, dict) else []
        out.append({"id": cid, "hostname": steamlib._get(c, "hostname") or "another PC",
                    "updated": steamlib._int(steamlib._get(c, "lastupdated")),
                    "apps": [a for a in ids if a and a not in steamlib.TOOL_IDS]})
    return out


# ---- which PCs are up (Steam's LAN discovery) --------------------------------------------------

def _varint(n: int) -> bytes:
    out = bytearray()
    while True:
        b, n = n & 0x7F, n >> 7
        out.append(b | (0x80 if n else 0))
        if not n:
            return bytes(out)


def _read_varint(buf: bytes, i: int) -> tuple[int, int]:
    v = shift = 0
    while True:
        b = buf[i]
        i += 1
        v |= (b & 0x7F) << shift
        shift += 7
        if not b & 0x80:
            return v, i


def fields(buf: bytes) -> dict[int, list[Any]]:
    """A protobuf message's fields by number (varints as ints, the rest as bytes)."""
    out: dict[int, list[Any]] = {}
    i = 0
    while i < len(buf):
        key, i = _read_varint(buf, i)
        num, wire = key >> 3, key & 7
        if wire == 0:
            v, i = _read_varint(buf, i)
        elif wire == 2:
            n, i = _read_varint(buf, i)
            v, i = buf[i:i + n], i + n
        elif wire == 1:
            v, i = buf[i:i + 8], i + 8
        elif wire == 5:
            v, i = buf[i:i + 4], i + 4
        else:
            raise ValueError(f"protobuf wire type {wire}")
        out.setdefault(num, []).append(v)
    return out


def packet(header: bytes, body: bytes) -> bytes:
    return SIGNATURE + struct.pack("<I", len(header)) + header + struct.pack("<I", len(body)) + body


def discovery_packet(me: int, seq: int = 1) -> bytes:
    header = _varint(1 << 3) + _varint(me) + _varint(2 << 3) + _varint(DISCOVERY) + _varint(3 << 3) + _varint(me)
    return packet(header, _varint(1 << 3) + _varint(seq))


def read_packet(data: bytes) -> tuple[dict[int, list[Any]], dict[int, list[Any]]] | None:
    try:
        if not data.startswith(SIGNATURE):
            return None
        hl = struct.unpack_from("<I", data, 8)[0]
        header = data[12:12 + hl]
        bl = struct.unpack_from("<I", data, 12 + hl)[0]
        body = data[16 + hl:16 + hl + bl]
        if len(header) != hl or len(body) != bl:
            return None
        return fields(header), fields(body)
    except (struct.error, IndexError, ValueError):
        return None


def discover(wait: float = 0.6, addr: str = "255.255.255.255", port: int = PORT,
             expect: set[str] | None = None) -> dict[str, dict[str, Any]]:
    """Every Steam on the LAN that answers: {client id: {hostname, ip, busy}}. Done early once all
    of `expect` have answered."""
    me = random.getrandbits(63)
    found: dict[str, dict[str, Any]] = {}
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
        s.setsockopt(socket.SOL_SOCKET, socket.SO_BROADCAST, 1)
        s.bind(("", 0))
        try:
            s.sendto(discovery_packet(me), (addr, port))
        except OSError as e:
            log.info("remote play discovery: %s", e)
            return found
        end = time.monotonic() + wait
        while (left := end - time.monotonic()) > 0:
            s.settimeout(left)
            try:
                data, (ip, _) = s.recvfrom(4096)
            except (TimeoutError, socket.timeout):
                break
            got = read_packet(data)
            if not got:
                continue
            header, body = got
            if header.get(2, [None])[0] != STATUS or not header.get(1):
                continue
            name = body.get(HOSTNAME, [b""])[0]
            found[str(header[1][0])] = {"hostname": name.decode(errors="replace") if isinstance(name, bytes) else "",
                                        "ip": ip, "busy": bool(body.get(GAMES_RUNNING, [0])[0])}
            if expect and expect <= found.keys():
                break
    return found


# ---- names --------------------------------------------------------------------------------------

class Names:
    """Game names from the Steam store, kept: {appid: {"name": str | None, "at": time}}."""

    def __init__(self, path: Path):
        self.path = path
        self._data: dict[str, dict[str, Any]] | None = None
        self._lock = asyncio.Lock()

    def _load(self) -> dict[str, dict[str, Any]]:
        if self._data is None:
            try:
                self._data = json.loads(self.path.read_text())
            except (OSError, ValueError):
                self._data = {}
        return self._data

    async def get(self, http: httpx.AsyncClient, appids: list[int]) -> dict[int, str]:
        """The games among appids, by name (tools and unknowns left out)."""
        async with self._lock:
            data = self._load()
            now = time.time()
            ask = [a for a in appids if str(a) not in data
                   or (data[str(a)]["name"] is None and now - data[str(a)]["at"] > RECHECK_S)]
            if ask:
                got = await asyncio.gather(*(self._ask(http, a) for a in ask))
                for a, name in zip(ask, got, strict=True):
                    if name is not False:  # False: the store didn't answer, ask next time
                        data[str(a)] = {"name": name, "at": now}
                self.path.parent.mkdir(parents=True, exist_ok=True)
                self.path.write_text(json.dumps(data))
            return {a: data[str(a)]["name"] for a in appids if (data.get(str(a)) or {}).get("name")}

    async def _ask(self, http: httpx.AsyncClient, appid: int) -> str | None | bool:
        try:
            r = await http.get(STORE.format(appid=appid), timeout=6)
            r.raise_for_status()
            d = r.json().get(str(appid)) or {}
        except (httpx.HTTPError, ValueError) as e:
            log.info("steam store: no answer for %s: %s", appid, e)
            return False
        data = d.get("data") or {}
        return data.get("name") if d.get("success") and data.get("type") == "game" else None


# ---- the Games page's rows ----------------------------------------------------------------------

def item(appid: int, name: str, host: str, online: bool, last: int = 0, now: float | None = None) -> dict[str, Any]:
    """A game on another PC as one of MEH.'s cards."""
    art = f"/api/steam/art/{appid}"
    sub = f"Stream from {host}" if online else f"{host} is off"
    if online and last:
        sub += f" · {steamlib.played_text(last, now)}"
    return {
        "source": "steam", "id": f"steam:{appid}", "type": "game", "title": name, "subtitle": sub, "summary": "",
        "year": None, "poster": f"{art}/portrait", "still": f"{art}/header", "backdrop": f"{art}/hero",
        "duration_ms": 0, "view_offset_ms": 0, "progress": 0, "watched": False,
        "host": host, "online": online,
    }


async def hosts(root: Path, http: httpx.AsyncClient, names: Names, local: set[int],
                discover_fn: Any = None) -> list[dict[str, Any]]:
    """His other PCs with their games not installed here, played last first: the ones up first."""
    pcs = await asyncio.to_thread(cache, root)
    if not pcs:
        return []
    expect = {pc["id"] for pc in pcs}
    up, last = await asyncio.gather(asyncio.to_thread(discover_fn or discover, expect=expect),
                                    asyncio.to_thread(steamlib.last_played, root))
    out = []
    for pc in pcs:
        apps = [a for a in pc["apps"] if a not in local]
        named = await names.get(http, apps) if apps else {}
        seen = up.get(pc["id"])
        host = (seen or {}).get("hostname") or pc["hostname"]
        games = sorted(named, key=lambda a: (-last.get(a, 0), named[a].lower()))
        out.append({"id": pc["id"], "hostname": host, "online": seen is not None, "busy": bool(seen and seen["busy"]),
                    "items": [item(a, named[a], host, seen is not None, last.get(a, 0)) for a in games]})
    out.sort(key=lambda h: (not h["online"], h["hostname"].lower()))
    return [h for h in out if h["items"]]
