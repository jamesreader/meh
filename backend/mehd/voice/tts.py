"""Spoken replies: the voice bubble's reply said out loud, through an OpenAI-style
/audio/speech endpoint (Drama 3 on the home LLM box), played on the box with pw-play.

One reply at a time: a new one, or pressing the talk button, cuts the last one off. While it
talks, what's playing is turned down a little (both mix in PipeWire) and back up after. A failure is only logged: the
reply is on screen anyway.
"""
from __future__ import annotations

import asyncio
import contextlib
import logging
import re
import shutil
import tempfile
from collections.abc import Awaitable, Callable
from pathlib import Path

import httpx

log = logging.getLogger(__name__)

SEED = 4242  # the same voice each time (Drama 3 picks one at random without a reference clip)
FRAMES_PER_CHAR = 2.5  # n_predict: Drama 3 stops at 512 frames (~23 s) unless told more; ~1 frame per 46 ms


def speakable(reply: str) -> str:
    """The reply as it should sound: no quote marks or ellipses, times said as times."""
    text = re.sub(r"[“”\"«»]", "", reply)
    text = text.replace("…", ".").replace(" · ", ", ")
    text = re.sub(r"\b(\d{1,2}):(\d{2}):(\d{2})\b",
                  lambda m: f"{int(m[1])} hour{'s' if int(m[1]) != 1 else ''} {int(m[2])}", text)
    return re.sub(r"\s+", " ", text).strip()


class Speaker:
    def __init__(self, http: httpx.AsyncClient, url: str, model: str = "drama-3", style: str = "",
                 player: str = "pw-play"):
        self.http, self.url, self.model, self.style, self.player = http, url.rstrip("/"), model, style, player
        self._task: asyncio.Task | None = None
        self._proc: asyncio.subprocess.Process | None = None

    @property
    def available(self) -> bool:
        return bool(shutil.which(self.player))

    async def audio(self, text: str) -> bytes:
        said = f"{self.style} {text}".strip() if self.style else text
        r = await self.http.post(f"{self.url}/audio/speech", timeout=60, json={
            "model": self.model, "input": said, "response_format": "wav", "seed": SEED,
            "n_predict": min(3500, int(len(said) * FRAMES_PER_CHAR) + 200)})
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
        with tempfile.NamedTemporaryFile(suffix=".wav", prefix="meh-say-") as f:
            try:
                wav = await self.audio(text)
                Path(f.name).write_bytes(wav)
                if duck:
                    await duck(True)
                    ducked = True
                self._proc = await asyncio.create_subprocess_exec(
                    self.player, f.name, stdout=asyncio.subprocess.DEVNULL, stderr=asyncio.subprocess.DEVNULL)
                await self._proc.wait()
            except asyncio.CancelledError:
                raise
            except Exception as e:
                log.info("speak: %r didn't get said: %s", text, e)
            finally:
                if self._proc and self._proc.returncode is None:
                    with contextlib.suppress(ProcessLookupError):
                        self._proc.kill()
                if ducked and duck:
                    with contextlib.suppress(Exception):
                        await asyncio.shield(duck(False))
