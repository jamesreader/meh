"""Questions about what's on (James, 2026-12-19: "ask the agent questions about the movie or show
... and have it search and discuss", and a button for who's on screen: "Not everyone (the sun dude
for instance) is in the cast"). The voice agent's looking tools for that, one place for each:

- about: a title's details, its whole cast (who plays whom) and, for what's playing, the dialogue
  of the last few minutes up to now. Nothing said after now: no spoilers.
- look_up: Wikipedia, for what the library doesn't know (a true story? where it was filmed? the
  song?).
- on_screen: the picture on the TV right now, looked at by the vision model together with the
  cast list and the lines just said, to tell who's there.
- story: what happened, told from the whole dialogue (James, 2026-12-20: "sometimes I put a movie
  on and I don't pay attention to it, and at the end I still want to know what the fuck
  happened"): the whole story, or only so far in what's playing.
"""

from __future__ import annotations

import asyncio
import base64
import logging
import re
import shutil
import tempfile
from pathlib import Path
from typing import Any

import httpx

from ..llm import chat
from ..scenes import part_id
from .resolve import up_next

log = logging.getLogger(__name__)

CAST_MAX = 100
DIALOGUE_S = 600.0  # the last ten minutes of dialogue, for "what did he just say" and "why is she..."
DIALOGUE_CHARS = 5000
LATELY_S = 90.0  # the lines just said, for who's on screen
FRAME_WIDTH = 1280
WIKI = "https://en.wikipedia.org/w/api.php"
WIKI_CHARS = 4000
UA = {"User-Agent": "MEH. home media center (https://github.com/jamesreader/meh)"}
STORY_CHARS = 160_000  # a feature's whole dialogue is ~40-80k characters
STORY_MARK_S = 300.0  # a time mark every five minutes, for the order and the pace of it
STORY_END = 0.9  # past this much of what's playing (the end, the credits), "what happened" is all of it

STORY = """{what}, {runtime} long.
Who plays whom: {cast}
What the library says it's about: {summary}

Below is its dialogue from the subtitles{upto}, with the time every five minutes.

They had it on without really paying attention, and want to know what happened. {ask} {careful}
Tell it the way you'd tell a friend on the couch: plain spoken sentences, no lists, headings, markdown or quotes from the dialogue. Use the characters' names. Go by the dialogue: the summary is only to get your bearings. Where the dialogue leaves something unclear, say what it points to rather than making it up.

{dialogue}"""
STORY_ALL = ("Tell the whole story, start to finish, including how it ends and where that leaves the main characters, "
             "in 5 to 7 short sentences (about 150 words).")
STORY_SO_FAR = ("Tell the story so far, up to where they are now ({at}), in 4 to 6 short sentences (about 120 words). "
                "Nothing after that: don't say or guess what comes next.")
STORY_CAREFUL = ("Only say what the dialogue shows happening: who dies, who is captured, who betrays whom only when "
                 "the dialogue makes it plain.")

ON_SCREEN = """This is the picture on the TV right now: {what}, at {at}.
Who plays whom: {cast}
The lines said just before:
{lines}
{ask}Go by what you can see in the picture only, using the list above for names: what people look like, what they wear and do, and what was just said. If you can't tell who someone is, describe them instead. Two short sentences at most, no lists."""
WHO = "Say who is on screen: the characters you can see and the actors who play them.\n"
ASKED = "They asked: “{question}”. Answer that about this picture. If nobody like that is in it, say so and say who is.\n"


def clock(s: float) -> str:
    s = max(0, int(s))
    return f"{s // 3600}:{s % 3600 // 60:02d}:{s % 60:02d}" if s >= 3600 else f"{s // 60}:{s % 60:02d}"


def cast_of(meta: dict[str, Any], limit: int = CAST_MAX) -> list[str]:
    """Who plays whom ("Anthony Carrigan as Metamorpho"), everyone the library lists."""
    return [f"{r['tag']} as {r['role']}" if r.get("role") else r["tag"]
            for r in (meta.get("Role") or [])[:limit] if r.get("tag")]


def story_dialogue(cues: list[tuple[float, str]], until: float | None = None) -> str:
    """The dialogue to tell a story from: every line up to `until`, with the time every five minutes."""
    out, mark, size = [], -1, 0
    for t, words in cues:
        if until is not None and t > until:
            break
        if int(t // STORY_MARK_S) != mark:
            mark = int(t // STORY_MARK_S)
            out.append(f"[{clock(t)}]")
        size += len(words) + 1
        if size > STORY_CHARS:
            break
        out.append(words)
    return "\n".join(out)


def lines_before(cues: list[tuple[float, str]], at_s: float, span_s: float, chars: int) -> str:
    """The dialogue in the `span_s` before `at_s`, with times, newest kept when it's long."""
    got = [f"{clock(t)} {text}" for t, text in cues if at_s - span_s <= t <= at_s]
    out: list[str] = []
    for line in reversed(got):
        if out and sum(len(x) + 1 for x in out) + len(line) > chars:  # the newest line always
            break
        out.append(line)
    return "\n".join(reversed(out))


class Knowledge:
    def __init__(self, d: Any):
        self.d = d

    def _playing(self) -> Any:
        s = getattr(self.d, "session", None)
        return s if s is not None and not s.ended else None

    async def _meta(self, rk: str) -> dict[str, Any]:
        """A title's metadata; an episode also gets its show's cast (the regulars)."""
        server = self.d.server
        meta = await server.metadata(rk) or {}
        if meta.get("grandparentRatingKey"):
            show = await server.metadata(str(meta["grandparentRatingKey"])) or {}
            meta = {**meta, "Role": (meta.get("Role") or []) + (show.get("Role") or []),
                    "show_summary": show.get("summary")}
        return meta

    async def _dialogue(self, rk: str) -> list[tuple[float, str]]:
        scenes = getattr(self.d, "scenes", None)
        if scenes is None:
            return []
        try:
            return await scenes.dialogue(self.d.server, rk, getattr(getattr(self.d, "reclinarr", None), "arrs", None) or {}) or []
        except Exception as e:
            log.info("knowledge: no dialogue for %s: %s", rk, e)
            return []

    async def _title(self, a: dict[str, Any]) -> str:
        """The library item asked about: by id, else by title (a show's season and episode too, else
        its episode that's playing), else what's playing. "" if none."""
        s = self._playing()
        playing = str(s.rating_key) if s is not None and (s.item or {}).get("source") != "youtube" else ""
        rk = str(a.get("id") or "")
        if not rk and a.get("title") and self.d.server is not None:
            res = await self.d.server.search(str(a["title"]), 5)
            hits = [x for h in res.get("hubs", []) if h["id"] in ("movie", "show") for x in h["items"]]
            if hits and hits[0].get("type") == "show":
                show = str(hits[0]["id"])
                if a.get("season") is not None and a.get("episode") is not None:
                    ep = up_next(await self.d.server.all_leaves(show), a.get("season"), a.get("episode"))
                    rk = str(ep["ratingKey"]) if ep else show
                elif playing and str((s.item or {}).get("grandparent_id") or "") == show:
                    rk = playing
                else:
                    rk = show
            elif hits:
                rk = str(hits[0]["id"])
        return rk or playing

    async def about(self, a: dict[str, Any]) -> dict[str, Any]:
        """A title (by id or title, else what's playing): what the library knows, and for what's
        playing, where they are and what's been said lately."""
        s = self._playing()
        if not a.get("id") and not a.get("title") and s is not None and (s.item or {}).get("source") == "youtube":
            it = s.item or {}
            return {"youtube_video": it.get("title"), "channel": it.get("channel"),
                    "about": (it.get("summary") or it.get("description") or "")[:1500]}
        rk = await self._title(a)
        if not rk or self.d.server is None:
            return {"error": "nothing playing, and no title to look up"}
        meta = await self._meta(rk)
        if not meta:
            return {"error": "the library doesn't have that"}
        out: dict[str, Any] = {}
        cues: list[tuple[float, str]] = []
        if s is not None and str(s.rating_key) == rk:  # where they are, and what was just said, first
            at = s.position_ms / 1000
            out["playing_now_at"] = f"{clock(at)} of {clock(s.duration_ms / 1000)}"
            if cues := await self._dialogue(rk):
                out["just_said"] = lines_before(cues, at, LATELY_S, 800) or "(nothing in the last minute and a half)"
            out["note"] = ("just_said is the last minute and a half, newest line last: \"what did he just say\" is there. "
                           "The dialogue stops at now on purpose: don't tell them what happens later unless they ask.")
        out.update({
            "title": meta.get("grandparentTitle") or meta.get("title"),
            "episode": (f"season {meta.get('parentIndex')} episode {meta.get('index')}: {meta.get('title')}"
                        if meta.get("grandparentTitle") else None),
            "year": meta.get("year"), "tagline": meta.get("tagline"), "summary": meta.get("summary"),
            "show_summary": meta.get("show_summary"),
            "genres": [g["tag"] for g in meta.get("Genre") or []],
            "directed_by": [g["tag"] for g in meta.get("Director") or []],
            "written_by": [g["tag"] for g in meta.get("Writer") or []],
            "studio": meta.get("studio"), "rated": meta.get("contentRating"),
            "cast": cast_of(meta),
        })
        if cues and s is not None:
            out["dialogue_last_ten_minutes"] = lines_before(cues, s.position_ms / 1000, DIALOGUE_S, DIALOGUE_CHARS)
        return {k: v for k, v in out.items() if v}

    async def story(self, a: dict[str, Any], llm_url: str, model: str) -> dict[str, Any]:
        """What happened in a movie or episode (by id or title, else what's playing), told by the LLM
        from its whole dialogue. scope "so_far": only up to where they are in what's playing; "all":
        the whole story. Left out: so far, unless they're at the end of it (or it isn't playing).
        The whole story is kept, so asking again is instant."""
        s = self._playing()
        if not a.get("id") and not a.get("title") and s is not None and (s.item or {}).get("source") == "youtube":
            return {"error": "that's a YouTube video: there's no dialogue to tell its story from"}
        rk = await self._title(a)
        if not rk or self.d.server is None:
            return {"error": "nothing playing, and no title to tell the story of"}
        meta = await self._meta(rk)
        if not meta:
            return {"error": "the library doesn't have that"}
        if meta.get("type") == "show":
            return {"error": f"which episode of {meta.get('title')}? Say the season and episode"}
        here = s is not None and str(s.rating_key) == rk
        at = s.position_ms / 1000 if here else None
        scope = a.get("scope") or ("so_far" if here and s.position_ms < STORY_END * (s.duration_ms or 1) else "all")
        so_far = scope == "so_far" and here
        cache = self._story_cache(rk, meta)
        if not so_far and cache is not None and cache.exists():
            return {"story": cache.read_text()}
        cues = await self._dialogue(rk)
        if not cues:
            return {"error": "it has no subtitles to tell the story from"}
        what = (f"{meta.get('grandparentTitle')} season {meta.get('parentIndex')} episode {meta.get('index')}, “{meta.get('title')}”"
                if meta.get("grandparentTitle") else f"The movie {meta.get('title')}" + (f" ({meta['year']})" if meta.get("year") else ""))
        ask = STORY.format(
            what=what, runtime=clock((meta.get("duration") or 0) / 1000 or cues[-1][0]),
            cast="; ".join(cast_of(meta)) or "(not known)",
            summary=" ".join(x for x in (meta.get("show_summary"), meta.get("summary")) if x) or "(none)",
            upto=f", up to now ({clock(at)})" if so_far else "",
            ask=STORY_SO_FAR.format(at=clock(at)) if so_far else STORY_ALL, careful=STORY_CAREFUL,
            dialogue=story_dialogue(cues, at if so_far else None))
        # thinking first: with it, Dune's story came out tighter and with fewer things that never happened
        # (16 s against 12 s without, from 36k characters of dialogue)
        msg = await chat(self.d.http, llm_url, {
            "model": model, "temperature": 0, "max_tokens": 6000, "chat_template_kwargs": {"enable_thinking": True},
            "messages": [{"role": "system", "content": "You retell movies and TV episodes from their dialogue."},
                         {"role": "user", "content": ask}]}, timeout=180)
        told = re.sub(r"<think>.*?(</think>|$)", "", msg.get("content") or "", flags=re.S | re.I)
        told = re.sub(r"[*_#`]+", "", told)
        told = re.sub(r"\s*\n+\s*", " ", told).strip()
        if not told:
            return {"error": "couldn't put the story together"}
        if not so_far and cache is not None:
            cache.parent.mkdir(parents=True, exist_ok=True)
            cache.write_text(told)
        log.info("knowledge: told the story of %s (%s, %d characters of dialogue)", what, "so far" if so_far else "all",
                 len(ask))
        return {"story": told}

    def _story_cache(self, rk: str, meta: dict[str, Any]) -> Path | None:
        scenes = getattr(self.d, "scenes", None)
        return scenes.cache_dir / f"{rk}-{part_id(meta)}-story.txt" if scenes is not None else None

    async def look_up(self, query: str) -> dict[str, Any]:
        """Wikipedia: the best article for `query`, cut to the paragraphs that match it best."""
        http = self.d.http
        r = await http.get(WIKI, headers=UA, timeout=10, params={
            "action": "query", "list": "search", "srsearch": query, "srlimit": 3, "format": "json"})
        r.raise_for_status()
        hits = r.json().get("query", {}).get("search", [])
        if not hits:
            return {"found": "nothing on Wikipedia"}
        title = hits[0]["title"]
        r = await http.get(WIKI, headers=UA, timeout=10, params={
            "action": "query", "prop": "extracts", "explaintext": 1, "titles": title, "format": "json", "redirects": 1})
        r.raise_for_status()
        pages = r.json().get("query", {}).get("pages", {})
        text = next(iter(pages.values()), {}).get("extract") or ""
        return {"article": title, "text": best_paragraphs(text, query, WIKI_CHARS),
                "other_articles": [h["title"] for h in hits[1:]]}

    async def on_screen(self, llm_url: str, model: str, question: str = "") -> str:
        """Who's on the TV right now, from the picture, the cast and the lines just said; or the
        answer to their own question about the picture ("who's the woman with the dark hair?")."""
        s = self._playing()
        if s is None:
            return "Nothing's playing."
        it = s.item or {}
        at = s.position_ms / 1000
        if it.get("source") == "youtube":
            what, cast, lines = f"the YouTube video “{it.get('title')}” ({it.get('channel') or 'YouTube'})", "(a YouTube video: no cast list)", ""
        else:
            meta = await self._meta(str(s.rating_key))
            what = (f"{meta.get('grandparentTitle')} season {meta.get('parentIndex')} episode {meta.get('index')}"
                    if meta.get("grandparentTitle") else f"the movie {meta.get('title')} ({meta.get('year')})")
            cast = "; ".join(cast_of(meta)) or "(not known)"
            lines = lines_before(await self._dialogue(str(s.rating_key)), at, LATELY_S, 1500)
        frame = await self.frame()
        if frame is None:
            return "Couldn't grab the picture."
        msg = await chat(self.d.http, llm_url, {"model": model, "temperature": 0, "max_tokens": 200, "messages": [
            {"role": "user", "content": [
                {"type": "image_url", "image_url": {"url": "data:image/jpeg;base64," + base64.b64encode(frame).decode()}},
                {"type": "text", "text": ON_SCREEN.format(what=what, at=clock(at), cast=cast, lines=lines or "(none)",
                                                         ask=ASKED.format(question=question) if question else WHO)},
            ]}]}, timeout=60)
        answer = re.sub(r"<think>.*?(</think>|$)", "", msg.get("content") or "", flags=re.S | re.I).strip()
        return answer or "Couldn't tell who that is."

    async def frame(self) -> bytes | None:
        """The video's current picture (no subtitles or menus), as a JPEG at most FRAME_WIDTH wide.
        mpv's own screenshot where it works; where it doesn't (the TV's native player draws through
        libmpv and refuses), ffmpeg pulls the same second from the same file or stream (~1 s)."""
        with tempfile.TemporaryDirectory(prefix="meh-frame-") as tmp:
            raw, small = Path(tmp) / "frame.jpg", Path(tmp) / "small.jpg"
            shot = await self._screenshot(raw)
            if not shutil.which("ffmpeg"):
                return raw.read_bytes() if shot else None
            if shot:
                src = ["-i", str(raw)]
            else:
                try:
                    path, at = await self.d.mpv.get("path"), await self.d.mpv.get("time-pos")
                except Exception as e:
                    log.warning("knowledge: nothing to grab a frame from: %s", e)
                    return None
                if not path or at is None:
                    return None
                src = ["-ss", f"{float(at):.3f}", "-i", str(path), "-frames:v", "1"]
            proc = await asyncio.create_subprocess_exec(
                "ffmpeg", "-nostdin", "-v", "error", "-y", *src,
                "-vf", f"scale='min({FRAME_WIDTH},iw)':-2", "-q:v", "4", str(small),
                stdout=asyncio.subprocess.DEVNULL, stderr=asyncio.subprocess.PIPE)
            try:
                _, err = await asyncio.wait_for(proc.communicate(), 30)
            except TimeoutError:
                proc.kill()
                log.warning("knowledge: grabbing the frame took too long")
                return None
            if (not small.exists() or not small.stat().st_size) and src[1] == str(raw):
                return raw.read_bytes()  # mpv's own picture, just not made smaller
            if not small.exists() or not small.stat().st_size:
                log.warning("knowledge: no frame: %s", (err or b"").decode(errors="replace")[-200:])
                return None
            return small.read_bytes()

    async def _screenshot(self, out: Path) -> bool:
        try:
            await self.d.mpv.command("screenshot-to-file", str(out), "video", timeout=10)
        except Exception:
            return False
        for _ in range(20):  # mpv writes it in the background
            if out.exists() and out.stat().st_size:
                return True
            await asyncio.sleep(0.1)
        return False

def best_paragraphs(text: str, query: str, chars: int) -> str:
    """The article's opening plus the paragraphs sharing the most words with the query, in order."""
    text = re.sub(r"^=+\s*([^=\n]+?)\s*=+\s*$", r"[\1]", text, flags=re.M)  # "== Production ==" -> "[Production]"
    paras = [p.strip() for p in re.split(r"\n\s*\n", text) if p.strip() and not re.fullmatch(r"\[[^\]]+\]", p.strip())]
    if not paras:
        return ""
    words = {w for w in re.findall(r"[a-z0-9']+", query.lower()) if len(w) > 3}

    def score(p: str) -> int:
        low = p.lower()
        return sum(low.count(w) for w in words)
    keep = {0}
    used = len(paras[0])
    for i in sorted(range(1, len(paras)), key=lambda i: -score(paras[i])):
        if score(paras[i]) == 0 or used + len(paras[i]) > chars:
            continue
        keep.add(i)
        used += len(paras[i])
    return "\n\n".join(paras[i] for i in sorted(keep))[:chars]
