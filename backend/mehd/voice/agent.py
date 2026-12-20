"""The voice agent: a whole sentence, understood and done (James, 2026-12-19: "fully intelligent
voice commands, not ... a preset list ... if I speak a whole damn sentence at it, I want it to
understand and do it").

The local LLM gets what was said, what's on now, and MEH.'s controls as tools (OpenAI tool
calling). It calls as many as the sentence needs, in order: doing tools are the voice actions
themselves (each becomes an intent for VoiceActions, the one way MEH. plays, pauses, opens...);
looking tools (find_titles, find_youtube) answer it with data, so it can choose ("a funny 90s
movie we haven't seen"), and it goes round again. It ends with one short line for the bubble.

Everyday commands ("pause", "louder") never get here: intent.quick matches them on the spot.
"""

import datetime as dt
import json
import logging
import re
from collections.abc import Awaitable, Callable
from typing import Any

import httpx

from ..llm import chat
from ..youtube.trailers import CHANNELS as TRAILER_CHANNELS

log = logging.getLogger(__name__)

MAX_ROUNDS = 4

SYSTEM = """You are the voice of MEH., the TV media center in {household}'s living room: their Plex library of movies and shows, YouTube, and Radarr/Sonarr for getting what they don't have. Someone pressed the remote's mic and said something. It comes from speech-to-text, so fix obvious mishearings ("doon" is Dune; a word that makes no sense where it is may be one that sounds like it, "sign" for "sun"), and a word spelled out letter by letter is that word.
Do what they asked with the tools: call as many as it takes, in the order it should happen. Use what's on now (below) for "this", "it", "the movie".
- Named a title: play / open / get it by title (keep every part of it: sequel numbers, "Part Three", subtitles); a show's season and episode if said ("the next episode of X" is just play X: it picks up where they are). Never decide yourself that something isn't in their library: the tools know, so call them.
- "play", "put on", "watch", "start" mean play it; "find", "show me", "pull up" mean open it.
- Correcting what they asked just before (shown below when there was something: "no, I said...", "I meant...", "not that, the one where..."): do that same request again with the correction, never something new built from the corrected word alone. A scene: scene again with the same title, the corrected moment and wrong.
- A moment in a movie or show ("from the scene where...", "the episode of The Office where..."): scene, with the movie's or show's title in title (left out only for what's playing now) and just the moment in scene. "That's the wrong scene" / "not that one": scene with wrong; "wrong episode": scene with wrong_episode. "This is the scene where..." about what's on now: remember_scene. A time ("from the 15 minute mark") is play with start_at_seconds instead.
- Want something without naming it ("a funny 90s movie", "something scary we haven't seen", "that Jim Carrey movie about the TV show"): find_titles first, choose the best match for what they asked, then play it by its id. Don't ask back: choose.
- Cozy background videos (fireplaces, rain and thunderstorms, snow, cozy jazz, Christmas ambience; the household's hand-picked lists): ambience with the mood.
- Anything else on YouTube: youtube (play it if they asked to play or watch; or find_youtube to choose).
- get never downloads by itself: it opens the title's page with Get It one press away.
- search only puts results on screen for them to browse. To play something, play it (by title, or find_titles then its id): don't search first.
- Not something the TV can do: do nothing and say so.
When you're done, answer with one short sentence for the TV's speech bubble: what you did, or the answer to a question they asked (name a few titles when that's the answer). They can't answer back, so never ask a question. No markdown, no lists."""

TOOLS: list[dict[str, Any]] = [
    {"name": "control", "description": "Player, TV and screen commands.",
     "parameters": {"type": "object", "properties": {"command": {"type": "string", "enum": [
         "pause", "resume", "stop", "next", "skip", "mute", "tv_off", "screensaver", "home", "back"],
         "description": "next = next episode; skip = skip the intro or credits; home = MEH.'s home screen; back = the screen before"}},
      "required": ["command"]}},
    {"name": "seek", "description": "Move in what's playing: seconds ahead (positive) or back (negative), or to_seconds to jump to a time (\"the 45 minute mark\" = 2700; 0 = from the beginning).",
     "parameters": {"type": "object", "properties": {"seconds": {"type": "integer"}, "to_seconds": {"type": "integer"}}}},
    {"name": "volume", "description": "The TV's volume, in steps: positive louder, negative quieter (a bit 2, a lot 8).",
     "parameters": {"type": "object", "properties": {"steps": {"type": "integer"}}, "required": ["steps"]}},
    {"name": "picture", "description": "The TV's picture: backlight or brightness to a value (0-100) or by a delta; a preset (night = dim, day = bright, or one they saved); save_as remembers the current picture under a name.",
     "parameters": {"type": "object", "properties": {"setting": {"type": "string", "enum": ["backlight", "brightness"]},
                                                     "value": {"type": "integer"}, "delta": {"type": "integer"},
                                                     "preset": {"type": "string"}, "save_as": {"type": "string"}}}},
    {"name": "play", "description": "Play a movie or show from their library: by id (from find_titles) or by title. A show plays where they are in it, or the season/episode given.",
     "parameters": {"type": "object", "properties": {"id": {"type": "string"}, "title": {"type": "string"},
                                                     "kind": {"type": "string", "enum": ["movie", "show"]}, "year": {"type": "integer"},
                                                     "season": {"type": "integer"}, "episode": {"type": "integer"},
                                                     "start_at_seconds": {"type": "integer", "description": "start here instead of where they left off (\"from the 15-minute mark\" = 900; \"from the beginning\" = 0)"}}}},
    {"name": "scene", "description": "Play a movie or TV episode from a moment in it, described in words (\"the scene where Clark flips out\", \"the episode of The Office where Michael burns his foot\"): found from its dialogue. A show with no season/episode: the right episode is picked too. No id or title: what's playing now. wrong: the last scene it played wasn't it, try again. Takes a few seconds.",
     "parameters": {"type": "object", "properties": {"scene": {"type": "string", "description": "the moment, in their words (actors' names are fine)"},
                                                     "id": {"type": "string"},
                                                     "title": {"type": "string", "description": "the movie or show it's in; leave out only for what's playing now"},
                                                     "year": {"type": "integer"},
                                                     "season": {"type": "integer"}, "episode": {"type": "integer"},
                                                     "wrong": {"type": "boolean", "description": "they said the last scene was the wrong one (what they said about it goes along by itself)"},
                                                     "wrong_episode": {"type": "boolean", "description": "they said it's the wrong episode"}}}},
    {"name": "remember_scene", "description": "They say what's playing now IS the scene (\"this is the scene where...\", \"remember this as...\"): keep this spot for it, so asking for it again comes here.",
     "parameters": {"type": "object", "properties": {"scene": {"type": "string", "description": "the scene, in their words; empty: the last one asked for"}}}},
    {"name": "open", "description": "Show a title's page without playing it.",
     "parameters": {"type": "object", "properties": {"id": {"type": "string"}, "title": {"type": "string"},
                                                     "kind": {"type": "string", "enum": ["movie", "show"]}, "year": {"type": "integer"}}}},
    {"name": "get", "description": "Something they want to download or add: opens its page with Get It ready (never downloads by itself).",
     "parameters": {"type": "object", "properties": {"title": {"type": "string"}, "kind": {"type": "string", "enum": ["movie", "show"]},
                                                     "year": {"type": "integer"}}, "required": ["title"]}},
    {"name": "search", "description": "Show search results on screen for them to browse.",
     "parameters": {"type": "object", "properties": {"query": {"type": "string"}}, "required": ["query"]}},
    {"name": "find_titles", "description": "Look through their library. Returns titles with ids. Use query for names, actors or words; or genre / decade / unwatched to browse (random picks).",
     "parameters": {"type": "object", "properties": {"query": {"type": "string"}, "kind": {"type": "string", "enum": ["movie", "show"]},
                                                     "genre": {"type": "string", "description": "e.g. Comedy, Horror, Science Fiction, Animation"},
                                                     "decade": {"type": "integer", "description": "e.g. 1990"},
                                                     "unwatched": {"type": "boolean"}}}},
    {"name": "youtube", "description": "YouTube: play the top result for the query (play true), or show the search on screen.",
     "parameters": {"type": "object", "properties": {"query": {"type": "string"}, "id": {"type": "string", "description": "a video id from find_youtube"},
                                                     "play": {"type": "boolean"}, "start_at_seconds": {"type": "integer"}}}},
    {"name": "find_youtube", "description": "Search YouTube. Returns videos with ids, to choose one to play with youtube.",
     "parameters": {"type": "object", "properties": {"query": {"type": "string"}}, "required": ["query"]}},
    {"name": "ambience", "description": "Play a cozy background video from the household's hand-picked lists, at random, matching the mood (rain, thunderstorm, snow, fireplace, jazz, christmas, ocean...; empty for any).",
     "parameters": {"type": "object", "properties": {"mood": {"type": "string"}}}},
    {"name": "trailers", "description": "Trailer Park: a run of movie trailers.",
     "parameters": {"type": "object", "properties": {"channel": {"type": "string", "enum": [c["id"] for c in TRAILER_CHANNELS]}}}},
]
LOOKING = {"find_titles", "find_youtube"}
PLAYING = {"play", "scene", "youtube", "ambience", "trailers"}  # once something plays, the screen stays on it


def intent_for(name: str, args: dict[str, Any]) -> dict[str, Any]:
    """A doing tool's call as the intent VoiceActions acts on."""
    if name == "control":
        return {"action": args.get("command") or "unknown"}
    if name == "ambience":
        return {"action": "ambience", "query": args.get("mood")}
    return {"action": name, **args}


Act = Callable[[dict[str, Any], str], Awaitable[dict[str, Any]]]


THOUGHT = re.compile(r"^(the user|user|they|i think|i should|i need|i'll|i will|let me|it seems|it sounds|seems|okay|ok,|so,|we need)\b", re.I)
NUDGE = "Do it now with one of the tools; don't describe it or ask."
NOT_GOT = "Sorry, I didn't get that. Try saying it another way."


def spoken(reply: str) -> str | None:
    """The LLM's text as something to show them, or None when it isn't that: its own note on what
    they want ("The user wants to rewind..."), a tool's name written out ("scene"), a question
    (it's told never to ask), or thinking tags."""
    r = re.sub(r"<think>.*?(</think>|$)", "", reply, flags=re.S | re.I).strip()
    if not r or THOUGHT.match(r) or "?" in r or any(r.strip(" .\"'`").lower() == t["name"] for t in TOOLS):
        return None
    return r


def step_label(name: str, args: dict[str, Any]) -> str | None:
    """What the screen says while a tool runs."""
    title = args.get("title")
    return {
        "find_titles": "Looking through your library…",
        "find_youtube": "Searching YouTube…",
        "play": f"Starting {title}…" if title else "Starting it…",
        "open": f"Opening {title}…" if title else None,
        "scene": f"Finding the scene in {title}…" if title else "Finding the scene…",
        "youtube": "Finding it on YouTube…",
        "ambience": "Picking a video…",
        "trailers": "Finding trailers…",
        "search": "Searching…",
        "get": f"Looking up {title}…" if title else None,
    }.get(name)


async def run(http: httpx.AsyncClient, url: str, model: str, text: str, act: Act,
              context: str = "", hints: list[str] | None = None, household: str | None = None,
              doing: Callable[[str], Awaitable[None]] | None = None, before: str = "") -> dict[str, Any]:
    """Understand `text` and do it. {"reply", "go", "intent": {"action": "agent", "steps": [...]}}.
    Raises when the LLM can't be reached, so the caller can fall back to simple rules. `doing`:
    told what each step is, for the screen. `before`: what they asked just before and what MEH.
    did, so "no, I said sun" corrects it instead of starting something new."""
    said = "\n\n".join(x for x in (context, before, f"They said: “{text}”") if x)
    if hints:
        said += ("\n(Titles in their library that sound close to what they said: " + "; ".join(hints)
                 + ". If one is clearly what they meant, use it exactly.)")
    messages: list[dict[str, Any]] = [{"role": "system", "content": SYSTEM.format(household=household or "the household")},
                                      {"role": "user", "content": said}]
    tools = [{"type": "function", "function": t} for t in TOOLS]
    look = getattr(act, "look", None)
    steps: list[dict[str, Any]] = []
    nudged = False
    replies: list[str] = []
    go: dict[str, Any] | None = None
    for _ in range(MAX_ROUNDS):
        try:
            msg = await chat(http, url, {"model": model, "temperature": 0, "max_tokens": 400, "tools": tools,
                                         "messages": messages}, timeout=20)
        except Exception:
            if not steps:
                raise  # nothing done yet: the caller falls back to simple rules
            log.warning("voice agent: the LLM stopped answering after %s", steps, exc_info=True)
            return {"reply": " ".join(replies) or "That didn't work.", "go": go, "intent": {"action": "agent", "steps": steps}}
        calls = msg.get("tool_calls") or []
        if not calls:
            reply = spoken(msg.get("content") or "")
            if reply is None and not steps and not nudged:  # it talked instead of acting: once more
                nudged = True
                log.info("voice agent: answered %r instead of acting; asking again", (msg.get("content") or "")[:200])
                messages += [{"role": "assistant", "content": msg.get("content") or ""}, {"role": "user", "content": NUDGE}]
                continue
            return {"reply": reply or " ".join(replies) or (NOT_GOT if not steps else "Done."), "go": go,
                    "intent": {"action": "agent", "steps": steps}}
        messages.append({"role": "assistant", "content": msg.get("content") or "", "tool_calls": calls})
        looked = False
        for c in calls:
            name = c.get("function", {}).get("name", "")
            try:
                args = json.loads(c["function"].get("arguments") or "{}") or {}
            except ValueError:
                args = {}
            steps.append({"tool": name, **args})
            if doing is not None and (label := step_label(name, args)):
                await doing(label)
            if name in LOOKING and look is not None:
                looked = True
                try:
                    result: Any = await look(name, args)
                except Exception as e:
                    log.warning("voice agent: %s failed: %s", name, e)
                    result = {"error": "that didn't work"}
            elif any(t["name"] == name for t in TOOLS):
                try:
                    out = await act(intent_for(name, args), text)
                except Exception:
                    log.exception("voice agent: %s %s failed", name, args)
                    out = {"reply": "That didn't work.", "go": None}
                if out.get("reply"):
                    replies.append(out["reply"])
                go = out["go"] if out.get("go") else None if name in PLAYING else go
                result = {"done": out.get("reply") or "done"}
            else:
                result = {"error": f"no tool {name}"}
            messages.append({"role": "tool", "tool_call_id": c.get("id") or name,
                             "content": json.dumps(result, ensure_ascii=False)[:6000]})
        if not looked:  # it only did things: what they did is the answer, no round trip to say so
            return {"reply": " ".join(replies) or spoken(msg.get("content") or "") or "Done.", "go": go,
                    "intent": {"action": "agent", "steps": steps}}
    return {"reply": " ".join(replies) or "I couldn't work that out.", "go": go, "intent": {"action": "agent", "steps": steps}}


def now_line(now: dt.datetime | None = None) -> str:
    n = now or dt.datetime.now()
    return n.strftime("It's %A, %-I:%M %p.")


def clock(ms: int) -> str:
    s = max(0, int(ms // 1000))
    return f"{s // 3600}:{s % 3600 // 60:02d}:{s % 60:02d}" if s >= 3600 else f"{s // 60}:{s % 60:02d}"

