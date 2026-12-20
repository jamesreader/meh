"""Scenes: "play Christmas Vacation from the scene where Clark flips out" (James, 2026-12-19), in a
movie or a TV episode ("the episode of The Office where Michael burns his foot": the LLM picks the
episode from the show's episode summaries first).

The movie's dialogue, with times, comes from its English text subtitles; the local LLM reads it,
with what it knows of the movie, and says where the scene starts. Plex hands over a subtitle
file that sits beside the movie, but not one built into the file (501), and reading one out of
the file takes minutes over the network share; so when there's no file beside it, Bazarr
downloads one (a few seconds), Plex picks it up, and the dialogue is kept here for next time.
Bazarr also fetches text subtitles on its own for every movie whose only English ones are
pictures (PGS/VobSub, which carry no text): its ignore_pgs_subs and ignore_vobsub_subs settings.

Corrections: a wrong pick can be asked again ("not that one": the tried times are ruled out), and
the right spot remembered ("this is the scene where..."): remembered moments are kept per title
(state/moments.json) and win over the LLM when the same scene is asked for again.
"""

import asyncio
import html
import json
import logging
import re
from difflib import SequenceMatcher
from pathlib import Path
from typing import Any

import httpx

from .llm import ask_json
from .tvmaze import summaries as tvmaze_summaries

log = logging.getLogger(__name__)

TEXT_CODECS = {"srt", "subrip", "ass", "ssa", "webvtt", "vtt", "mov_text", "smi", "text"}
MAX_CHARS = 120_000  # a feature's dialogue is ~40-80k characters
QUOTE_SCENE_S = 90.0  # a quoted line plays from its lead-up, no more than this before it
QUOTE_LEAD_IN_S = 30.0  # with no lead-up that close, play from this long before the quoted line
NOT_NEAR_S = 300.0  # after "wrong scene", nothing within this of the wrong try
LEAD_IN_S = 4.0  # play from a moment before the scene's first line
SRT_TIME = re.compile(r"(\d+):(\d\d):(\d\d)[,.](\d{1,3})\s*-->")
ASS_LINE = re.compile(r"^Dialogue:\s*[^,]*,(\d+):(\d\d):(\d\d)[.](\d\d),[^,]*,(?:[^,]*,){6}(.*)$")


def _secs(h: str, m: str, s: str, frac: str) -> float:
    return int(h) * 3600 + int(m) * 60 + int(s) + int(frac.ljust(3, "0")[:3]) / 1000


def _plain(text: str) -> str:
    t = re.sub(r"\{[^}]*\}|<[^>]*>", "", text).replace("\\N", " ").replace("\\n", " ")
    t = html.unescape(re.sub(r"\s+", " ", t)).strip()
    return "" if re.fullmatch(r"[♪#\s-]*", t) else t


def parse_subtitles(text: str) -> list[tuple[float, str]]:
    """(start in seconds, words) for each line of an SRT, WebVTT or ASS file, tags and music
    notes stripped, in time order."""
    cues: list[tuple[float, str]] = []
    if "[Events]" in text or text.lstrip().startswith("[Script Info]"):
        for line in text.splitlines():
            if m := ASS_LINE.match(line.strip()):
                if words := _plain(m.group(5)):
                    cues.append((_secs(*m.groups()[:4]), words))
    else:
        start: float | None = None
        lines: list[str] = []
        for line in text.splitlines() + [""]:
            if m := SRT_TIME.search(line):
                start, lines = _secs(*m.groups()), []
            elif not line.strip():
                if start is not None and (words := _plain(" ".join(lines))):
                    cues.append((start, words))
                start, lines = None, []
            elif start is not None:
                lines.append(line.strip())
    cues.sort(key=lambda c: c[0])
    return [c for n, c in enumerate(cues) if n == 0 or c[1] != cues[n - 1][1]]


def clock(s: float) -> str:
    s = int(s)
    return f"{s // 3600}:{s % 3600 // 60:02d}:{s % 60:02d}"


def transcript(cues: list[tuple[float, str]]) -> str:
    out, size = [], 0
    for t, words in cues:
        line = f"{clock(t)} {words}"
        size += len(line) + 1
        if size > MAX_CHARS:
            break
        out.append(line)
    return "\n".join(out)


def _seconds(stamp: Any) -> float | None:
    if isinstance(stamp, (int, float)):
        return float(stamp)
    parts = [p for p in re.split(r"[:.]", str(stamp).strip()) if p.isdigit()][:3]
    if not parts:
        return None
    n = 0.0
    for p in parts:
        n = n * 60 + int(p)
    return n


def settle(cues: list[tuple[float, str]], start: float, first_line: str | None) -> float:
    """The LLM's time, put on the line it quoted (it reads times less well than words): that line
    near the time it gave, or, said word for word, anywhere."""
    if not first_line:
        return start
    want = _plain(first_line).lower()

    def like(c: tuple[float, str]) -> float:
        return SequenceMatcher(None, want, c[1].lower()).ratio()

    near = max((c for c in cues if abs(c[0] - start) <= 300), key=like, default=None)
    if near and like(near) >= 0.6:
        return near[0]
    anywhere = max(cues, key=like, default=None)
    if anywhere and like(anywhere) >= 0.85:
        return anywhere[0]
    return start


def english_text_file(meta: dict[str, Any]) -> dict[str, Any] | None:
    """The movie's English (or unlabelled) text subtitle file beside it, as Plex lists it: not
    forced (a forced track is only the foreign-language bits)."""
    found = []
    for media in meta.get("Media", []):
        for part in media.get("Part", []):
            for st in part.get("Stream", []):
                if (st.get("streamType") == 3 and st.get("key") and str(st.get("codec") or "").lower() in TEXT_CODECS
                        and st.get("languageCode") in ("eng", None) and not st.get("forced")):
                    found.append(st)
    found.sort(key=lambda st: st.get("languageCode") != "eng")
    return found[0] if found else None


def about(meta: dict[str, Any]) -> str:
    """The plot and who plays whom, for the LLM, from Plex's metadata."""
    cast = ", ".join(f"{r['tag']} as {r['role']}" if r.get("role") else r["tag"]
                     for r in (meta.get("Role") or [])[:12] if r.get("tag"))
    show = meta.get("grandparentTitle")
    where = f"An episode of {show}, season {meta.get('parentIndex')} episode {meta.get('index')}: “{meta.get('title')}”.\n" if show else ""
    return where + (f"Plot: {meta['summary'][:600]}\n" if meta.get("summary") else "") + (f"Cast: {cast}." if cast else "")


def part_id(meta: dict[str, Any]) -> str:
    for media in meta.get("Media", []):
        for part in media.get("Part", []):
            return str(part.get("id"))
    return "0"


def tmdb_id(meta: dict[str, Any]) -> str | None:
    for g in meta.get("Guid", []):
        if str(g.get("id", "")).startswith("tmdb://"):
            return g["id"].split("://", 1)[1]
    return None


def tvdb_id(meta: dict[str, Any]) -> str | None:
    for g in meta.get("Guid", []):
        if str(g.get("id", "")).startswith("tvdb://"):
            return g["id"].split("://", 1)[1]
    return None


QUOTE_LEAD = re.compile(r"\b(?:says?|said|saying|goes|yells?|shouts?|screams?|line|quote)\b[:,]?\s+(.+)$", re.I)
CONTRACTIONS = [(r"\bi'm\b", "i am"), (r"n't\b", " not"), (r"'re\b", " are"), (r"'ll\b", " will"), (r"'ve\b", " have"),
                (r"'d\b", " would"), (r"\bit's\b", "it is"), (r"\bthat's\b", "that is"), (r"\bwhat's\b", "what is")]


def spoken_words(text: str) -> list[str]:
    """Words as said, for matching a quote against subtitles ("I'm" is "i am")."""
    t = text.lower().replace("’", "'")
    for a, b in CONTRACTIONS:
        t = re.sub(a, b, t)
    return re.findall(r"[a-z0-9]+", t)


def quote_of(scene: str) -> str | None:
    """The line they quoted, if they quoted one: in quote marks, or after "says" ("where Walt says I
    am the one who knocks")."""
    m = re.search(r"[“\"]([^”\"]{6,})[”\"]", scene) or QUOTE_LEAD.search(scene)
    q = m.group(1).strip() if m else None
    return q if q and len(spoken_words(q)) >= 3 else None


def find_quote(cues: list[tuple[float, str]], quote: str) -> tuple[float, float] | None:
    """Where the quote is said: (time, how much of it matched, 0-1), or None under 80%. A line
    can run over two subtitles."""
    q = spoken_words(quote)
    if len(q) < 3:
        return None
    best: tuple[float, float] | None = None
    for i in range(len(cues)):
        first = spoken_words(cues[i][1])
        w = first + (spoken_words(cues[i + 1][1]) if i + 1 < len(cues) else [])
        blocks = [b for b in SequenceMatcher(None, q, w, autojunk=False).get_matching_blocks() if b.size]
        got = sum(b.size for b in blocks) / len(q)
        if got >= 0.8 and (best is None or got > best[1] + 1e-9):
            at = cues[i][0] if blocks[0].b < len(first) else cues[i + 1][0]  # where the line starts
            best = (at, got)
    return best


def similar(a: str, b: str) -> float:
    """How alike two descriptions of a scene are, by their words ("the scene where Hackman kills
    DiCaprio" and "where hackman kills di caprio")."""
    stop = {"the", "a", "an", "scene", "where", "when", "part", "bit", "moment", "one", "that", "of", "in", "and"}

    def words(t: str) -> set[str]:
        return {w for w in re.findall(r"[a-z0-9]+", re.sub(r"\b(di|de|mc|van) (?=[a-z])", r"\1", t.lower())) if w not in stop}
    x, y = words(a), words(b)
    return len(x & y) / len(x | y) if x and y else 0.0


def episode_named(episodes: list[dict[str, Any]], said: dict[str, Any]) -> dict[str, Any] | None:
    """The episode the LLM named: by its title (which it recalls better than numbers), else by
    season and episode."""
    title = str(said.get("title") or "")
    if title:
        def close(e: dict[str, Any]) -> float:
            return SequenceMatcher(None, title.lower(), str(e.get("title") or "").lower()).ratio()
        best = max(episodes, key=close, default=None)
        if best is not None and close(best) >= 0.85:
            return best
    return next((e for e in episodes if e.get("parentIndex") == said.get("season") and e.get("index") == said.get("episode")), None)


class Moments:
    """Spots someone said were the scene ("this is the scene where..."), per title."""

    def __init__(self, path: Path):
        self.path = path

    def _all(self) -> dict[str, list[dict[str, Any]]]:
        try:
            return json.loads(self.path.read_text())
        except (OSError, ValueError):
            return {}

    def remember(self, rk: str, scene: str, at: float) -> None:
        d = self._all()
        kept = [m for m in d.get(rk, []) if similar(m["scene"], scene) < 0.6]
        d[rk] = kept + [{"scene": scene, "at": at}]
        self.path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.path.with_suffix(".tmp")
        tmp.write_text(json.dumps(d, indent=1))
        tmp.replace(self.path)

    def find(self, rk: str, scene: str) -> float | None:
        best = max(self._all().get(rk, []), key=lambda m: similar(m["scene"], scene), default=None)
        return best["at"] if best and similar(best["scene"], scene) >= 0.5 else None


class Bazarr:
    def __init__(self, http: httpx.AsyncClient, url: str, key: str):
        self.http, self.url, self.key = http, url.rstrip("/"), key

    async def _patch(self, path: str, **params: Any) -> None:
        r = await self.http.patch(f"{self.url}/api/{path}", headers={"X-API-KEY": self.key}, timeout=30,
                                  params={**params, "language": "en", "forced": "False", "hi": "False"})
        r.raise_for_status()

    async def download(self, radarr_id: int) -> None:
        """Have Bazarr find and save English subtitles for this movie, beside its file."""
        await self._patch("movies/subtitles", radarrid=radarr_id)

    async def download_episode(self, series_id: int, episode_id: int) -> None:
        """The same for one episode (Sonarr's ids)."""
        await self._patch("episodes/subtitles", seriesid=series_id, episodeid=episode_id)

    async def search_series(self, series_id: int) -> None:
        """Have Bazarr look for every missing subtitle of a show (Sonarr's id): it works through
        them in the background."""
        r = await self.http.patch(f"{self.url}/api/series", headers={"X-API-KEY": self.key}, timeout=30,
                                  params={"seriesid": series_id, "action": "search-missing"})
        r.raise_for_status()


class Scenes:
    def __init__(self, http: httpx.AsyncClient, cache_dir: Path, llm_url: str | None, llm_model: str = "default",
                 bazarr: Bazarr | None = None, wait_s: float = 45.0, moments: Moments | None = None,
                 tvmaze: Any = None):
        self.http, self.cache_dir = http, cache_dir
        self.llm_url, self.llm_model, self.bazarr, self.wait_s = llm_url, llm_model, bazarr, wait_s
        self.tvmaze = tvmaze  # tvmaze.TVmaze: fuller episode summaries, to pick the episode
        self.moments = moments or Moments(cache_dir / "moments.json")

    async def fetch_show(self, server: Any, show_rk: str, arrs: dict[str, Any]) -> bool:
        """Ask Bazarr for every missing subtitle of a show, so a quote finds its episode next
        time. True if asked."""
        if self.bazarr is None or not arrs.get("show"):
            return False
        show = await server.metadata(show_rk) or {}
        series = await arrs["show"].have(tvdb) if (tvdb := tvdb_id(show)) else None
        if not series:
            return False
        await self.bazarr.search_series(series["id"])
        log.info("scenes: asked Bazarr for the rest of %s's subtitles", show.get("title"))
        return True

    async def quoted_episode(self, server: Any, episodes: list[dict[str, Any]], quote: str
                             ) -> tuple[dict[str, Any] | None, int]:
        """The episode where the quote is said, from every episode's subtitles that are already
        there (no Bazarr: that's slow, per episode), and how many episodes had none to search."""
        sem = asyncio.Semaphore(8)

        async def one(e: dict[str, Any]) -> tuple[dict[str, Any], list[tuple[float, str]] | None]:
            async with sem:
                try:
                    return e, await self.dialogue(server, str(e["ratingKey"]))
                except Exception as ex:
                    log.info("scenes: no dialogue for %s: %s", e.get("ratingKey"), ex)
                    return e, None
        got = await asyncio.gather(*(one(e) for e in episodes))
        hits = [(e, h) for e, cues in got if cues and (h := find_quote(cues, quote))]
        missing = sum(1 for _, cues in got if not cues)
        if not hits:
            return None, missing
        e, h = max(hits, key=lambda x: x[1][1])
        return {**e, "near": h[0]}, missing

    async def guide(self, server: Any, show_rk: str, episodes: list[dict[str, Any]]) -> dict[str, str]:
        """TVmaze's summary of each episode (by ratingKey), when it's on; {} when it can't say."""
        if self.tvmaze is None:
            return {}
        try:
            return tvmaze_summaries(episodes, await self.tvmaze.episodes(await server.metadata(show_rk) or {}))
        except Exception as e:
            log.info("scenes: no TVmaze guide: %s", e)
            return {}

    async def pick_episodes(self, show: str, episodes: list[dict[str, Any]], scene: str,
                            guide: dict[str, str] | None = None) -> list[dict[str, Any]]:
        """The episodes of `show` most likely to have the scene, likeliest first (up to 3), from
        what the LLM knows of the show and the episode titles and summaries (Plex's, and TVmaze's
        in `guide` where it says more)."""
        if not self.llm_url or not episodes:
            return []

        def summary(e: dict[str, Any]) -> str:
            mine, theirs = (e.get("summary") or "")[:260], (guide or {}).get(str(e.get("ratingKey")), "")[:260]
            if theirs and SequenceMatcher(None, mine.lower(), theirs.lower()).ratio() < 0.6:
                return f"{mine} / {theirs}" if mine else theirs
            return mine or theirs
        listing = "\n".join(f"S{e.get('parentIndex')}E{e.get('index')} “{e.get('title')}”: {summary(e)}"
                             for e in episodes)[:MAX_CHARS]
        said = await ask_json(self.http, self.llm_url, self.llm_model, max_tokens=150, timeout=90, prompt=(
            f"Which episode of {show} has this: “{scene}”?\n"
            "First recall it from what you know about the show (a famous line or moment: its episode title), then "
            "check the summaries below. If you're not sure, give your best guess.\n"
            'Answer only with JSON: {"episodes": [{"title": "the episode\'s title", "season": n, "episode": n}, ...]}, '
            "the likeliest first, up to 3.\n\n"
            f"The episodes they have, each with its summary:\n{listing}")) or {}
        picks = said.get("episodes") if isinstance(said.get("episodes"), list) else [said]
        out: list[dict[str, Any]] = []
        for p in picks[:3]:
            e = episode_named(episodes, p) if isinstance(p, dict) else None
            if e is not None and e not in out:
                out.append(e)
        return out

    async def _ask_bazarr(self, server: Any, meta: dict[str, Any], arrs: dict[str, Any]) -> bool:
        """Bazarr, for this movie (by Radarr's id) or episode (by Sonarr's): True if asked."""
        if self.bazarr is None:
            return False
        if meta.get("type") == "movie" and arrs.get("movie") and (tmdb := tmdb_id(meta)):
            movie = await arrs["movie"].have(tmdb)
            if movie:
                await self.bazarr.download(movie["id"])
                return True
        if meta.get("type") == "episode" and arrs.get("show") and meta.get("grandparentRatingKey"):
            show = await server.metadata(str(meta["grandparentRatingKey"])) or {}
            series = await arrs["show"].have(tvdb) if (tvdb := tvdb_id(show)) else None
            if series:
                ep = next((e for e in await arrs["show"].episodes(series["id"])
                           if e.get("seasonNumber") == meta.get("parentIndex") and e.get("episodeNumber") == meta.get("index")), None)
                if ep:
                    await self.bazarr.download_episode(series["id"], ep["id"])
                    return True
        return False

    async def dialogue(self, server: Any, rk: str, arrs: dict[str, Any] | None = None,
                       on_fetch: Any = None) -> list[tuple[float, str]] | None:
        """A movie's or episode's dialogue with times: kept, or from Plex, or fetched by Bazarr
        first. `arrs`: Radarr/Sonarr by kind ("movie", "show"), to find Bazarr's ids. `on_fetch`:
        called (awaited) when Bazarr has to fetch subtitles, the slow part."""
        meta = await server.metadata(rk)
        if not meta:
            return None
        cache = self.cache_dir / f"{rk}-{part_id(meta)}.json"  # a new file (an upgrade): read again
        if cache.exists():
            return [tuple(c) for c in json.loads(cache.read_text())]  # type: ignore[misc]
        st = english_text_file(meta)
        if st is None and on_fetch is not None and self.bazarr is not None:
            await on_fetch()
        if st is None and await self._ask_bazarr(server, meta, arrs or {}):
            log.info("scenes: no text subtitles for %s; asked Bazarr", meta.get("title"))
            loop = asyncio.get_running_loop()
            until = loop.time() + self.wait_s
            while st is None and loop.time() < until:
                await asyncio.sleep(3)
                await server.refresh_item(rk)
                await asyncio.sleep(2)
                st = english_text_file(await server.metadata(rk) or {})
        if st is None:
            return None
        cues = parse_subtitles(await server.stream_text(st["key"]))
        if cues:
            self.cache_dir.mkdir(parents=True, exist_ok=True)
            cache.write_text(json.dumps(cues))
        return cues or None

    async def find(self, cues: list[tuple[float, str]], title: str, year: Any, scene: str, about: str = "",
                   not_at: list[float] | None = None, maybe_not_here: bool = False, note: str = "",
                   near: float | None = None) -> dict[str, Any] | None:
        """Where `scene` starts: {"at": seconds to play from, "line": its first line} or None.
        `about`: the plot and who plays whom ("Leonardo DiCaprio as Kid"), so actors' names in
        what was said mean the characters in the dialogue. `not_at`: times already tried and wrong.
        `maybe_not_here`: one of a few likely episodes, so None when it isn't in this one. `note`:
        what they said when the last try was wrong ("it's closer to the beginning"). `near`: where the
        line they quoted is said; the scene starts at or before it."""
        if not self.llm_url:
            return None
        runtime = clock(cues[-1][0]) if cues else "?"
        if not_at:  # it can't pick near a wrong try again if it doesn't see it
            cues = [c for c in cues if all(abs(c[0] - t) > NOT_NEAR_S for t in not_at)]
        wrong = ("They said the scene at " + ", ".join(clock(t) for t in not_at) + " was the wrong one"
                 + (f", in these words: “{note}”" if note else "") + ". Pick a different scene, not one within a few "
                 "minutes of that, and follow what they said about where it is.\n") if not_at else ""
        ask = (f"{title}{f' ({year})' if year else ''}, about {runtime} long.\n{about.strip()}\n\n"
               "Below is its dialogue, each line with the time it's said (H:MM:SS).\n"
               f"Where does this scene start: “{scene}”?\n{wrong}"
               + (f"The line they quoted is said at {clock(near)}: give where its lead-up begins, at most a minute and a "
                  "half before that.\n" if near is not None else "")
               + 
               "Actors' names mean the characters they play. What they said came through speech-to-text: a word that "
               "doesn't fit this story may be a mishearing of one that sounds like it (\"sign\" for \"sun\"). "
               "Use what you know about it together with the dialogue. "
               "Give the time the scene begins: its first line, including the lead-up (a duel starts with the standoff, "
               "not the shot; a rant with what sets it off), not the moment itself. "
               + ("If it isn't in this dialogue at all, say so.\n" if maybe_not_here else "If you're not sure, give your best guess.\n")
               + 'Answer only with JSON: {"start": "H:MM:SS", "first_line": "that line, word for word"}'
               + (', or {"start": null} if this isn\'t the episode with that scene' if maybe_not_here else "")
               + ".\n\n" + transcript(cues))
        said = await ask_json(self.http, self.llm_url, self.llm_model, ask, max_tokens=400, timeout=90,
                              system="You find moments in movies and TV episodes from their dialogue.") or {}
        start = _seconds(said.get("start")) if said.get("start") is not None else None
        if start is None:
            if near is None:
                return None
            start = near - QUOTE_LEAD_IN_S
        at = settle(cues, start, said.get("first_line"))
        if near is not None and not near - QUOTE_SCENE_S <= at <= near:  # too far off: the quote is the truth
            back = max(0.0, near - QUOTE_LEAD_IN_S)
            at = next((t for t, _ in cues if t >= back), back)  # on a line's start
        line = next((w for t, w in cues if t >= at - 0.5), said.get("first_line") or "")
        return {"at": max(0.0, at - LEAD_IN_S), "line": line}
