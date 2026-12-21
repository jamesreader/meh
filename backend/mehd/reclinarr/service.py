"""Reclinarr: get things from the couch, and know when they're here.

For any title key it answers one question, what the title page's primary button should be:

    play       Plex has it
    get        nowhere: Get It adds it to Radarr/Sonarr and searches
    wanted     Radarr/Sonarr have it, monitored, nothing found yet (with the release date if unreleased)
    acquiring  in the download queue (progress, ETA); `stuck`: it's down, but won't be filed
    almost     downloaded, Plex hasn't scanned it yet (Plex gets nudged)

What you Get stays tracked (in state.json, across restarts) until Plex has it; then everyone hears
"It's here." Radarr/Sonarr's import webhook (Connect → Webhook, On Import) speeds that up; without
it a poll every POLL_S seconds does the same while anything is in flight.
"""

import asyncio
import contextlib
import logging
import re
import time
import unicodedata
from collections import Counter
from collections.abc import Awaitable, Callable
from datetime import datetime, timezone
from typing import Any

from ..quality import assess, too_early
from ..titles import PlexIndex, TitleKey
from .arr import Arr, ArrError, Radarr, Sonarr

log = logging.getLogger(__name__)

POLL_S = 30
POLL_LIVE_S = 300  # while Plex's notification socket is up, arrivals come from it: the poll is a fallback
TITLES_TTL_S = 1800  # Radarr/Sonarr title lists, for search typos
Emit = Callable[[dict[str, Any]], Awaitable[None]]


def _image(found: dict[str, Any], kind: str, size: str) -> str | None:
    for img in found.get("images") or []:
        if img.get("coverType") == kind and (url := img.get("remoteUrl") or img.get("url")):
            # TMDB serves any size: a poster needn't come down at full resolution
            return url.replace("/t/p/original/", f"/t/p/{size}/") if "image.tmdb.org" in url else url
    return found.get("remotePoster") if kind == "poster" else None


def _release(found: dict[str, Any], now: datetime) -> dict[str, str] | None:
    """The next date this title becomes watchable, if that's still ahead."""
    dates = [("In cinemas", found.get("inCinemas")), ("Digital", found.get("digitalRelease")),
             ("Disc", found.get("physicalRelease")), ("Next episode", found.get("nextAiring")),
             ("Premieres", found.get("firstAired") if found.get("status") == "upcoming" else None)]
    ahead = []
    for label, d in dates:
        if not d:
            continue
        with contextlib.suppress(ValueError):
            when = datetime.fromisoformat(d.replace("Z", "+00:00"))
            if when.tzinfo is None:
                when = when.replace(tzinfo=timezone.utc)
            if when > now:
                ahead.append((when, label))
    if not ahead:
        if found.get("status") == "inCinemas" and found.get("inCinemas"):
            return {"date": found["inCinemas"][:10], "label": "In cinemas"}  # out, not at home yet
        return None
    # a movie in cinemas isn't watchable at home: the digital (or disc) date is the one that matters
    home = [a for a in ahead if a[1] != "In cinemas"] or ahead
    when, label = min(home)
    return {"date": when.date().isoformat(), "label": label}


def summarize(kind: str, found: dict[str, Any]) -> dict[str, Any]:
    """What the title page shows for something Plex doesn't have, from Radarr's or Sonarr's record."""
    ratings = found.get("ratings") or {}
    score = (ratings.get("imdb") or {}).get("value") or (ratings.get("tmdb") or {}).get("value") or ratings.get("value")
    return {
        "title": found.get("title", ""),
        "year": found.get("year") or None,
        "summary": found.get("overview") or "",
        "poster": _image(found, "poster", "w500"),
        "backdrop": _image(found, "fanart", "w1280"),
        "genres": (found.get("genres") or [])[:4],
        "runtime_min": found.get("runtime") or None,
        "content_rating": found.get("certification") or None,
        "studio": found.get("studio") or found.get("network") or None,
        "rating": round(float(score), 1) if score else None,
        "seasons": len([s for s in found.get("seasons") or [] if s.get("seasonNumber")]) or None,
        "trailer": found.get("youTubeTrailerId") or None,
        "status": found.get("status"),
    }


class Reclinarr:
    def __init__(self, radarr: Radarr | None, sonarr: Sonarr | None, index: PlexIndex, store: Any, prefs: Any,
                 emit: Emit, plex: Any):
        self.arrs: dict[str, Arr] = {a.kind: a for a in (radarr, sonarr) if a}
        self.index = index
        self.store = store  # StateStore: "reclinarr_tracked" survives restarts
        self.prefs = prefs
        self.emit = emit
        self.plex = plex  # PlexServer: library sections, to nudge a scan
        self._poller: asyncio.Task | None = None
        self._defaults: dict[str, dict[str, Any]] = {}
        self._nudged: set[str] = set()
        self._titles: tuple[float, list[str]] = (0.0, [])
        self.live_ok: Callable[[], bool] = lambda: False  # Plex's notifications are coming in (Daemon sets it)
        # One look at a time: the poll, Plex's socket and a webhook can all ask about the same import
        # at once; one index refresh, and "It's here." once (the key is untracked before any await).
        self._arrivals = asyncio.Lock()

    @property
    def enabled(self) -> bool:
        return bool(self.arrs)

    def arr_for(self, kind: str) -> Arr:
        arr = self.arrs.get(kind)
        if not arr:
            raise LookupError(f"no {'Radarr' if kind == 'movie' else 'Sonarr'} configured")
        return arr

    # ---- tracking ----------------------------------------------------------------------------

    @property
    def tracked(self) -> dict[str, dict[str, Any]]:
        return dict(self.store.get("reclinarr_tracked", {}))

    def _track(self, key: str, value: dict[str, Any] | None) -> None:
        t = self.tracked
        if value is None:
            t.pop(key, None)
        else:
            t[key] = value
        self.store.update(reclinarr_tracked=t)

    def start(self) -> None:
        if self.tracked and (self._poller is None or self._poller.done()):
            self._poller = asyncio.create_task(self._poll_loop(), name="reclinarr-poll")

    async def close(self) -> None:
        if self._poller:
            self._poller.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await self._poller

    async def _poll_loop(self) -> None:
        while self.tracked:
            await asyncio.sleep(POLL_LIVE_S if self.live_ok() else POLL_S)
            with contextlib.suppress(Exception):
                await self.check_arrivals()

    async def check_arrivals(self) -> list[str]:
        """Anything tracked that Plex has now gets its "It's here." (once, however many things ask
        at the same time); downloaded but unscanned gets Plex nudged. Returns the keys that arrived."""
        async with self._arrivals:
            return await self._check_arrivals()

    async def _check_arrivals(self) -> list[str]:
        if not self.tracked:
            return []
        await self.index.refresh()
        arrived = []
        for key, t in self.tracked.items():
            rk = self.index.by_id.get(key)
            if rk:
                self._track(key, None)
                arrived.append(key)
                await self.emit({"type": "arrival", "key": key, "id": rk, "title": t.get("title", "")})
                continue
            if key not in self._nudged:
                with contextlib.suppress(Exception):
                    st = await self.state(TitleKey.parse(key), use_index=False)
                    if st["state"] == "almost":
                        await self.nudge_plex(TitleKey.parse(key).kind)
                        self._nudged.add(key)
        return arrived

    async def nudge_plex(self, kind: str) -> None:
        for section in await self.plex.sections():
            if section["type"] == kind:
                await self.plex.refresh_section(section["id"])

    async def on_webhook(self, payload: dict[str, Any]) -> None:
        """Radarr/Sonarr Connect → Webhook. On an import, Plex scans and we look for the arrival."""
        event = payload.get("eventType")
        if event not in ("Download", "Import", "MovieFileImported", "EpisodeFileImported"):
            return
        kind = "movie" if payload.get("movie") else "show"
        with contextlib.suppress(Exception):
            await self.nudge_plex(kind)
        await asyncio.sleep(15)  # give Plex's scan a moment
        await self.check_arrivals()

    # ---- state -------------------------------------------------------------------------------

    async def _find(self, key: TitleKey) -> dict[str, Any] | None:
        arr = self.arr_for(key.kind)
        if key.scheme == arr.scheme:
            return await arr.by_id(key.id)
        # an IMDb (or TMDB-for-a-show) key: look it up by that and keep the one that matches
        term = f"imdb:{key.id}" if key.scheme == "imdb" else f"tmdb:{key.id}"
        found = await arr.lookup(term)
        return found[0] if found else None

    async def state(self, key: TitleKey, use_index: bool = True) -> dict[str, Any]:
        out: dict[str, Any] = {"key": str(key), "state": "unavailable", "id": None}
        if use_index and (rk := await self.index.find(key)):
            return {**out, "state": "play", "id": rk}
        if key.kind not in self.arrs:
            return out
        found = await self._find(key)
        if not found:
            return out
        out["meta"] = summarize(key.kind, found)
        arr_id = found.get("id")
        if not arr_id:
            return {**out, "state": "get"}
        out["arr_id"] = arr_id
        queue = {q["id"]: q for q in await self.arr_for(key.kind).queue()}
        if arr_id in queue:
            q = queue[arr_id]
            return {**out, "state": "acquiring", "progress": q["progress"], "eta": q["eta"],
                    "stuck": q["stuck"][0]["release"] if q["stuck"] and not q["moving"] else None}
        stats = found.get("statistics") or {}
        has_file = found.get("hasFile") or (stats.get("episodeFileCount") or 0) > 0
        if has_file and str(key) in self.tracked:
            return {**out, "state": "almost"}
        if has_file:  # in Radarr/Sonarr with files, not in Plex: Plex will get it on its next scan
            return {**out, "state": "almost"}
        return {**out, "state": "wanted", "release": _release(found, datetime.now(timezone.utc))}

    # ---- Get It ------------------------------------------------------------------------------

    async def defaults(self, kind: str) -> dict[str, Any]:
        """Quality profile and root folder for a Get It: what Settings pinned, else automatic (the
        profile most of the library already uses; the MorMedia folder, James's default). `auto_*`
        say what automatic would pick and `pinned_*` whether Settings overrides it. A pinned folder
        Radarr/Sonarr no longer has falls back to automatic."""
        if kind in self._defaults:
            return self._defaults[kind]
        arr = self.arr_for(kind)
        profiles = await arr.profiles()
        roots = await arr.root_folders()
        auto_profile = None
        if profiles:
            used = Counter()
            with contextlib.suppress(ArrError):
                items = await arr._req("GET", "/movie" if kind == "movie" else "/series")
                used = Counter(i.get("qualityProfileId") for i in items)
            auto_profile = used.most_common(1)[0][0] if used else profiles[0]["id"]
        auto_root = next((r["path"] for r in roots if "mormedia" in r["path"].lower()), roots[0]["path"]) if roots else None
        profile = self.prefs.get(f"reclinarr_{kind}_profile")
        root = self.prefs.get(f"reclinarr_{kind}_root")
        if profile is not None and not any(p["id"] == profile for p in profiles):
            log.warning("pinned %s profile %s is gone from %s: automatic instead", kind, profile, type(arr).__name__)
            profile = None
        if root is not None and not any(r["path"] == root for r in roots):
            log.warning("pinned %s folder %s is gone from %s: automatic instead", kind, root, type(arr).__name__)
            root = None
        d = {"profile": auto_profile if profile is None else profile, "root": auto_root if root is None else root,
             "auto_profile": auto_profile, "auto_root": auto_root,
             "pinned_profile": profile is not None, "pinned_root": root is not None,
             "profiles": profiles, "roots": roots}
        self._defaults[kind] = d
        return d

    def forget_defaults(self) -> None:
        self._defaults.clear()

    async def get_it(self, key: TitleKey, monitor: str | None = None) -> dict[str, Any]:
        arr = self.arr_for(key.kind)
        found = await self._find(key)
        if not found:
            raise LookupError(f"{key} not found")
        if found.get("id"):
            return await self.state(key)  # already there: nothing to add
        d = await self.defaults(key.kind)
        if key.kind == "show":
            added = await arr.add(found, d["profile"], d["root"], monitor or self.prefs.get("reclinarr_tv_monitor"))
        else:
            added = await arr.add(found, d["profile"], d["root"])
        self._track(str(key), {"arr_id": added.get("id"), "title": found.get("title", ""), "added": time.time()})
        self.start()
        log.info("Get It: %s (%s) added to %s", found.get("title"), key, type(arr).__name__)
        return {**await self.state(key, use_index=False), "undo": added.get("id")}

    @staticmethod
    async def _stuck(arr: Arr, arr_id: int) -> list[dict[str, Any]]:
        return next((q["stuck"] for q in await arr.queue() if q["id"] == arr_id), [])

    async def retry(self, key: TitleKey) -> dict[str, Any]:
        """Try another copy: the download that's stuck goes (Hustle's was Hustle & Flow, 2026-12-20),
        and Radarr/Sonarr look for a different one."""
        arr = self.arr_for(key.kind)
        found = await self._find(key)
        stuck = await self._stuck(arr, found["id"]) if found and found.get("id") else []
        if not stuck:
            raise LookupError("nothing is stuck")
        await arr.try_another(found["id"], stuck)
        self._track(str(key), {"arr_id": found["id"], "title": found.get("title", ""), "added": time.time()})
        self.start()
        log.info("Try another copy: %s, instead of %s", found.get("title"), ", ".join(sorted({s["release"] for s in stuck})))
        return await self.state(key, use_index=False)

    # ---- Upgrade (a cam, a telesync, an SD copy: mehd/quality.py) ------------------------------

    async def quality(self, key: TitleKey | None, media: dict[str, Any] | None) -> dict[str, Any] | None:
        """What's wrong with the copy Plex has, if anything, and whether Upgrade can fix it: Radarr
        has the movie (`upgrade`), and a better copy is downloading (`downloading`, 0-1)."""
        radarr = self.arrs.get("movie")
        found = None
        if radarr and key and key.kind == "movie" and key.scheme == "tmdb":
            found = await radarr.have(key.id)
        q = assess(media, (((found or {}).get("movieFile") or {}).get("quality") or {}).get("quality"), too_early(found))
        if q is None:
            return None
        q["upgrade"] = bool(found and found.get("id"))
        q["downloading"] = None
        if q["upgrade"]:
            queue = {x["id"]: x for x in await radarr.queue()}
            if found["id"] in queue and queue[found["id"]]["moving"]:
                q["downloading"] = queue[found["id"]]["progress"]
        return q

    async def upgrade(self, key: TitleKey) -> dict[str, Any]:
        """Have Radarr look for a better copy of a movie and replace this one with it. Most of
        James's movies sit on a profile that never upgrades ("Any"): such a movie moves to the Get It
        profile (Settings), and is monitored, so Radarr also keeps looking after this search."""
        if key.kind != "movie":
            raise LookupError("Upgrade is for movies")
        radarr = self.arr_for("movie")
        found = await self._find(key)
        if not found or not found.get("id"):
            raise LookupError("Radarr doesn't have this movie")
        profiles = {p["id"]: p for p in await radarr.profiles()}
        was = found.get("qualityProfileId")
        pid = was
        if not profiles.get(was, {}).get("upgrades"):
            pid = (await self.defaults("movie"))["profile"]
            if not profiles.get(pid, {}).get("upgrades"):
                raise LookupError("The Get It quality profile doesn't allow upgrades: pick one that does in Settings")
        if pid != was or not found.get("monitored"):
            await radarr.update({**found, "qualityProfileId": pid, "monitored": True})
        await radarr.try_another(found["id"], await self._stuck(radarr, found["id"]))
        log.info("Upgrade: %s (%s) searching on %s", found.get("title"), key, profiles[pid]["name"])
        return {"profile": profiles[pid]["name"], "changed": pid != was}

    async def undo(self, key: TitleKey) -> None:
        t = self.tracked.get(str(key))
        if not t or not t.get("arr_id"):
            raise LookupError(f"nothing to undo for {key}")
        await self.arr_for(key.kind).remove(int(t["arr_id"]))
        self._track(str(key), None)

    # ---- search ------------------------------------------------------------------------------

    async def known_titles(self) -> list[str]:
        """Every title Radarr and Sonarr have (wanted ones too), for search's typo fallback.
        Kept for TITLES_TTL_S: the lists are big."""
        at, titles = self._titles
        if titles and time.monotonic() - at < TITLES_TTL_S:
            return titles

        async def one(arr: Arr) -> list[str]:
            try:
                return [str(x["title"]) for x in await arr.library() if x.get("title")]
            except Exception as e:
                log.info("%s library unavailable: %s", type(arr).__name__, e)
                return []

        titles = [t for lst in await asyncio.gather(*(one(a) for a in self.arrs.values())) for t in lst]
        self._titles = (time.monotonic(), titles)
        return titles

    async def search(self, term: str, limit: int = 12) -> list[dict[str, Any]]:
        """Movies and shows Radarr/Sonarr can find that Plex doesn't have, best matches first."""
        await self.index.ensure()

        async def one(arr: Arr) -> list[dict[str, Any]]:
            try:
                found = await arr.lookup(term)
            except Exception as e:
                log.warning("%s lookup failed: %s", type(arr).__name__, e)
                return []
            out = []
            for f in found[:limit]:
                ext = f.get("tmdbId") if arr.kind == "movie" else f.get("tvdbId")
                if not ext:
                    continue
                key = f"{arr.kind}:{arr.scheme}:{ext}"
                if key in self.index.by_id:
                    continue  # Plex has it: it's in "In your library" already
                meta = summarize(arr.kind, f)
                out.append({"key": key, "kind": arr.kind, "title": meta["title"], "year": meta["year"],
                            "poster": meta["poster"], "in_arr": bool(f.get("id"))})
            return out

        lists = await asyncio.gather(*(one(a) for a in self.arrs.values()))
        # interleave movies and shows so neither buries the other
        merged: list[dict[str, Any]] = []
        for i in range(max((len(x) for x in lists), default=0)):
            merged.extend(x[i] for x in lists if i < len(x))
        return merged


def _norm(title: str) -> str:
    t = unicodedata.normalize("NFKD", title).encode("ascii", "ignore").decode().lower().replace("&", "and")  # TÁR is "tar"
    return re.sub(r"[^a-z0-9]+", " ", t).strip()


def best_match(found: list[dict[str, Any]], name: str, year: int | None) -> dict[str, Any] | None:
    """The lookup result that is this name (and year, when known): exact names first, then a
    same-year result near the top (a trailer's "DUNE 3" is Radarr's "Dune: Part Three")."""
    want = _norm(name)
    near = lambda f: year is None or (f.get("year") and abs(int(f["year"]) - year) <= 1)  # noqa: E731
    for f in found[:10]:
        if _norm(f.get("title") or "") == want and near(f):
            return f
    if year is not None:
        for f in found[:3]:
            if f.get("year") and abs(int(f["year"]) - year) <= 1 and want.split()[:1] == _norm(f.get("title") or "").split()[:1]:
                return f
    return None


async def identify(reclinarr: "Reclinarr | None", server: Any, name: str, year: int | None) -> dict[str, Any] | None:
    """What a trailer is for, and what the one button should do: Play (Plex has it), Get It,
    Wanted… None when it can't tell."""
    if reclinarr is not None and "movie" in reclinarr.arrs:
        found = await reclinarr.arrs["movie"].lookup(f"{name} {year or ''}".strip())
        f = best_match(found, name, year)
        if f and f.get("tmdbId"):
            st = await reclinarr.state(TitleKey("movie", "tmdb", str(f["tmdbId"])))
            return {"key": st["key"], "state": st["state"], "id": st.get("id"), "title": f.get("title"), "year": f.get("year")}
    if server is not None:
        res = await server.search(name)
        for hub in res.get("hubs") or []:
            for it in hub.get("items") or []:
                if it.get("type") in ("movie", "show") and _norm(it.get("title") or "") == _norm(name) \
                        and (year is None or not it.get("year") or abs(int(it["year"]) - year) <= 1):
                    return {"key": None, "state": "play", "id": it["id"], "title": it["title"], "year": it.get("year")}
    return None
