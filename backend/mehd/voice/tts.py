"""Spoken replies: the voice bubble's reply said out loud, through an OpenAI-style
/audio/speech endpoint (Drama 3 on the home LLM box), played on the box with pw-play.

One reply at a time: a new one, or pressing the talk button, cuts the last one off. A long one (a
movie's story) is said a few sentences at a time, back to back, the next piece made while one
plays: the first is heard in seconds, and no piece runs into Drama 3's length cap. While it
talks, what's playing is turned down a little (both mix in PipeWire) and back up after. A failure is only logged: the
reply is on screen anyway.
"""
from __future__ import annotations

import asyncio
import base64
import contextlib
import logging
import re
import shutil
import tempfile
from collections.abc import Awaitable, Callable
from pathlib import Path

import httpx

log = logging.getLogger(__name__)

SEED = 4242
# Without a reference clip Drama 3 makes up a new voice for each reply, whatever the direction and
# seed (the text changes the draw). With one (VOICE.wav, and what it says in VOICE.txt) it clones it.
FRAMES_PER_CHAR = 2.5  # n_predict: Drama 3 stops at 512 frames (~23 s) unless told more; ~1 frame per 46 ms
# A long reply is said in pieces of whole sentences, about this long. Drama 3 makes one piece at a time
# at 1.1-2.4x the length of its speech (daedalus, 2026-12-20), so each piece waits that much longer than
# the last one takes to play: short pieces make that a pause between sentences, not a long silence.
PIECE_CHARS = 180


def pieces(text: str, most: int = PIECE_CHARS) -> list[str]:
    """`text` in pieces of whole sentences, each at most `most` long (a longer sentence is a piece of its own)."""
    out: list[str] = []
    for s in re.split(r"(?<=[.!?])\s+", text):
        if out and len(out[-1]) + 1 + len(s) <= most:
            out[-1] += " " + s
        elif s:
            out.append(s)
    return out


def speakable(reply: str) -> str:
    """The reply as it should sound: no quote marks or ellipses, times said as times."""
    text = re.sub(r"[“”\"«»]", "", reply)
    text = text.replace("…", ".").replace(" · ", ", ")
    text = re.sub(r"\b(\d{1,2}):(\d{2}):(\d{2})\b",
                  lambda m: f"{int(m[1])} hour{'s' if int(m[1]) != 1 else ''} {int(m[2])}", text)
    return re.sub(r"\s+", " ", text).strip()


class Speaker:
    def __init__(self, http: httpx.AsyncClient, url: str, model: str = "drama-3", style: str = "",
                 player: str = "pw-play", voice: Path | None = None):
        self.http, self.url, self.model, self.style, self.player = http, url.rstrip("/"), model, style, player
        self._task: asyncio.Task | None = None
        self._proc: asyncio.subprocess.Process | None = None
        self._voice: tuple[str, str] | None = None  # (wav as base64, its transcript)
        if voice and voice.is_file() and voice.with_suffix(".txt").is_file():
            self._voice = (base64.b64encode(voice.read_bytes()).decode(),
                           voice.with_suffix(".txt").read_text().strip())
        elif voice:
            log.warning("speak: no voice clip at %s (and its .txt), each reply gets its own voice", voice)

    @property
    def available(self) -> bool:
        return bool(shutil.which(self.player))

    async def audio(self, text: str) -> bytes:
        said = f"{self.style} {text}".strip() if self.style else text
        body = {"model": self.model, "input": said, "response_format": "wav", "seed": SEED,
                "n_predict": min(3500, int(len(said) * FRAMES_PER_CHAR) + 200)}
        if self._voice:
            body["speaker_ref_b64"], body["speaker_ref_text"] = self._voice
        r = await self.http.post(f"{self.url}/audio/speech", timeout=60, json=body)
        if r.status_code == 400 and self._voice and "speaker_ref" in r.text:
            # this server can't clone (an mmproj without the speaker encoder): speak without it
            log.warning("speak: the TTS server can't use the voice clip, speaking without it: %s", r.text[:200])
            self._voice = None
            return await self.audio(text)
        r.raise_for_status()
        return r.content

    def say(self, reply: str, duck: Callable[[bool], Awaitable[None]] | None = None) -> None:
        """Say it (in the background), cutting off whatever it was saying."""
        text = speakable(reply)
        if not text:
            return
        self.stop()
        self._task = asyncio.create_task(self._say(text, duck), name="speak")

    def stop(self) -> None:
        if self._proc and self._proc.returncode is None:
            with contextlib.suppress(ProcessLookupError):
                self._proc.kill()
        if self._task and not self._task.done():
            self._task.cancel()

    async def close(self) -> None:
        self.stop()
        if self._task:
            with contextlib.suppress(asyncio.CancelledError, Exception):
                await self._task

    async def _say(self, text: str, duck: Callable[[bool], Awaitable[None]] | None) -> None:
        ducked = False
        parts = pieces(text)

        def make(part: str) -> asyncio.Task:
            t = asyncio.create_task(self.audio(part))
            t.add_done_callback(lambda t: t.cancelled() or t.exception())  # one left unheard: no warning
            return t
        coming: asyncio.Task | None = make(parts[0])
        with tempfile.NamedTemporaryFile(suffix=".wav", prefix="meh-say-") as f:
            try:
                for i in range(len(parts)):
                    assert coming is not None
                    wav = await coming
                    coming = make(parts[i + 1]) if i + 1 < len(parts) else None
                    Path(f.name).write_bytes(wav)
                    if duck and not ducked:
                        await duck(True)
                        ducked = True
                    self._proc = await asyncio.create_subprocess_exec(
                        self.player, f.name, stdout=asyncio.subprocess.DEVNULL, stderr=asyncio.subprocess.DEVNULL)
                    await self._proc.wait()
            except asyncio.CancelledError:
                raise
            except Exception as e:
                log.info("speak: %r didn't get (all) said: %s", text[:80], e)
            finally:
                if coming is not None:
                    coming.cancel()
                if self._proc and self._proc.returncode is None:
                    with contextlib.suppress(ProcessLookupError):
                        self._proc.kill()
                if ducked and duck:
                    with contextlib.suppress(Exception):
                        await asyncio.shield(duck(False))
