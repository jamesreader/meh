"""Match check: is each movie in Plex the movie the file actually is?

James, 2026-12-15: Plex's matches "are usually good but when they're not they're very not" (300 went
to a bikini parody, twice: an upgraded file comes back under a new id and Plex guesses again from
the name). Plex doesn't know what the file is; Radarr does, and so does the name on the folder.

For every movie (all of them the first time, then what's been added or changed since):
- **wrong**: the folder's own id tag (`{tmdb-603}`, `[imdbid-tt…]`) or Radarr's record for that
  folder names a different movie than Plex matched. The right one is known, so Fix is one press.
- **doubtful**: unmatched, or the name or year on the folder doesn't look like Plex's match. The
  local LLM gets a look at these (only these): clearly the same → dropped; clearly not → wrong
  (with Plex's own best guess for the name as the fix); can't tell → stays doubtful for James.

Report-only unless Settings turns on "Fix clear cases" (James's call): then the wrong ones with a
known right id are fixed by themselves, and the report says so.
"""

import asyncio
import json
import logging
import re
import time
import unicodedata
from difflib import SequenceMatcher
from pathlib import PurePosixPath
from typing import Any, Awaitable, Callable
from urllib.parse import quote

import httpx

log = logging.getLogger(__name__)

EVERY_S = 6 * 3600
FIRST_AFTER_S = 120
LLM_MAX = 40  # questions per run: the first full scan stays polite to daedalus

ID_TAG = re.compile(r"[\[{](tmdb|imdb|tvdb)(?:id)?[-=](tt\d+|\d+)[\]}]", re.I)
YEAR = re.compile(r"(?:^|[\s.(\[_-])((?:19|20)\d\d)(?:$|[\s.)\]_-])")
JUNK = re.compile(r"\b(2160p|1080p|720p|480p|4k|uhd|hdr\d*|dv|bluray|blu-ray|web-?dl|webrip|remux|x26[45]|h\.?26[45]|hevc|"
                  r"aac|ac3|dts|atmos|ddp?\d?\.?\d?|10bit|proper|repack|extended|unrated|imax|criterion)\b.*$", re.I)


def norm(t: str) -> str:
    t = unicodedata.normalize("NFKD", t).encode("ascii", "ignore").decode().lower().replace("&", "and")
    t = re.sub(r"[^a-z0-9]+", " ", t)
    return re.sub(r"^(the|a|an) ", "", t.strip())


def parse_release(path: str) -> dict[str, Any]:
    """What the file says it is: name and year from its folder (Radarr's "Name (Year)") or else its
    own name, and any id tags in either."""
    p = PurePosixPath(path)
    folder, stem = p.parent.name, p.stem
    ids = {k.lower(): v for k, v in ID_TAG.findall(f"{folder} {stem}")}
    best = folder if YEAR.search(folder) else stem
    best = ID_TAG.sub("", best)
    year = None
    if m := list(YEAR.finditer(best)):
        year = int(m[-1].group(1))
        best = best[: m[-1].start(1)]
    name = JUNK.sub("", best.replace(".", " ").replace("_", " "))
    name = re.sub(r"[\s([\-]+$", "", name).strip()
    return {"name": name, "year": year, "ids": ids, "folder": folder, "file": p.name}


def plex_ids(meta: dict[str, Any]) -> dict[str, str]:
    out = {}
    for g in meta.get("Guid") or []:
        scheme, _, val = str(g.get("id", "")).partition("://")
        if scheme in ("tmdb", "imdb", "tvdb") and val:
            out[scheme] = val
    return out


def similar(a: str, b: str) -> float:
    a, b = norm(a), norm(b)
    if not a or not b:
        return 0.0
    # whole-title equality only: "300" is not "300: Bikini Warriors", and "Dune" isn't "Dune: Part Two"
    return 1.0 if a == b else SequenceMatcher(None, a, b).ratio()


def judge(meta: dict[str, Any], radarr_by_folder: dict[str, dict[str, Any]]) -> dict[str, Any] | None:
    """One movie: None if it looks right, else a finding (wrong or doubtful) with what's known."""
    try:
        path = meta["Media"][0]["Part"][0]["file"]
    except (KeyError, IndexError):
        return None
    rel = parse_release(path)
    have = plex_ids(meta)
    title, year = meta.get("title", ""), meta.get("year")
    thumb = meta.get("thumb")
    base = {"id": str(meta["ratingKey"]), "title": title, "year": year, "guid": meta.get("guid"),
            "poster": f"/api/plex/image?w=200&h=300&path={quote(thumb, safe='')}" if thumb else None, "folder": rel["folder"], "file": rel["file"], "name": rel["name"],
            "file_year": rel["year"]}
    # the folder's own tag says which movie it is
    for scheme in ("tmdb", "imdb"):
        want = rel["ids"].get(scheme)
        if want and have.get(scheme) and have[scheme] != want:
            return {**base, "severity": "wrong", "reason": f"The folder is tagged {scheme}-{want}, but Plex matched {scheme}-{have[scheme]}.",
                    "want": {"search": f"{scheme}-{want}", "title": rel["name"], "year": rel["year"]}}
    # Radarr downloaded this folder for a movie: which of the two agrees with the folder's name?
    r = radarr_by_folder.get(rel["folder"].lower())
    if r and r.get("tmdbId") and str(r["tmdbId"]) != have.get("tmdb"):
        what = f"{r.get('title')} ({r.get('year')})"
        want = {"search": f"tmdb-{r['tmdbId']}", "title": r.get("title"), "year": r.get("year")}
        named = lambda t, y: similar(rel["name"], t or "") >= 0.9 and bool(y) and (not rel["year"] or abs(int(y) - rel["year"]) <= 1)  # noqa: E731
        plex_ok, radarr_ok = bool(have) and named(title, year), named(r.get("title"), r.get("year"))
        if not have:
            return {**base, "severity": "wrong", "reason": f"Plex couldn't match it; Radarr got it for {what}.", "want": want}
        if radarr_ok and not plex_ok:
            return {**base, "severity": "wrong", "reason": f"Radarr got this file for {what}, but Plex matched it to {title} ({year or 'no year'}).",
                    "want": want}
        if plex_ok and radarr_ok:
            return {**base, "severity": "doubtful", "want": want,
                    "reason": f"Plex and Radarr picked different movies called {title}" + (
                        f": Plex's is tmdb-{have['tmdb']}, Radarr's tmdb-{r['tmdbId']}." if have.get("tmdb") else
                        f"; Plex's has no TMDB id, Radarr's is tmdb-{r['tmdbId']}.")}
        return {**base, "severity": "doubtful", "want": want,
                "reason": f"Plex says {title} ({year}); Radarr filed it as {what}. The folder agrees with {'Plex' if plex_ok else 'neither'}."}
    if not str(meta.get("guid", "")).startswith(("plex://", "com.plexapp.agents")) or not have:
        return {**base, "severity": "doubtful", "reason": "Plex couldn't match it to anything.", "want": None}
    sim = similar(rel["name"], title)
    off = abs(rel["year"] - year) if rel["year"] and year else 0
    if sim < 0.55 or off >= 2:
        bits = []
        if sim < 0.55:
            bits.append(f"the file is called \"{rel['name']}\"")
        if off >= 2:
            bits.append(f"the file says {rel['year']}, Plex says {year}")
        return {**base, "severity": "doubtful", "reason": f"Plex says {title} ({year}), but " + " and ".join(bits) + ".",
                "want": None, "similarity": round(sim, 2)}
    return None


Ask = Callable[[dict[str, Any]], Awaitable[dict[str, Any] | None]]


def llm_asker(http: httpx.AsyncClient, url: str, model: str = "default") -> Ask:
    """The local LLM (LiteLLM's OpenAI-style API) on one doubtful match: same movie or not."""
    async def ask(f: dict[str, Any]) -> dict[str, Any] | None:
        prompt = (
            "A movie file in a Plex library and the movie Plex matched it to. Is the file that movie?\n"
            f"Folder: {f['folder']}\nFile: {f['file']}\n"
            f"Plex's match: {f['title']} ({f['year']})\nPlex's summary: {(f.get('summary') or '')[:300]}\n"
            'Answer only JSON: {"same": true|false|null, "why": "<one short sentence>"} '
            "(null if you can't tell; foreign-language and alternate titles of the same film count as the same)."
        )
        r = await http.post(f"{url.rstrip('/')}/chat/completions", timeout=60, json={
            "model": model, "temperature": 0, "max_tokens": 200,
            "messages": [{"role": "user", "content": prompt}]})
        r.raise_for_status()
        text = r.json()["choices"][0]["message"]["content"] or ""
        m = re.search(r"\{.*\}", text, re.S)
        return json.loads(m.group(0)) if m else None
    return ask


class MatchCheck:
    def __init__(self, server: Any, store: Any, prefs: Any, radarr: Any = None, ask: Ask | None = None,
                 emit: Callable[[dict[str, Any]], Awaitable[None]] | None = None):
        self.server = server
        self.store = store
        self.prefs = prefs
        self.radarr = radarr
        self.ask = ask
        self.emit = emit
        self.running = False
        self._task: asyncio.Task | None = None

    def report(self) -> dict[str, Any]:
        r = self.store.get("match_report") or {"ran_at": None, "checked": 0, "findings": [], "fixed": []}
        gone = set(self.store.get("match_dismissed") or [])
        return {**r, "findings": [f for f in r["findings"] if f"{f['id']}:{f['guid']}" not in gone], "running": self.running}

    def start(self) -> None:
        self._task = asyncio.create_task(self._loop(), name="match-check")

    async def close(self) -> None:
        if self._task:
            self._task.cancel()
            with contextlib_suppress():
                await self._task

    async def _loop(self) -> None:
        await asyncio.sleep(FIRST_AFTER_S)
        while True:
            try:
                await self.run()
            except Exception:
                log.exception("match check failed")
            await asyncio.sleep(EVERY_S)

    async def run(self, full: bool = False) -> dict[str, Any]:
        if self.running:
            return self.report()
        self.running = True
        try:
            return await self._run(full)
        finally:
            self.running = False

    async def _run(self, full: bool) -> dict[str, Any]:
        started = int(time.time())
        last = self.store.get("match_report") or {}
        since = 0 if full or not last.get("ran_at") else int(last["ran_at"])
        by_folder: dict[str, dict[str, Any]] = {}
        if self.radarr is not None:
            try:
                for m in await self.radarr.library():
                    if m.get("path"):
                        by_folder[PurePosixPath(m["path"]).name.lower()] = m
            except Exception as e:
                log.warning("match check: no Radarr library (%s)", e)
        checked = 0
        found: list[dict[str, Any]] = []
        for sec in await self.server.sections():
            if sec["type"] != "movie":
                continue
            for meta in await self.server.section_guids(sec["id"]):
                if max(int(meta.get("addedAt") or 0), int(meta.get("updatedAt") or 0)) < since:
                    continue
                checked += 1
                if f := judge(meta, by_folder):
                    f["summary"] = meta.get("summary")
                    found.append(f)
        asked = 0
        # the LLM looks at name doubts only (two films with one name is beyond it: James picks)
        for f in [x for x in found if x["severity"] == "doubtful" and not x.get("want") and str(x["guid"] or "").startswith("plex://")]:
            if self.ask is None or asked >= LLM_MAX:
                break
            asked += 1
            try:
                v = await self.ask(f)
            except Exception as e:
                log.warning("match check: the LLM didn't answer (%s)", e)
                break
            if not v:
                continue
            f["llm"] = v.get("why")
            if v.get("same") is True:
                f["severity"] = "fine"
            elif v.get("same") is False:
                f["severity"] = "wrong"
                f["want"] = {"search": f["name"], "title": f["name"], "year": f["file_year"]}
        found = [f for f in found if f["severity"] != "fine"]
        for f in found:
            f.pop("summary", None)
        fixed: list[dict[str, Any]] = []
        if self.prefs.get("match_autofix"):
            for f in [x for x in found if x["severity"] == "wrong" and x.get("want", {}) and x["want"]["search"].startswith(("tmdb-", "imdb-"))]:
                if await self.fix(f):
                    fixed.append({k: f[k] for k in ("id", "title", "year")} | {"to": f["want"]})
            done = {x["id"] for x in fixed}
            found = [f for f in found if f["id"] not in done]
        # an incremental run keeps what earlier runs found and nobody has dealt with
        rechecked = {f["id"] for f in found}
        keep = [f for f in last.get("findings") or [] if not full and f["id"] not in rechecked]
        report = {"ran_at": started, "checked": checked, "findings": found + keep,
                  "fixed": (fixed + (last.get("fixed") or []))[:50], "full": since == 0}
        self.store.update(match_report=report)
        if self.emit:
            await self.emit({"type": "matchcheck", "state": "done", "checked": checked,
                             "wrong": sum(f["severity"] == "wrong" for f in report["findings"]),
                             "doubtful": sum(f["severity"] == "doubtful" for f in report["findings"]), "fixed": len(fixed)})
        log.info("match check: %d checked, %d findings, %d fixed", checked, len(found), len(fixed))
        return self.report()

    async def fix(self, f: dict[str, Any]) -> bool:
        """Fix match to what the finding says it should be: Plex's own search for it, first hit."""
        want = f.get("want") or {}
        res = await self.server.matches(f["id"], want.get("search") or f["name"], want.get("year") if not str(want.get("search", "")).startswith(("tmdb-", "imdb-")) else None)
        items = (res or {}).get("items") or []
        if not items:
            return False
        top = items[0]
        ok = await self.server.fix_match(f["id"], top["guid"], top["title"], top.get("year"))
        if ok:
            self.resolve(f["id"])
        return ok

    def resolve(self, item_id: str) -> None:
        r = self.store.get("match_report")
        if r:
            self.store.update(match_report={**r, "findings": [f for f in r["findings"] if f["id"] != item_id]})

    def dismiss(self, item_id: str) -> None:
        """James says it's fine: not again, unless the match changes."""
        r = self.store.get("match_report") or {}
        f = next((x for x in r.get("findings") or [] if x["id"] == item_id), None)
        if f:
            gone = list(self.store.get("match_dismissed") or [])
            gone.append(f"{f['id']}:{f['guid']}")
            self.store.update(match_dismissed=gone[-2000:])


def contextlib_suppress():
    import contextlib
    return contextlib.suppress(asyncio.CancelledError)
