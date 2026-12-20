"""Questions about what's on (James, 2026-12-19: "ask the agent questions about the movie or show
... and have it search and discuss", and a button for who's on screen: "Not everyone (the sun dude
for instance) is in the cast"). The voice agent's looking tools for that, one place for each:

- about: a title's details, its whole cast (who plays whom) and, for what's playing, the dialogue
  of the last few minutes up to now. Nothing said after now: no spoilers.
- look_up: Wikipedia, for what the library doesn't know (a true story? where it was filmed? the
  song?).
- on_screen: the picture on the TV right now, looked at by the vision model together with the
  cast list and the lines just said, to tell who's there.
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

log = logging.getLogger(__name__)

CAST_MAX = 100
DIALOGUE_S = 600.0  # the last ten minutes of dialogue, for "what did he just say" and "why is she..."
DIALOGUE_CHARS = 5000
LATELY_S = 90.0  # the lines just said, for who's on screen
FRAME_WIDTH = 1280
WIKI = "https://en.wikipedia.org/w/api.php"
WIKI_CHARS = 4000
UA = {"User-Agent": "MEH. home media center (https://github.com/jamesreader/meh)"}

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

    async def about(self, a: dict[str, Any]) -> dict[str, Any]:
        """A title (by id, else what's playing): what the library knows, and for what's playing,
        where they are and what's been said lately."""
        s = self._playing()
        rk = str(a.get("id") or "")
        if not rk and s is not None:
            if (s.item or {}).get("source") == "youtube":
                it = s.item or {}
                return {"youtube_video": it.get("title"), "channel": it.get("channel"),
                        "about": (it.get("summary") or it.get("description") or "")[:1500]}
            rk = str(s.rating_key)
        if not rk and a.get("title"):
            res = await self.d.server.search(str(a["title"]), 5)
            hits = [x for h in res.get("hubs", []) if h["id"] in ("movie", "show") for x in h["items"]]
            rk = str(hits[0]["id"]) if hits else ""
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
