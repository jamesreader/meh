"""Hardening: what's working (the full health check), the last problems, and JSON logs.

`/api/health` stays the quick "is mehd up" the deploy waits on; `/api/health/full` checks each
part with a short timeout, in parallel, so Settings can say what's wrong in one look.
"""

import asyncio
import collections
import contextlib
import json
import logging
import os
import re
import resource
import shutil
import time
from typing import Any

import httpx

STARTED = time.time()
BUILD_FILE = __import__("pathlib").Path(__file__).resolve().parents[2] / "BUILD"  # ~/meh/BUILD: commit and build time


def build() -> str | None:
    try:
        return BUILD_FILE.read_text().split()[0]
    except (OSError, IndexError):
        return None
TIMEOUT_S = 3.0


class Problems(logging.Handler):
    """The last warnings and errors, newest first, for the health check (journald has them all)."""

    def __init__(self, keep: int = 50):
        super().__init__(level=logging.WARNING)
        self.items: collections.deque[dict[str, Any]] = collections.deque(maxlen=keep)

    def emit(self, record: logging.LogRecord) -> None:
        try:
            self.items.appendleft({"t": int(record.created), "level": record.levelname.lower(),
                                   "where": record.name, "what": record.getMessage()[:300]})
        except Exception:
            pass


PROBLEMS = Problems()

# what must never reach the journal: Plex's token, and Google's upload addresses (whoever has one can write to it)
SECRET = re.compile(r"((?:X-Plex-Token|upload_id|session_crd|access_token|refresh_token|client_secret|apikey)(?:=|%3D))[^&\s\"')]+", re.I)


class NoSecrets(logging.Filter):
    """On every handler: httpx logs each address it calls, with whatever is in it."""

    def filter(self, record: logging.LogRecord) -> bool:
        with contextlib.suppress(Exception):
            text = record.getMessage()
            if SECRET.search(text):
                record.msg, record.args = SECRET.sub(r"\1…", text), ()
            if record.exc_info and not record.exc_text:
                record.exc_text = SECRET.sub(r"\1…", logging.Formatter().formatException(record.exc_info))
        return True


class JsonLines(logging.Formatter):
    """MEH_LOG_FORMAT=json: one JSON object per line (time, level, logger, message, exception)."""

    def format(self, record: logging.LogRecord) -> str:
        out: dict[str, Any] = {"t": round(record.created, 3), "level": record.levelname.lower(),
                               "logger": record.name, "msg": record.getMessage()}
        if record.exc_info:
            out["exc"] = record.exc_text or self.formatException(record.exc_info)
        return json.dumps(out, ensure_ascii=False)


def setup_logging(fmt: str | None = None) -> None:
    handler = logging.StreamHandler()
    if (fmt or os.environ.get("MEH_LOG_FORMAT", "")).lower() == "json":
        handler.setFormatter(JsonLines())
    else:
        handler.setFormatter(logging.Formatter("%(levelname)s %(name)s: %(message)s"))
    root = logging.getLogger()
    root.handlers[:] = [handler, PROBLEMS]
    for h in root.handlers:
        h.filters[:] = [NoSecrets()]
    root.setLevel(logging.INFO)


async def _timed(name: str, check) -> tuple[str, dict[str, Any]]:
    t0 = time.monotonic()
    try:
        detail = await asyncio.wait_for(check(), TIMEOUT_S)
        out = {"ok": True, **(detail or {})}
    except Exception as e:
        out = {"ok": False, "error": (str(e) or type(e).__name__)[:200]}
    out["ms"] = round((time.monotonic() - t0) * 1000)
    return name, out


async def full_health(d: Any) -> dict[str, Any]:
    """Each part of MEH. and what it depends on: ok or not, how fast, and why not."""
    http: httpx.AsyncClient = d.http
    s = d.settings
    checks: dict[str, Any] = {}

    if d.server is not None:
        async def plex():
            await d.server.sections()
            return {"server": d.server_name}
        checks["plex"] = plex
    for kind, arr in ((d.reclinarr.arrs if d.reclinarr else {}) or {}).items():
        async def ping(arr=arr):
            st = await arr._req("GET", "/system/status")
            return {"version": (st or {}).get("version")}
        checks["radarr" if kind == "movie" else "sonarr"] = ping
    for name, url in (("speech_to_text", s.stt_url), ("llm", s.llm_url)):
        if url:
            async def models(url=url):
                r = await http.get(f"{url.rstrip('/')}/models", timeout=TIMEOUT_S)
                r.raise_for_status()
                return {}
            checks[name] = models
    if d.tv is not None:
        async def tv():
            return {"power": await d.tv.power_mode()}
        checks["tv"] = tv

    results = dict(await asyncio.gather(*(_timed(n, c) for n, c in checks.items())))
    disk = shutil.disk_usage(s.state_dir if s.state_dir.exists() else "/")
    return {
        "ok": all(r["ok"] for r in results.values()),
        "build": build(),
        "uptime_s": round(time.time() - STARTED),
        "memory_mb": round(resource.getrusage(resource.RUSAGE_SELF).ru_maxrss / 1024),
        "free_gb": round(disk.free / 1e9, 1),
        "player": {"connected": d.mpv.connected, "embedded": d.mpv.embedded,
                   "playing": bool(d.session and not d.session.ended)},
        "checks": results,
        "problems": list(PROBLEMS.items)[:20],
    }
