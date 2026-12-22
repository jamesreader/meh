"""The voice loop: listen, transcribe, understand, act, and tell the UI each step.

Events (type "voice") for the UI's bubble:
  listening {level}      thinking {heard}      done {heard, reply, go}      error {heard?, reply}
"""

import asyncio
import contextlib
import logging
import time
from collections.abc import AsyncIterator, Awaitable, Callable
from typing import Any

import httpx

from . import agent
from . import intent as intents
from .audio import Utterance, boost, mic_chunks, wav_bytes
from .stt import transcribe

log = logging.getLogger(__name__)

TAP_S = 0.4  # a press shorter than this is a tap: keep listening until the speaking stops
MIN_SPEECH_S = 0.3
# The agent did nothing, though the simple rules know what was meant ("play idiocracy"): do that.
# Never "get" (a download) or "send" from a guess, nor the TV's picture menus.
BACKUP = {"play", "open", "pause", "resume", "stop", "next", "previous", "skip", "mute", "home", "back",
          "search", "volume", "seek", "tv_on", "tv_off", "screensaver", "trailers", "ambience", "youtube"}
DOWN = "The assistant isn't answering right now, so only simple commands work. Try again in a minute."

Act = Callable[[dict[str, Any], str], Awaitable[dict[str, Any]]]
Emit = Callable[[dict[str, Any]], Awaitable[None]]


class Voice:
    def __init__(self, http: httpx.AsyncClient, stt_url: str | None, act: Act, emit: Emit,
                 llm_url: str | None = None, llm_model: str = "default", mic: str | None = None,
                 chunks: Callable[[], AsyncIterator[bytes]] | None = None, household: str | None = None,
                 speak: Callable[[str], None] | None = None, hush: Callable[[], None] | None = None,
                 duck: Callable[[bool], Awaitable[None]] | None = None):
        self.http = http
        self.stt_url = stt_url
        self.llm_url, self.llm_model = llm_url, llm_model
        self.household = household
        self.act = act
        self.emit = emit
        self.speak, self.hush = speak, hush  # say a reply out loud; stop saying it
        self.duck = duck  # what's playing turned down while the mic is open (the remote hears the TV)
        self.chunks = chunks or (lambda: mic_chunks(mic))
        self.utterance: Utterance | None = None
        self._task: asyncio.Task | None = None
        self._pressed_at = 0.0
        self.convo = agent.Conversation()  # what's been said and done, for the agent

    @property
    def available(self) -> bool:
        return bool(self.stt_url)

    @property
    def busy(self) -> bool:
        return self._task is not None and not self._task.done()

    # ---- the talk button and the UI's Talk ----------------------------------------------------

    async def _tell(self, out: dict[str, Any]) -> None:
        """A finished turn (done or error) to the screen, and out loud when that's on."""
        await self.emit(out)
        if self.speak and out.get("reply"):
            self.speak(out["reply"])

    async def press(self, hands_free: bool = False) -> None:
        """Start listening; pressed again while listening, stop."""
        if self.hush:
            self.hush()  # talking over it: it stops
        if self.utterance is not None:
            self.utterance.stop()
            return
        if self.busy:  # still working out the last one
            return
        if not self.available:
            await self._tell({"type": "voice", "state": "error", "reply": "Voice needs a speech-to-text server (MEH_STT_URL)."})
            return
        self._pressed_at = time.monotonic()
        self.utterance = Utterance(self.chunks(), hands_free=hands_free)
        self._task = asyncio.create_task(self._run(self.utterance), name="voice")

    async def release(self) -> None:
        u = self.utterance
        if u is None:
            return
        if time.monotonic() - self._pressed_at < TAP_S:
            u.hands_free = True  # a tap: listen until they stop talking
        else:
            u.stop()

    async def stop(self) -> None:
        if self.utterance is not None:
            self.utterance.stop()

    async def close(self) -> None:
        if self._task:
            self._task.cancel()
            with contextlib.suppress(asyncio.CancelledError, Exception):
                await self._task

    async def _level(self, lv: float) -> None:
        await self.emit({"type": "voice", "state": "listening", "level": round(lv, 2)})

    async def _run(self, u: Utterance) -> None:
        try:
            await self.emit({"type": "voice", "state": "listening", "level": 0})
            if self.duck:
                await self.duck(True)
            try:
                pcm = await u.record(self._level)
            except OSError as e:
                log.warning("voice: no mic: %s", e)
                await self._tell({"type": "voice", "state": "error", "reply": "No microphone found."})
                return
            finally:
                self.utterance = None
                if self.duck:
                    with contextlib.suppress(Exception):
                        await asyncio.shield(self.duck(False))
            sp = sorted(u.speech_levels)
            log.info("voice: %.1fs of sound, ended: %s (room %.4f, speech median %.4f, %d of %d chunks)",
                     len(pcm) / 32000, u.ended or "stopped", u.noise, sp[len(sp) // 2] if sp else 0.0,
                     len(sp), len(pcm) // 1600)
            if not u.heard_speech or len(pcm) < MIN_SPEECH_S * 32000:
                await self._tell({"type": "voice", "state": "error", "reply": "Didn't hear anything."})
                return
            await self.hear(wav_bytes(boost(pcm)))
        except Exception:
            log.exception("voice failed")
            await self._tell({"type": "voice", "state": "error", "reply": "Something went wrong. Try again."})

    # ---- from sound, or from words ------------------------------------------------------------

    async def hear(self, wav: bytes) -> dict[str, Any]:
        await self.emit({"type": "voice", "state": "thinking", "heard": None})
        try:
            assert self.stt_url
            text = await transcribe(self.http, self.stt_url, wav)
        except Exception as e:
            log.warning("voice: speech-to-text failed: %s", e)
            out = {"type": "voice", "state": "error", "reply": "Couldn't reach speech-to-text."}
            await self._tell(out)
            return out
        if not text:
            out = {"type": "voice", "state": "error", "reply": "Didn't catch that."}
            await self._tell(out)
            return out
        return await self.say(text)

    async def ask(self, text: str, doing: str, work: Callable[[], Awaitable[str]]) -> dict[str, Any]:
        """A question answered without the agent working out what it is (the player's Who's on
        screen button): shown and said like a voice answer, and part of the conversation, so
        "what else has he been in?" follows on."""
        await self.emit({"type": "voice", "state": "thinking", "heard": text, "doing": doing})
        try:
            reply = await work()
        except Exception:
            log.exception("voice: %r failed", text)
            reply = "That didn't work."
        context_for = getattr(self.act, "context", None)
        self.convo.note(agent.turn_text(text, context_for() if context_for else ""), reply)
        out = {"type": "voice", "state": "done", "heard": text, "intent": {"action": "ask"}, "reply": reply, "go": None}
        await self._tell(out)
        return out

    async def say(self, text: str) -> dict[str, Any]:
        """Act on words (from speech-to-text, or typed for a test)."""
        out = await self._say(text)
        if self.llm_url:
            self.convo.fold_later(self.http, self.llm_url, self.llm_model)
        return out

    async def _say(self, text: str) -> dict[str, Any]:
        await self.emit({"type": "voice", "state": "thinking", "heard": text})
        t0 = time.monotonic()

        async def doing(what: str) -> None:  # the step it's on, for the screen
            await self.emit({"type": "voice", "state": "thinking", "heard": text, "doing": what})
        if hasattr(self.act, "doing"):
            self.act.doing = doing
        meant = intents.quick(text)
        down = False
        if meant is None and self.llm_url:  # a whole sentence: the agent, with MEH.'s tools
            try:
                hints_for = getattr(self.act, "hints", None)
                context_for = getattr(self.act, "context", None)
                done = await agent.run(self.http, self.llm_url, self.llm_model, text, self.act,
                                       context_for() if context_for else "",
                                       await hints_for(text) if hints_for else [], self.household, doing,
                                       self.convo)
            except Exception as e:
                log.warning("voice: the LLM didn't answer (%s); using simple rules", e)
                down = True
            else:
                meant = done.pop("intent")
                backup = intents.rules(text) if not meant.get("steps") else None
                if backup is not None and backup.get("action") in BACKUP:
                    log.info("voice: the agent did nothing for %r (it said %r); the simple rules: %s", text, done.get("reply"), backup)
                    meant = backup
                else:
                    log.info("voice: %r -> %s -> %s (%.2fs)", text, meant, done.get("reply"), time.monotonic() - t0)
                    if not meant.get("steps"):  # an answer with nothing done ("who's in this?"): noted
                        self.convo.note(agent.turn_text(text, self.act.context() if hasattr(self.act, "context") else ""), done.get("reply") or "")
                    out = {"type": "voice", "state": "done", "heard": text, "intent": meant, **done}
                    await self._tell(out)
                    return out
        if meant is None:
            meant = intents.rules(text)
        if down and meant.get("action") == "unknown":
            done = {"reply": DOWN, "go": None}
        else:
            try:
                done = await self.act(meant, text)
            except Exception:
                log.exception("voice action failed: %s", meant)
                done = {"reply": "That didn't work.", "go": None}
            if down and str(done.get("reply") or "").startswith("Couldn't find"):
                done = {"reply": DOWN, "go": None}  # the simple rules took the whole sentence for a title
        log.info("voice: %r -> %s -> %s (%.2fs)", text, meant, done.get("reply"), time.monotonic() - t0)
        if done.get("reply"):  # done without the agent: still part of the conversation
            context_for = getattr(self.act, "context", None)
            self.convo.note(agent.turn_text(text, context_for() if context_for else ""), done["reply"])
        out = {"type": "voice", "state": "done", "heard": text, "intent": meant, **done}
        await self._tell(out)
        return out
