"""Doing what was said, on the daemon: play, open, get, search, Trailer Park, transport, the TV.

Each action returns {"reply": what the bubble says, "go": where the UI should go or None}.
Nothing is added to Radarr/Sonarr by voice: "get me X" opens X's page with Get It in focus, one
press away (and that press has its Undo)."""

import asyncio
import logging
from typing import Any

from ..playback import Cancelled
from ..player.mpv import MpvError
from ..reclinarr.service import best_match
from ..titles import TitleKey
from .intent import rules
from .resolve import best_title, sounds_like, up_next

log = logging.getLogger(__name__)

VOLUME_GAP_S = 0.12


def _name(t: dict[str, Any]) -> str:
    return f"{t.get('title')}" + (f" ({t['year']})" if t.get("year") else "")


class VoiceActions:
    def __init__(self, d: Any):
        self.d = d  # the Daemon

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
        n = float(i.get("seconds") or 0)
        await self.d.mpv.seek(n)
        span = f"{int(abs(n) // 60)} minute{'s' if abs(n) >= 120 else ''}" if abs(n) >= 60 and abs(n) % 60 == 0 else f"{int(abs(n))} seconds"
        return {"reply": f"{'Ahead' if n > 0 else 'Back'} {span}.", "go": None}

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
        if self.d.park is not None:
            await self.d.mpv.seek(100, "absolute-percent")
            return {"reply": "Next trailer.", "go": None}
        nxt = getattr(s, "next", None)
        if not nxt:
            return {"reply": "That's the last one.", "go": None}
        await self.d.play(nxt["id"], resume=True)
        return {"reply": f"Playing {nxt.get('title') or 'the next episode'}.", "go": None}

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
            await self.d.play(str(ep["ratingKey"]), resume=True)
            where = f", season {ep['parentIndex']} episode {ep['index']}" if ep.get("parentIndex") is not None and ep.get("index") is not None else ""
            return {"reply": f"Playing {t['title']}{where}.", "go": None}
        await self.d.play(rk, resume=True)
        return {"reply": f"Playing {_name(t)}.", "go": None}

    async def do_play(self, i, heard):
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
            "acquiring": f"{name} is on its way.",
            "almost": f"{name} is almost here.",
        }.get(state or "", f"{name}.")
        return {"reply": reply, "go": {"name": "title", "id": found["key"]}}

    async def do_open(self, i, heard):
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

    async def do_search(self, i, heard):
        q = i.get("query") or i.get("title") or ""
        return {"reply": f"Searching for “{q}”.", "go": {"name": "search", "query": q}}

    async def do_youtube(self, i, heard):
        q = i.get("query") or i.get("title") or ""
        if not q:
            return {"reply": "YouTube.", "go": {"name": "youtube"}}
        if heard.lower().lstrip().startswith(("play", "put on", "watch", "start")):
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
