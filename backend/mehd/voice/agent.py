"""The voice agent: a whole sentence, understood and done (James, 2026-12-19: "fully intelligent
voice commands, not ... a preset list ... if I speak a whole damn sentence at it, I want it to
understand and do it").

The local LLM gets what was said, what's on now, and MEH.'s controls as tools (OpenAI tool
calling). It calls as many as the sentence needs, in order: doing tools are the voice actions
themselves (each becomes an intent for VoiceActions, the one way MEH. plays, pauses, opens...);
looking tools (find_titles, find_youtube) answer it with data, so it can choose ("a funny 90s
movie we haven't seen"), and it goes round again. It ends with one short line for the bubble.

It remembers the conversation (Conversation): every turn so far, what was said, what it did and
what came of it, so "no, I said sun" or "now the next one" mean something. Long before that gets
big, the older turns are folded into a short summary by the LLM, and the last few stay word for
word. After two quiet hours it starts over.

Everyday commands ("pause", "louder") never get here: intent.quick matches them on the spot, but
they go into the conversation too.
"""

import asyncio
import contextlib
import datetime as dt
import json
import logging
import re
import time
from collections.abc import Awaitable, Callable
from typing import Any

import httpx

from ..llm import chat
from ..youtube.trailers import CHANNELS as TRAILER_CHANNELS

log = logging.getLogger(__name__)

MAX_ROUNDS = 6
COMPACT_AT = 32_000  # characters of conversation (about 9k tokens; the model takes 262k): fold the old turns
KEEP_TURNS = 4  # the last few turns stay word for word
TOOL_MAX = 14_000  # a tool's answer as the agent sees it (about: cast and ten minutes of dialogue)
TOOL_KEPT = 1_500  # a finished turn's tool answers (title lists) kept this long
IDLE_S = 2 * 3600  # this long without a word and the conversation starts over

SYSTEM = """You are the voice of MEH., the TV media center in {household}'s living room: their Plex library of movies and shows, YouTube, and Radarr/Sonarr for getting what they don't have. Someone pressed the remote's mic and said something. It comes from speech-to-text, so fix obvious mishearings ("doon" is Dune; a word that makes no sense where it is may be one that sounds like it, "sign" for "sun"), and a word spelled out letter by letter is that word.
Do what they asked with the tools: call as many as it takes, in the order it should happen. Nothing happens unless you call a tool, so never say you did something you didn't call a tool for. Use what's on now (below) for "this", "it", "the movie".
- Named a title: play / open / get it by title (keep every part of it: sequel numbers, "Part Three", subtitles); a show's season and episode if said ("the next episode of X" is just play X: it picks up where they are). Never decide yourself that something isn't in their library: the tools know, so call them.
- "play", "put on", "watch", "start" mean play it; "find", "show me", "pull up" mean open it.
- This is a conversation: what they said before and what you did are above, each with the time and what was on. "It", "that one", "the next one", "again" can mean what came up before.
- Correcting what they asked just before ("no, I said...", "I meant...", "not that, the one where..."): do that same request again with the correction, never something new built from the corrected word alone. A scene: scene again with the same title, the corrected moment and wrong.
- A step that didn't work ("Couldn't find..."): try another way if there is one (find_titles to look, a different title), or say so.
- A moment in a movie or show ("from the scene where...", "the episode of The Office where..."): scene, with the movie's or show's title in title (left out only for what's playing now) and just the moment in scene. "That's the wrong scene" / "not that one": scene with wrong; "wrong episode": scene with wrong_episode. "This is the scene where..." about what's on now: remember_scene. A time ("from the 15 minute mark") is play with start_at_seconds instead.
- Want something without naming it ("a funny 90s movie", "something scary we haven't seen", "that Jim Carrey movie about the TV show"): find_titles first, choose the best match for what they asked, then play it by its id. Don't ask back: choose.
- Cozy background videos (fireplaces, rain and thunderstorms, snow, cozy jazz, Christmas ambience; the household's hand-picked lists): ambience with the mood.
- Anything else on YouTube: youtube (play it if they asked to play or watch; or find_youtube to choose).
- get never downloads by itself: it opens the title's page with Get It one press away.
- search only puts results on screen for them to browse. To play something, play it (by title, or find_titles then its id): don't search first.
- A question about what's on or any title ("who's that guy?", "what did he just say?", "is this based on a true story?", "what else has she been in?"): look first (on_screen for who's on screen right now; about for the cast, details and what was said; look_up for anything else), then answer from what you found. Never say you don't know without looking: about first, then look_up if that doesn't say. Don't tell them what happens later in what's playing unless they ask for that.
- What happened in a movie or episode ("what the hell happened?", "catch me up", "how did it end?", "what's the story of Dune?"): story (scope so_far for up to now in what's playing, all for the whole thing including the end), then give the story it tells as your answer, as it is: the one answer that can be long.
- Not something the TV can do: do nothing and say so.
When you're done, answer for the TV's speech bubble: one short sentence for what you did, up to three for the answer to a question (name a few titles when that's the answer). They can't answer back, so never ask a question. No markdown, no lists."""

TOOLS: list[dict[str, Any]] = [
    {"name": "turn_on_tv", "description": "Turn the TV on, or switch it back to MEH. from another input. For \"turn on the TV\", \"wake up the TV\". Not needed before playing something.",
     "parameters": {"type": "object", "properties": {}}},
    {"name": "turn_off_tv", "description": "Turn the TV off, now (it can't be set for later). For \"turn off the TV\", \"goodnight\", \"time for bed\", \"we're going to sleep\". It pauses what's playing by itself: \"pause it and turn off the TV\" is just this.",
     "parameters": {"type": "object", "properties": {}}},
    {"name": "control", "description": "Player and screen commands.",
     "parameters": {"type": "object", "properties": {"command": {"type": "string", "enum": [
         "pause", "resume", "stop", "next", "previous", "skip", "mute", "screensaver", "home", "back"],
         "description": "next/previous = the next or previous episode, or video in the row it was played from; "
                        "skip = skip the intro or credits; home = MEH.'s home screen; back = the screen before"}},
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
    {"name": "about", "description": "What the library knows about a title (no id or title: what's playing): its details, the whole cast with who plays whom, and for what's playing, where they are and the last ten minutes of dialogue up to now. For questions about it (who plays..., what did he just say, why is she...).",
     "parameters": {"type": "object", "properties": {"id": {"type": "string"}, "title": {"type": "string"}}}},
    {"name": "on_screen", "description": "Look at the TV's picture right now: who's on screen (by the cast list and the lines just said), or their question about the picture. For \"who's that?\", \"who's the guy in the hat?\", \"what is that thing?\". What it says is the only word on what's on screen.",
     "parameters": {"type": "object", "properties": {"question": {"type": "string", "description": "their question about the picture, as they asked it"}}}},
    {"name": "story", "description": "Tell what happened in a movie or TV episode, from its whole dialogue (no id or title: what's playing). scope so_far: up to where they are in what's playing, no spoilers; all: the whole story and how it ends. Left out: so far, unless they're at the end. Takes 15-20 seconds.",
     "parameters": {"type": "object", "properties": {"id": {"type": "string"}, "title": {"type": "string"},
                                                     "season": {"type": "integer"}, "episode": {"type": "integer"},
                                                     "scope": {"type": "string", "enum": ["so_far", "all"]}}}},
    {"name": "look_up", "description": "Look something up on Wikipedia: what the library doesn't know (a true story? where it was filmed? the song? an actor's other films?).",
     "parameters": {"type": "object", "properties": {"query": {"type": "string"}}, "required": ["query"]}},
    {"name": "trailers", "description": "Trailer Park: a run of movie trailers.",
     "parameters": {"type": "object", "properties": {"channel": {"type": "string", "enum": [c["id"] for c in TRAILER_CHANNELS]}}}},
]
LOOKING = {"find_titles", "find_youtube", "about", "on_screen", "look_up", "story", "sending"}
PLAYING = {"play", "scene", "youtube", "ambience", "trailers"}  # once something plays, the screen stays on it


def tools_for(send_to: str | None = None) -> list[dict[str, Any]]:
    """What the agent can use. `send_to`: whose Google Drive folder movies can be sent to, when that's set up."""
    if not send_to:
        return TOOLS
    return [*TOOLS, {
        "name": "send", "description": f"Send a movie's file to {send_to} (uploads it to {send_to}'s Google Drive folder, in the background). For \"send this to {send_to}\", \"upload Hustle for {send_to}\". No id or title: the movie playing now. Movies only, and only to {send_to}.",
        "parameters": {"type": "object", "properties": {"id": {"type": "string"}, "title": {"type": "string"}, "year": {"type": "integer"}}}}, {
        "name": "stop_sending", "description": f"Cancel sending a movie to {send_to}: the one on its way or one waiting in line. For \"stop sending Hustle\", \"cancel that upload\".",
        "parameters": {"type": "object", "properties": {"title": {"type": "string", "description": "the movie they named, as they said it (\"stop sending the signal\": The Signal); left out only when they named none (\"cancel that upload\")"}}}}, {
        "name": "sending", "description": f"What's being sent to {send_to}, what's waiting and what's there already: how far along, minutes left. For \"is it done uploading?\", \"what have I sent {send_to}?\".",
        "parameters": {"type": "object", "properties": {}}}]


def intent_for(name: str, args: dict[str, Any]) -> dict[str, Any]:
    """A doing tool's call as the intent VoiceActions acts on."""
    if name == "turn_off_tv":
        return {"action": "tv_off"}
    if name == "turn_on_tv":
        return {"action": "tv_on"}
    if name == "stop_sending":
        return {"action": "send", "stop": True, **args}
    if name == "control":
        return {"action": args.get("command") or "unknown"}
    if name == "ambience":
        return {"action": "ambience", "query": args.get("mood")}
    return {"action": name, **args}


Act = Callable[[dict[str, Any], str], Awaitable[dict[str, Any]]]


THOUGHT = re.compile(r"^(the user|user\b|they (want|asked|said|would like|are asking|'re asking|mean)|i think|i should|i need to|i'll|i will|let me|it seems they|we need)", re.I)
NUDGE = "Do it now with one of the tools; don't describe it or ask."
# It once answered "skip the credits" with "Done, skipping the credits." and called nothing.
UNDONE = ("You haven't called a tool, so nothing has happened yet. If they asked for something to be "
          "done, do it now with the tool. If they only asked or said something that needs nothing "
          "done, give your answer again in one short sentence.")
NOT_GOT = "Sorry, I didn't get that. Try saying it another way."
# A turn that did nothing and only said it didn't follow: not worth remembering. Kept, such turns
# taught it to answer that way: on 2026-12-21, after two misheard ones ("I'm not sure I caught
# that."), "play idiocracy" got "Playing Idiocracy." and nothing played.
MISSED = re.compile(r"^(sorry|i'?m not sure|not sure|i didn'?t (get|catch|understand)|couldn'?t|can'?t|i can'?t|i don'?t|that didn'?t)", re.I)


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
        "about": "Looking it up…",
        "on_screen": "Looking at the screen…",
        "look_up": "Checking Wikipedia…",
        "story": f"Reading the whole of {title}…" if title else "Reading the whole thing…",
        "play": f"Starting {title}…" if title else "Starting it…",
        "open": f"Opening {title}…" if title else None,
        "scene": f"Finding the scene in {title}…" if title else "Finding the scene…",
        "youtube": "Finding it on YouTube…",
        "ambience": "Picking a video…",
        "trailers": "Finding trailers…",
        "search": "Searching…",
        "get": f"Looking up {title}…" if title else None,
    }.get(name)


FAILED = re.compile(r"^(couldn't|can't|that didn't|not sure|nothing|i don't|no )", re.I)
COMPACT = """Below is a conversation between the household and their TV's voice assistant (MEH.), as messages and tool calls. Write a short summary for the assistant to carry on from: what they asked for and what MEH. did (titles with years, seasons and episodes, scene times, YouTube videos), what they corrected or didn't like, and what's on now. Plain sentences, under 120 words, oldest first. Only what happened."""


class Conversation:
    """The voice agent's memory: every turn's messages (what they said, its tool calls and their
    answers, what it said back), with the older ones folded into a summary once it gets long."""

    def __init__(self, compact_at: int = COMPACT_AT, keep_turns: int = KEEP_TURNS, idle_s: float = IDLE_S):
        self.compact_at, self.keep_turns, self.idle_s = compact_at, keep_turns, idle_s
        self.summary = ""
        self.turns: list[list[dict[str, Any]]] = []
        self.last_at = 0.0
        self._folding: asyncio.Task | None = None

    def messages(self, system: str) -> list[dict[str, Any]]:
        """The system prompt (with the summary, when there is one) and every turn kept."""
        if time.monotonic() - self.last_at > self.idle_s:
            self.summary, self.turns = "", []
        sys_msg = system + (f"\n\nEarlier in this conversation: {self.summary}" if self.summary else "")
        return [{"role": "system", "content": sys_msg}] + [m for t in self.turns for m in t]

    def add(self, turn: list[dict[str, Any]]) -> None:
        """A finished turn; its long tool answers cut down (the summary says what came of them)."""
        if self.turns and time.monotonic() - self.last_at > self.idle_s:
            self.summary, self.turns = "", []  # a quick command after a quiet while starts over too
        kept = []
        for m in turn:
            if m.get("role") == "tool" and len(m.get("content") or "") > TOOL_KEPT:
                m = {**m, "content": m["content"][:TOOL_KEPT] + "…"}
            kept.append(m)
        self.turns.append(kept)
        self.last_at = time.monotonic()

    def note(self, said: str, reply: str) -> None:
        """A turn done without the agent ("pause"): it still happened. One that only said it
        didn't follow isn't kept (see MISSED)."""
        if MISSED.match(reply or "") or reply == NOT_GOT:
            return
        self.add([{"role": "user", "content": said}, {"role": "assistant", "content": reply}])

    def size(self) -> int:
        return len(self.summary) + sum(len(json.dumps(m, ensure_ascii=False)) for t in self.turns for m in t)

    def fold_later(self, http: httpx.AsyncClient, url: str, model: str) -> None:
        """Past COMPACT_AT, fold the older turns into the summary, in the background."""
        if self.size() > self.compact_at and len(self.turns) > self.keep_turns and not (self._folding and not self._folding.done()):
            self._folding = asyncio.create_task(self.fold(http, url, model), name="voice-fold")

    async def settle(self) -> None:
        """Wait for a fold under way, so a turn sees the conversation as it'll be."""
        if self._folding and not self._folding.done():
            with contextlib.suppress(Exception):
                await self._folding

    async def fold(self, http: httpx.AsyncClient, url: str, model: str) -> None:
        old, n = self.turns[:-self.keep_turns], len(self.turns) - self.keep_turns
        if n <= 0:
            return
        lines = [f"(Summary so far: {self.summary})"] if self.summary else []
        for m in (m for t in old for m in t):
            if m.get("role") == "user":
                lines.append(f"Them: {m.get('content')}")
            elif m.get("role") == "assistant":
                for c in m.get("tool_calls") or []:
                    lines.append(f"MEH. called {c['function'].get('name')} {c['function'].get('arguments')}")
                if m.get("content"):
                    lines.append(f"MEH.: {m['content']}")
            elif m.get("role") == "tool":
                lines.append(f"  → {str(m.get('content'))[:400]}")
        try:
            msg = await chat(http, url, {"model": model, "temperature": 0, "max_tokens": 300, "messages": [
                {"role": "system", "content": COMPACT}, {"role": "user", "content": "\n".join(lines)}]}, timeout=30)
            summary = re.sub(r"<think>.*?(</think>|$)", "", msg.get("content") or "", flags=re.S | re.I).strip()
        except Exception as e:
            log.warning("voice agent: couldn't fold the conversation (%s); keeping just what was said", e)
            summary = ""
        if not summary:  # the LLM's down: what they said and what MEH. answered, one line a turn
            gist = []
            for t in old:
                said = next((m["content"] for m in t if m.get("role") == "user"), "")
                did = next((m["content"] for m in reversed(t) if m.get("role") == "assistant" and m.get("content")), "")
                gist.append(f"{said.splitlines()[-1] if said else ''} → {did}")
            summary = " ".join(filter(None, [self.summary, *gist]))[-3000:]
        self.summary = summary
        self.turns = self.turns[n:]
        log.info("voice agent: folded %d turns into %d characters of summary", n, len(summary))


async def run(http: httpx.AsyncClient, url: str, model: str, text: str, act: Act,
              context: str = "", hints: list[str] | None = None, household: str | None = None,
              doing: Callable[[str], Awaitable[None]] | None = None,
              convo: Conversation | None = None) -> dict[str, Any]:
    """Understand `text` and do it. {"reply", "go", "intent": {"action": "agent", "steps": [...]}}.
    Raises when the LLM can't be reached, so the caller can fall back to simple rules. `doing`:
    told what each step is, for the screen. `convo`: the conversation so far, which this turn joins."""
    convo = convo if convo is not None else Conversation()
    await convo.settle()
    said = turn_text(text, context)
    if hints:
        said += ("\n(Titles in their library that sound close to what they said: " + "; ".join(hints)
                 + ". If one is clearly what they meant, use it exactly.)")
    messages = convo.messages(SYSTEM.format(household=household or "the household")) + [{"role": "user", "content": said}]
    start = len(messages) - 1

    told: list[str] = []  # a story it was asked for: the answer, as it is (the agent would cut it down)

    def done(reply: str, final_said: bool = False) -> dict[str, Any]:
        """The turn's answer. A turn that did something joins the conversation, without the nudge
        (scaffolding: kept, it shows a tool-less answer as normal). One that did nothing is left to
        the caller, which may do it another way and notes what came of it."""
        if told and told[-1] not in reply:
            reply = told[-1]
        if steps:
            turn = messages[start:] + ([] if final_said else [{"role": "assistant", "content": reply}])
            if nudge_at is not None:
                turn = turn[:nudge_at - start] + turn[nudge_at - start + 2:]
            convo.add(turn)
        return {"reply": reply, "go": go, "intent": {"action": "agent", "steps": steps}}
    offered = tools_for(getattr(act, "send_to", None))
    tools = [{"type": "function", "function": t} for t in offered]
    look = getattr(act, "look", None)
    steps: list[dict[str, Any]] = []
    nudged = False
    nudge_at: int | None = None
    replies: list[str] = []
    go: dict[str, Any] | None = None
    for _ in range(MAX_ROUNDS):
        try:
            msg = await chat(http, url, {"model": model, "temperature": 0, "max_tokens": 400, "tools": tools,
                                         "messages": messages}, timeout=20)
        except Exception:
            if not steps:
                raise  # nothing done yet: the caller falls back to simple rules (and notes the turn)
            log.warning("voice agent: the LLM stopped answering after %s", steps, exc_info=True)
            return done(" ".join(replies) or "That didn't work.")
        calls = msg.get("tool_calls") or []
        if not calls:
            reply = spoken(msg.get("content") or "")
            if not steps and not nudged:  # it talked, or said it did something, without doing it: once more
                nudged, nudge_at = True, len(messages)
                log.info("voice agent: answered %r without a tool; asking again", (msg.get("content") or "")[:200])
                messages += [{"role": "assistant", "content": msg.get("content") or ""},
                             {"role": "user", "content": NUDGE if reply is None else UNDONE}]
                continue
            return done(reply or " ".join(replies) or (NOT_GOT if not steps else "Done."))
        messages.append({"role": "assistant", "content": msg.get("content") or "", "tool_calls": calls})
        looked = failed = False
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
                if name == "story" and isinstance(result, dict) and result.get("story"):
                    told.append(result["story"])
            elif any(t["name"] == name for t in offered):
                try:
                    out = await act(intent_for(name, args), text)
                except Exception:
                    log.exception("voice agent: %s %s failed", name, args)
                    out = {"reply": "That didn't work.", "go": None}
                if out.get("reply"):
                    replies.append(out["reply"])
                    failed = failed or bool(FAILED.match(out["reply"]))
                go = out["go"] if out.get("go") else None if name in PLAYING else go
                result = {"done": out.get("reply") or "done"}
            else:
                result = {"error": f"no tool {name}"}
            messages.append({"role": "tool", "tool_call_id": c.get("id") or name,
                             "content": json.dumps(result, ensure_ascii=False)[:TOOL_MAX]})
        if not looked and not failed:  # it only did things, and they worked: that's the answer, no round trip to say so
            return done(" ".join(replies) or spoken(msg.get("content") or "") or "Done.")
        if told and all(c.get("function", {}).get("name") == "story" for c in calls):
            return done(told[-1])  # the story was all they asked for: it's the answer, no round trip to repeat it
        if failed:
            replies = [r for r in replies if not FAILED.match(r)]  # it gets another go; its last word says how that went
    return done(" ".join(replies) or "I couldn't work that out.")


def turn_text(text: str, context: str = "") -> str:
    """What a turn's user message says: when, what was on, and what they said."""
    return f"{context}\nThey said: “{text}”" if context else f"They said: “{text}”"


def now_line(now: dt.datetime | None = None) -> str:
    n = now or dt.datetime.now()
    return n.strftime("It's %A, %-I:%M %p.")


def clock(ms: int) -> str:
    s = max(0, int(ms // 1000))
    return f"{s // 3600}:{s % 3600 // 60:02d}:{s % 60:02d}" if s >= 3600 else f"{s // 60}:{s % 60:02d}"

