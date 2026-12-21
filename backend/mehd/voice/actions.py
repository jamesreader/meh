"""Doing what was said, on the daemon: play, open, get, search, Trailer Park, transport, the TV.

Each action returns {"reply": what the bubble says, "go": where the UI should go or None}.
Nothing is added to Radarr/Sonarr by voice: "get me X" opens X's page with Get It in focus, one
press away (and that press has its Undo)."""

import asyncio
import contextlib
import logging
from typing import Any

import httpx

from ..drive import SendError
from ..google import NotSignedIn
from ..playback import Cancelled
from ..player.mpv import MpvError
from ..reclinarr.service import best_match
from ..scenes import about, find_quote, quote_of
from ..titles import TitleKey
from .agent import clock, now_line
from .intent import rules
from .knowledge import Knowledge
from .resolve import best_title, norm, sounds_like, up_next

log = logging.getLogger(__name__)

VOLUME_GAP_S = 0.12


def _at(i: dict[str, Any]) -> int | None:
    """"from the 15-minute mark": the agent's start_at_seconds, as the player's at_ms."""
    s = i.get("start_at_seconds")
    return int(float(s) * 1000) if isinstance(s, (int, float, str)) and str(s).replace(".", "", 1).isdigit() else None


def _from(i: dict[str, Any]) -> str:
    ms = _at(i)
    return f" from {clock(ms)}" if ms else ""


def _span(s: float) -> str:
    """90 -> "1 minute 30 seconds", 4500 -> "1 hour 15 minutes"."""
    s = int(round(s))
    parts = [(s // 3600, "hour"), (s % 3600 // 60, "minute"), (s % 60, "second")]
    return " ".join(f"{n} {u}{'s' if n != 1 else ''}" for n, u in parts if n) or "0 seconds"


def _name(t: dict[str, Any]) -> str:
    return f"{t.get('title')}" + (f" ({t['year']})" if t.get("year") else "")


class VoiceActions:
    def __init__(self, d: Any):
        self.d = d  # the Daemon
        self._videos: dict[str, dict[str, Any]] = {}  # YouTube videos the agent has looked at, by id
        self.doing: Any = None  # set by the voice service: tells the screen what a long step is doing
        self.knowledge = Knowledge(d)  # questions about what's on

    async def _doing(self, what: str) -> None:
        if self.doing is not None:
            await self.doing(what)

    async def __call__(self, intent: dict[str, Any], heard: str) -> dict[str, Any]:
        act = intent.get("action") or "unknown"
        fn = getattr(self, f"do_{act}", None)
        if fn is None:
            return {"reply": f"Not sure what to do with “{heard}”.", "go": None}
        try:
            return await fn(intent, heard)
        except (OSError, MpvError) as e:
            log.warning("voice: the player didn't start: %s", e)
            return {"reply": "The player didn't start.", "go": None}
        except Cancelled:  # Back on the loading screen
            return {"reply": "Stopped.", "go": None}

    async def hints(self, heard: str) -> list[str]:
        """Library titles that sound like the title in what was said, for the LLM."""
        words = rules(heard)
        name = words.get("title") or words.get("query")
        if not name or self.d.index is None:
            return []
        try:
            await self.d.index.ensure()
        except Exception:
            return []
        return [f"{t['title']} ({t['kind']}{', ' + str(t['year']) if t.get('year') else ''})" for t in sounds_like(self.d.index.titles, name)]

    # ---- for the voice agent: what's on, and looking things up ----------------------------------

    def context(self) -> str:
        """What's on now, in a line or two, so "this" and "the movie" mean something."""
        s = self._session()
        if s is None:
            return f"{now_line()} Nothing is playing."
        snap, it = s.snapshot(), s.item or {}
        if it.get("source") == "youtube":
            what = f"the YouTube video “{it.get('title')}” ({it.get('channel') or 'YouTube'})"
        elif it.get("type") == "episode":
            what = (f"{it.get('title')} season {it.get('parent_index')} episode {it.get('index')}, "
                    f"“{it.get('episode_title')}”")
        else:
            what = f"the movie {it.get('title')}" + (f" ({it['year']})" if it.get("year") else "")
        at = f" at {clock(snap['position_ms'])} of {clock(snap['duration_ms'])}" if snap.get("duration_ms") else ""
        about = f" About it: {it['summary'][:300]}" if it.get("summary") else ""
        return f"{now_line()} Playing {what}{at}{', paused' if snap.get('paused') else ''}.{about}"

    async def look(self, name: str, a: dict[str, Any]) -> Any:
        """The agent's looking tools: titles in the library, videos on YouTube."""
        if name == "find_youtube":
            found = await self.d.youtube.search(str(a.get("query") or ""), limit=8)
            self._videos.update({v["id"]: v for v in found})
            return [{"id": v["id"], "title": v.get("title"), "channel": v.get("channel"),
                     "minutes": round((v.get("duration_ms") or 0) / 60000)} for v in found]
        if name == "find_titles":
            return await self._find_titles(a)
        if name == "about":
            return await self.knowledge.about(a)
        if name == "sending":
            return self._sending()
        if name == "look_up":
            return await self.knowledge.look_up(str(a.get("query") or ""))
        if name == "on_screen":
            settings = getattr(self.d, "settings", None)
            return {"answer": await self.knowledge.on_screen(settings.llm_url, settings.llm_model, str(a.get("question") or ""))}
        if name == "story":
            settings = getattr(self.d, "settings", None)
            return await self.knowledge.story(a, settings.llm_url, settings.llm_model)
        return {"error": f"no tool {name}"}

    async def _find_titles(self, a: dict[str, Any]) -> Any:
        server = self.d.server
        if server is None:
            return {"error": "Plex isn't linked"}
        kind = a.get("kind") if a.get("kind") in ("movie", "show") else None
        found: list[dict[str, Any]] = []
        if a.get("query"):
            res = await server.search(str(a["query"]), 20)
            for hub in res.get("hubs", []):
                if hub["id"] in ("movie", "show") and kind in (None, hub["id"]):
                    found += hub["items"]
            for p in res.get("people", [])[:2]:  # an actor or director: what the library has with them
                found += [x for x in await server.person_items(p["id"]) if kind in (None, x.get("type"))]
        else:
            decade = int(a["decade"]) // 10 * 10 if str(a.get("decade") or "").isdigit() else None
            for sec in await server.sections():
                if kind not in (None, sec["type"]):
                    continue
                group = value = None
                if a.get("genre"):
                    want = str(a["genre"]).lower()
                    genres = await server.section_groups(sec["id"], "genre")
                    g = (next((g for g in genres if g["title"].lower() == want), None)
                         or next((g for g in genres if want in g["title"].lower() or g["title"].lower() in want), None))
                    if g is None:
                        continue
                    group, value = "genre", g["id"]
                elif decade:
                    group, value = "decade", str(decade)
                page = await server.section_items(sec["id"], size=40, sort="random", unwatched=bool(a.get("unwatched")),
                                                  group=group, value=value)
                found += [x for x in page["items"] if not (decade and a.get("genre")) or decade <= (x.get("year") or 0) < decade + 10]
        if a.get("unwatched"):
            found = [x for x in found if not x.get("watched")]
        seen: set[str] = set()
        out = []
        for x in found:
            if x["id"] in seen:
                continue
            seen.add(x["id"])
            out.append({"id": x["id"], "title": x.get("title"), "year": x.get("year"), "kind": x.get("type"),
                        "watched": bool(x.get("watched")), "about": (x.get("summary") or "")[:160]})
        return out[:15] or {"found": "nothing"}

    # ---- the player and the TV ---------------------------------------------------------------

    def _session(self):
        s = self.d.session
        return s if s is not None and not s.ended else None

    async def do_pause(self, i, heard):
        if not self._session():
            return {"reply": "Nothing's playing.", "go": None}
        await self.d.mpv.set("pause", True)
        return {"reply": "Paused.", "go": None}

    async def do_resume(self, i, heard):
        if not self._session():
            return {"reply": "Nothing's playing.", "go": None}
        await self.d.mpv.set("pause", False)
        return {"reply": "Playing.", "go": None}

    async def do_stop(self, i, heard):
        if not self._session():
            return {"reply": "Nothing's playing.", "go": None}
        await self.d.stop_playback()
        return {"reply": "Stopped.", "go": None}

    async def do_seek(self, i, heard):
        if not self._session():
            return {"reply": "Nothing's playing.", "go": None}
        if isinstance(i.get("to_seconds"), (int, float)):  # "go to the 45 minute mark", "start it over"
            to = max(0.0, float(i["to_seconds"]))
            await self.d.mpv.seek(to, "absolute")
            return {"reply": "From the beginning." if to == 0 else f"To {clock(int(to * 1000))}.", "go": None}
        n = float(i.get("seconds") or 0)
        await self.d.mpv.seek(n)
        return {"reply": f"{'Ahead' if n > 0 else 'Back'} {_span(abs(n))}.", "go": None}

    async def do_skip(self, i, heard):
        s = self._session()
        if not s:
            return {"reply": "Nothing's playing.", "go": None}
        if getattr(s, "trailer_park", None) is not None or self.d.park is not None:
            await self.d.mpv.seek(100, "absolute-percent")
            return {"reply": "Next trailer.", "go": None}
        if await s.skip():
            return {"reply": "Skipped.", "go": None}
        return {"reply": "Nothing to skip right now.", "go": None}

    async def do_next(self, i, heard):
        s = self._session()
        if not s:
            return {"reply": "Nothing's playing.", "go": None}
        park = self.d.park is not None
        nxt = await self.d.skip_to(-1 if i.get("action") == "previous" else 1)
        if park:
            return {"reply": "Next trailer.", "go": None}
        if not nxt:
            return {"reply": "There's nothing before this one." if i.get("action") == "previous" else "That's the last one.",
                    "go": None}
        return {"reply": f"Playing {nxt.get('title') or 'the next one'}.", "go": None}

    do_previous = do_next

    async def do_volume(self, i, heard):
        if self.d.tv is None:
            return {"reply": "There's no TV set up to turn up (MEH_TV_HOST).", "go": None}
        steps = int(i.get("steps") or 0)
        key = "VolumeUp" if steps > 0 else "VolumeDown"
        for _ in range(abs(steps)):
            await self.d.tv.keypress(key)
            await asyncio.sleep(VOLUME_GAP_S)
        return {"reply": "Louder." if steps > 0 else "Quieter.", "go": None}

    async def do_mute(self, i, heard):
        if self.d.tv is None:
            return {"reply": "There's no TV set up (MEH_TV_HOST).", "go": None}
        await self.d.tv.keypress("VolumeMute")
        return {"reply": "Mute.", "go": None}

    async def do_tv_on(self, i, heard):
        if self.d.tv is None:
            return {"reply": "There's no TV set up (MEH_TV_HOST).", "go": None}
        await self.d.tv.wake_to_input()
        return {"reply": "The TV's on.", "go": None}

    async def do_tv_off(self, i, heard):
        if self.d.tv is None:
            return {"reply": "There's no TV set up (MEH_TV_HOST).", "go": None}
        if self._session():
            await self.d.mpv.set("pause", True)
        await self.d.tv.keypress("PowerOff")
        return {"reply": "Good night.", "go": None}

    async def do_picture(self, i, heard):
        """The TV's picture through its own menu: answer now, change it over the next few seconds."""
        p = self.d.picture
        if p is None:
            return {"reply": "There's no TV set up (MEH_TV_HOST).", "go": None}
        if name := i.get("save_as"):
            known = {k: v for k, v in p.values.items() if k in ("backlight", "brightness")}
            if not known:
                return {"reply": "Set the picture by voice first, then I can remember it.", "go": None}
            self.d.prefs.update(tv_picture_presets={**(self.d.prefs.get("tv_picture_presets") or {}), name: known})
            return {"reply": f"Saved as {name}: " + ", ".join(f"{k} {v}" for k, v in known.items()) + ".", "go": None}
        try:
            await p.check_input()
        except Exception:
            return {"reply": "The TV isn't on MEH.'s input.", "go": None}
        setting, value, delta, preset = i.get("setting"), i.get("value"), i.get("delta"), i.get("preset")
        if preset in p.presets():
            p.background(p.preset(preset))
            return {"reply": "Dimming." if preset == "night" else "Brightening." if preset == "day" else f"{preset.title()}.", "go": None}
        if i.get("screen") in ("darkest", "brightest"):
            p.background(p.set(screen=i["screen"]))
            return {"reply": f"Screen brightness to {i['screen']}.", "go": None}
        if setting in ("backlight", "brightness") and isinstance(value, (int, float)) and 0 <= value <= 100:
            p.background(p.set(**{setting: int(value)}))
            return {"reply": f"{setting.title()} {int(value)}.", "go": None}
        if setting in ("backlight", "brightness") and isinstance(delta, (int, float)) and delta:
            p.background(p.step(setting, int(delta)))
            return {"reply": f"{setting.title()} {'up' if delta > 0 else 'down'}.", "go": None}
        return {"reply": "I didn't catch the picture change.", "go": None}

    async def do_screensaver(self, i, heard):
        return {"reply": "Screensaver.", "go": {"name": "screensaver"}}

    async def do_home(self, i, heard):
        return {"reply": "Home.", "go": {"name": "home"}}

    async def do_back(self, i, heard):
        return {"reply": "", "go": {"name": "back"}}

    # ---- titles ------------------------------------------------------------------------------

    async def _library(self, i) -> dict[str, Any] | None:
        idx = self.d.index
        if idx is None:
            return None
        await idx.ensure()
        return best_title(idx.titles, i.get("title") or "", i.get("year"), i.get("kind"))

    async def _lookup(self, i) -> dict[str, Any] | None:
        """Radarr/Sonarr's idea of the title, with its key and state (play/get/wanted/...)."""
        r = self.d.reclinarr
        if r is None or not r.enabled:
            return None
        name, year, want = i.get("title") or "", i.get("year"), i.get("kind")
        kinds = [k for k in ([want] if want in ("movie", "show") else ["movie", "show"]) if k in r.arrs]

        async def one(kind: str) -> tuple[str, dict[str, Any]] | None:
            try:
                found = await r.arrs[kind].lookup(f"{name} {year or ''}".strip())
            except Exception as e:
                log.warning("voice lookup failed: %s", e)
                return None
            f = best_match(found, name, year)
            return (kind, f) if f and (f.get("tmdbId") if kind == "movie" else f.get("tvdbId")) else None

        hits = [h for h in await asyncio.gather(*(one(k) for k in kinds)) if h]
        if not hits:
            return None
        # a movie and a show with the same name, and nothing said which: the newer one
        kind, f = max(hits, key=lambda h: h[1].get("year") or 0)
        ext = f.get("tmdbId") if kind == "movie" else f.get("tvdbId")
        st = await r.state(TitleKey(kind, "tmdb" if kind == "movie" else "tvdb", str(ext)))
        return {**st, "title": f.get("title"), "year": f.get("year"), "kind": kind}

    async def _play_title(self, t: dict[str, Any], i: dict[str, Any]) -> dict[str, Any]:
        rk = t["id"]
        if t.get("kind") == "show":
            ep: dict[str, Any] | None = None
            if i.get("season") is None:  # what the title page's Play plays: Plex's On Deck
                d = await self.d.server.detail(rk)
                deck = (d or {}).get("on_deck")
                if deck:
                    ep = {"ratingKey": deck["id"], "parentIndex": deck.get("parent_index"), "index": deck.get("index")}
            if ep is None:
                ep = up_next(await self.d.server.all_leaves(rk), i.get("season"), i.get("episode"))
            if ep is None:
                return {"reply": f"Couldn't find that episode of {t['title']}.", "go": {"name": "title", "id": rk}}
            await self.d.play(str(ep["ratingKey"]), resume=True, at_ms=_at(i))
            where = f", season {ep['parentIndex']} episode {ep['index']}" if ep.get("parentIndex") is not None and ep.get("index") is not None else ""
            return {"reply": f"Playing {t['title']}{where}{_from(i)}.", "go": None}
        await self.d.play(rk, resume=True, at_ms=_at(i))
        return {"reply": f"Playing {_name(t)}{_from(i)}.", "go": None}

    async def _by_id(self, rk: str) -> dict[str, Any] | None:
        """A title the agent found (find_titles' id), as _play_title wants it."""
        meta = await self.d.server.metadata(str(rk)) if self.d.server is not None else None
        if not meta:
            return None
        return {"id": str(rk), "title": meta.get("title"), "year": meta.get("year"), "kind": meta.get("type")}

    async def do_play(self, i, heard):
        if i.get("id"):
            t = await self._by_id(i["id"])
            if t is None:
                return {"reply": "Couldn't find that one.", "go": None}
            if t["kind"] == "episode":
                await self.d.play(t["id"], resume=True, at_ms=_at(i))
                return {"reply": f"Playing {t['title']}{_from(i)}.", "go": None}
            return await self._play_title(t, i)
        if not i.get("title"):
            return await self.do_resume(i, heard)
        if self.d.server is None:
            return {"reply": "Plex isn't linked yet.", "go": None}
        if t := await self._library(i):
            return await self._play_title(t, i)
        found = await self._lookup(i)
        if found and found.get("state") == "play" and found.get("id"):
            return await self._play_title({"id": found["id"], "title": found["title"], "year": found.get("year"), "kind": found["kind"]}, i)
        if found:
            return self._not_here(found)
        return {"reply": f"Couldn't find “{i['title']}”. Here's what's close.", "go": {"name": "search", "query": i["title"]}}

    def _not_here(self, found: dict[str, Any]) -> dict[str, Any]:
        state, name = found.get("state"), _name(found)
        reply = {
            "get": f"You don't have {name} yet. OK gets it.",
            "wanted": f"{name} is wanted: it isn't out to get yet.",
            "acquiring": f"{name} is stuck: the copy that came won't do. OK tries another." if found.get("stuck") else f"{name} is on its way.",
            "almost": f"{name} is almost here.",
        }.get(state or "", f"{name}.")
        return {"reply": reply, "go": {"name": "title", "id": found["key"]}}

    async def _scenes_in(self, i: dict[str, Any], scene: str) -> list[dict[str, Any]]:
        """What the scene may be in, likeliest first: [{id, title, year, kind}]. An id, a title (a
        movie; or a show: the episode said, or up to 3 the LLM thinks likely), or with neither,
        what's playing."""
        server, scenes = self.d.server, self.d.scenes
        t = await self._by_id(i["id"]) if i.get("id") else await self._library(i) if i.get("title") else None
        if t is None and not i.get("id") and not i.get("title") and (s := self._session()) and s.item:
            if s.item.get("source") != "youtube":
                t = await self._by_id(s.rating_key)
        if t is None or t["kind"] not in ("show", "movie", "episode"):
            return []
        if t["kind"] == "show":
            eps = await server.all_leaves(t["id"])
            picks: list[dict[str, Any]] = []
            if i.get("season") is not None and i.get("episode") is not None:
                said = up_next(eps, i.get("season"), i.get("episode"))
                picks = [said] if said else []
            elif quote := quote_of(scene):  # a line they quoted: the subtitles say which episode
                await self._doing(f"Looking for that line in {t['title']}…")
                hit, missing = await scenes.quoted_episode(server, eps, quote)
                picks = [hit] if hit else []
                if not hit and missing:  # some had nothing to search: get them for next time
                    with contextlib.suppress(Exception):
                        if await scenes.fetch_show(server, t["id"], getattr(self.d.reclinarr, "arrs", None) or {}):
                            self._fetching = t["title"]
            if not picks:
                await self._doing(f"Working out which episode of {t['title']}…")
                picks = await scenes.pick_episodes(t["title"], eps, scene, await scenes.guide(server, t["id"], eps))
            if not picks:
                self._unsure = f"Couldn't tell which episode of {t['title']} that is. Say the season and episode."
            return [{"id": str(e["ratingKey"]), "kind": "episode", "year": None, "near": e.get("near"),
                     "title": f"{t['title']} season {e.get('parentIndex')} episode {e.get('index')}"} for e in picks]
        if t["kind"] == "episode":
            meta = await server.metadata(t["id"]) or {}
            t["title"] = f"{meta.get('grandparentTitle')} season {meta.get('parentIndex')} episode {meta.get('index')}"
        return [t]

    async def _find_in(self, t: dict[str, Any], scene: str, tried: list[float], maybe_not_here: bool,
                       note: str = "") -> dict[str, Any] | str:
        """Where the scene is in `t` ({at, line}), or why not (a reply)."""
        scenes, server = self.d.scenes, self.d.server
        await self._doing(f"Reading {_name(t)}…")
        cues = await scenes.dialogue(server, t["id"], getattr(self.d.reclinarr, "arrs", None) or {},
                                     on_fetch=lambda: self._doing("Getting its subtitles first…"))
        if not cues:
            return f"{_name(t)} has no subtitles to search, so I can't find scenes in it."
        meta = await server.metadata(t["id"]) or {}
        if meta.get("grandparentRatingKey"):  # an episode: the show's cast too
            show = await server.metadata(str(meta["grandparentRatingKey"])) or {}
            meta = {**meta, "Role": (meta.get("Role") or []) + (show.get("Role") or [])}
        near = t.get("near")
        if near is None and not tried and (quote := quote_of(scene)) and (hit := find_quote(cues, quote)):
            near = hit[0]  # the line they quoted is right there
        found = await scenes.find(cues, t["title"], t.get("year"), scene, about(meta), tried,
                                  maybe_not_here and near is None, note, near)
        return found or f"Couldn't find that scene in {_name(t)}."

    async def do_scene(self, i, heard):
        """A moment in a movie or episode, from its dialogue (scenes.py). wrong: the last pick
        wasn't it, look again in the same one, with what they said about it ("no, the guy who makes
        the sun"); wrong_episode: try the next likely episode."""
        scenes, server = getattr(self.d, "scenes", None), self.d.server
        if scenes is None or server is None:
            return {"reply": "Scene search isn't set up.", "go": None}
        last = getattr(self, "_last_scene", None)
        note = ""
        if (i.get("wrong") or i.get("wrong_episode")) and last:
            scene, note = last["scene"], heard  # their own words about it ("closer to the beginning", "no, the guy who makes the sun")
            if i.get("wrong_episode"):
                if not last["others"]:
                    return {"reply": "I don't have another episode in mind. Say which season and episode.", "go": None}
                options, tried = last["others"], []
            else:
                options, tried = [last["in"]] + last["others"], last["tried"]
        else:
            scene = str(i.get("scene") or heard)
            options, tried = await self._scenes_in(i, scene), []
        fetching, self._fetching = getattr(self, "_fetching", None), None
        later = (f" I've asked for the rest of {fetching}'s subtitles, so a line finds its episode next time."
                 if fetching else "")
        unsure, self._unsure = getattr(self, "_unsure", None), None
        if not options:
            return {"reply": (unsure or f"Couldn't find {i.get('title') or 'which one you mean'}.") + later, "go": None}
        reply = ""
        for n, t in enumerate(options):
            at = None if tried else scenes.moments.find(t["id"], scene)
            if at is not None:
                found: dict[str, Any] | str = {"at": at, "line": ""}
            else:
                found = await self._find_in(t, scene, tried if n == 0 else [], len(options) > 1 and n < len(options) - 1, note)
            if isinstance(found, dict):
                self._last_scene = {"in": t, "scene": scene, "tried": (tried if n == 0 else []) + [found["at"]], "others": options[n + 1:]}
                await self.d.play(t["id"], resume=True, at_ms=int(found["at"] * 1000))
                return {"reply": f"{_name(t)} from {clock(int(found['at'] * 1000))}" + (f": “{found['line']}”" if found["line"] else ".") + later,
                        "go": None}
            reply = reply or found
        if len(options) > 1:
            return {"reply": f"Couldn't find that scene in {', '.join(_name(t) for t in options)}.{later}", "go": None}
        return {"reply": reply + later, "go": None}

    async def do_remember_scene(self, i, heard):
        """"This is the scene where...": the spot playing now, kept for that scene (and the last
        scene asked for, when no scene is said)."""
        s = self._session()
        last = getattr(self, "_last_scene", None)
        scene = i.get("scene") or (last or {}).get("scene")
        if s is None or not s.rating_key or (s.item or {}).get("source") == "youtube":
            return {"reply": "Nothing's playing to remember.", "go": None}
        if not scene:
            return {"reply": "Which scene is this?", "go": None}
        at = max(0.0, s.snapshot()["position_ms"] / 1000 - 5)
        self.d.scenes.moments.remember(str(s.rating_key), scene, at)
        return {"reply": f"Got it: “{scene}” is at {clock(int(at * 1000))}.", "go": None}

    async def do_open(self, i, heard):
        if i.get("id") and (t := await self._by_id(i["id"])):
            return {"reply": _name(t) + ".", "go": {"name": "title", "id": t["id"]}}
        if not i.get("title"):
            return {"reply": "Open what?", "go": None}
        if t := await self._library(i):
            return {"reply": _name(t) + ".", "go": {"name": "title", "id": t["id"]}}
        if found := await self._lookup(i):
            if found.get("state") == "play" and found.get("id"):
                return {"reply": _name(found) + ".", "go": {"name": "title", "id": found["id"]}}
            return self._not_here(found)
        return {"reply": f"Couldn't find “{i['title']}”.", "go": {"name": "search", "query": i["title"]}}

    async def do_get(self, i, heard):
        if not i.get("title"):
            return {"reply": "Get what?", "go": None}
        if t := await self._library(i):
            return {"reply": f"You already have {_name(t)}.", "go": {"name": "title", "id": t["id"]}}
        if self.d.reclinarr is None or not self.d.reclinarr.enabled:
            return {"reply": "Getting things needs Radarr or Sonarr set up.", "go": None}
        found = await self._lookup(i)
        if found:
            if found.get("state") == "play" and found.get("id"):
                return {"reply": f"You already have {_name(found)}.", "go": {"name": "title", "id": found["id"]}}
            return self._not_here(found)
        return {"reply": f"Couldn't find “{i['title']}” to get. Here's what's close.", "go": {"name": "search", "query": i["title"]}}

    # ---- a movie to someone's Google Drive folder (mehd/drive.py) ------------------------------

    @property
    def _sender(self):
        s = getattr(self.d, "sender", None)
        return s if s is not None and s.drive.configured else None

    @property
    def send_to(self) -> str | None:
        return self._sender.to if self._sender else None

    def _sending(self) -> Any:
        s = self._sender
        if s is None:
            return {"error": "sending isn't set up"}
        return [{"title": x["title"], "state": {"sent": f"in {s.to}'s folder"}.get(x["state"], x["state"]),
                 **({"percent": int(x["progress"] * 100)} if x["state"] == "sending" else {}),
                 **({"minutes_left": round(x["left_s"] / 60)} if x["left_s"] else {}),
                 **({"why": x["error"]} if x["error"] else {})} for x in s.view()["items"]] or {"sending": "nothing"}

    def _queued(self, name: str | None, heard: str) -> dict[str, Any] | None:
        """Which one to stop sending: the one named, by the agent or in what was said (it once took
        "stop sending The Signal" for whatever was going); no name at all: the one on its way."""
        queue = [x for x in self._sender.items.values() if self._sender.waiting(x)]
        if name:
            if t := best_title([{"id": x["id"], "title": x["title"], "year": None, "kind": "movie"} for x in queue], name):
                return self._sender.items[t["id"]]
            return next((x for x in queue if f" {norm(name)} " in f" {norm(x['title'])} "), None)
        return next((x for x in queue if f" {norm(x['title'])} " in f" {norm(heard)} "), queue[0] if queue else None)

    async def do_send(self, i, heard):
        s = self._sender
        if s is None:
            return {"reply": "Sending movies isn't set up.", "go": None}
        if i.get("stop"):
            it = self._queued(i.get("title"), heard)
            if it is None or not await s.cancel(it["id"]):
                return {"reply": f"“{i['title']}” isn't being sent." if i.get("title") else "Nothing's being sent.", "go": None}
            return {"reply": f"Stopped sending {it['title']}.", "go": None}
        named = i.get("id") or i.get("title")
        if i.get("id"):
            t = await self._by_id(i["id"])
        elif i.get("title"):
            t = await self._library({**i, "kind": "movie"})
        elif (on := self._session()) and on.item and on.item.get("source") != "youtube":
            t = await self._by_id(on.rating_key)
        else:
            t = None
        if t is None:
            return {"reply": f"Couldn't find “{i.get('title') or 'that'}” in the library." if named else "Send which movie?", "go": None}
        if t["kind"] != "movie":
            return {"reply": "Only movies can be sent.", "go": None}
        had = (s.items.get(str(t["id"])) or {}).get("state")
        try:
            it = await s.send(str(t["id"]))
        except NotSignedIn:
            return {"reply": "Google Drive isn't connected yet: that's in Settings.", "go": None}
        except SendError as e:
            return {"reply": str(e), "go": None}
        except httpx.HTTPError as e:
            log.warning("voice: Google Drive didn't answer: %s", e)
            return {"reply": "Google Drive didn't answer.", "go": None}
        ahead = next((x["title"] for x in s.items.values() if s.waiting(x)), None)
        if it["state"] == "sent":
            return {"reply": f"{_name(t)} is already in {s.to}'s folder.", "go": None}
        if had == "sending":
            return {"reply": f"{_name(t)} is already on its way to {s.to}: {int(it['sent'] / it['size'] * 100)}% sent.", "go": None}
        after = f", after {ahead}" if ahead and ahead != it["title"] else ""
        return {"reply": f"{_name(t)} is already in line for {s.to}{after}." if had == "waiting"
                else f"Sending {_name(t)} to {s.to}{after}.", "go": None}

    async def do_search(self, i, heard):
        q = i.get("query") or i.get("title") or ""
        return {"reply": f"Searching for “{q}”.", "go": {"name": "search", "query": q}}

    async def do_youtube(self, i, heard):
        if i.get("id"):  # one the agent chose from find_youtube
            v = self._videos.get(str(i["id"]))
            await self.d.play_youtube(str(i["id"]), v, at_ms=_at(i))
            return {"reply": f"Playing {(v or {}).get('title') or 'that'}{_from(i)}.", "go": None}
        q = i.get("query") or i.get("title") or ""
        if not q:
            return {"reply": "YouTube.", "go": {"name": "youtube"}}
        if i.get("play") or heard.lower().lstrip().startswith(("play", "put on", "watch", "start")):
            try:
                found = await self.d.youtube.search(q, limit=1)
            except Exception as e:
                log.warning("voice YouTube search failed: %s", e)
                found = []
            if found:
                await self.d.play_youtube(found[0]["id"], found[0])
                return {"reply": f"Playing {found[0].get('title')}.", "go": None}
        return {"reply": f"YouTube: “{q}”.", "go": {"name": "search", "query": q}}

    async def do_ambience(self, i, heard):
        lists = getattr(self.d, "yt_lists", None)
        v = lists.pick(i.get("query")) if lists is not None else None
        if v is None:
            return {"reply": "There are no ambience videos to pick from.", "go": None}
        await self.d.play_youtube(v["id"], v)
        return {"reply": f"Playing {v['title']}.", "go": None}

    async def do_trailers(self, i, heard):
        channel = i.get("channel") or "coming-soon"
        try:
            await self.d.start_park(channel)
        except Exception as e:
            log.warning("voice Trailer Park failed: %s", e)
            return {"reply": "Trailer Park couldn't start.", "go": None}
        return {"reply": f"Trailer Park: {channel.replace('-', ' ')}.", "go": None}

    async def do_unknown(self, i, heard):
        return {"reply": f"Not sure what to do with “{heard}”.", "go": None}
