"""The mic: 16 kHz mono 16-bit PCM, the way the speech-to-text wants it.

pw-record (PipeWire, which runs in the kiosk session) or arecord reads the mic and writes raw
samples to a pipe. MEH_VOICE_MIC picks the device (a PipeWire node name, or an ALSA device for
arecord); unset, the default source.
"""

import array
import asyncio
import contextlib
import io
import math
import shutil
import wave
from collections.abc import AsyncIterator, Awaitable, Callable

RATE = 16000
CHUNK = 1600  # bytes: 800 samples, 50 ms


def capture_command(device: str | None = None) -> list[str] | None:
    if shutil.which("pw-record"):
        cmd = ["pw-record", "--rate", str(RATE), "--channels", "1", "--format", "s16", "--raw"]
        return cmd + (["--target", device] if device else []) + ["-"]
    if shutil.which("arecord"):
        cmd = ["arecord", "-q", "-t", "raw", "-f", "S16_LE", "-r", str(RATE), "-c", "1"]
        return cmd + (["-D", device] if device else [])
    return None


async def mic_chunks(device: str | None = None) -> AsyncIterator[bytes]:
    """50 ms chunks from the mic until the caller stops reading."""
    cmd = capture_command(device)
    if cmd is None:
        raise OSError("no recorder (pw-record or arecord) on this machine")
    proc = await asyncio.create_subprocess_exec(*cmd, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.DEVNULL)
    try:
        assert proc.stdout
        while True:
            try:
                yield await proc.stdout.readexactly(CHUNK)
            except asyncio.IncompleteReadError:
                raise OSError("the mic stopped (is one plugged in?)") from None
    finally:
        with contextlib.suppress(ProcessLookupError):
            proc.terminate()
        with contextlib.suppress(Exception):
            await asyncio.wait_for(proc.wait(), 2)


def level(chunk: bytes) -> float:
    """Loudness of a chunk, 0..1 (RMS of full scale)."""
    a = array.array("h")
    a.frombytes(chunk[: len(chunk) // 2 * 2])
    if not a:
        return 0.0
    return math.sqrt(sum(x * x for x in a) / len(a)) / 32768


def boost(pcm: bytes, peak: float = 0.7, most: float = 8.0) -> bytes:
    """Louder, for speech-to-text: the W3 remote's mic is quiet even at full capture volume (normal
    speech peaks around 5% of full scale), and Granite mishears short quiet words ("pause" as
    "paz"). Scales the clip so its loudest sample reaches `peak`, by at most `most` times."""
    a = array.array("h", pcm[: len(pcm) // 2 * 2])
    top = max((abs(x) for x in a), default=0)
    if not top:
        return pcm
    g = min(most, peak * 32767 / top)
    if g <= 1.05:
        return pcm
    return array.array("h", (max(-32768, min(32767, int(x * g))) for x in a)).tobytes()


def wav_bytes(pcm: bytes, rate: int = RATE) -> bytes:
    buf = io.BytesIO()
    with wave.open(buf, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(rate)
        w.writeframes(pcm)
    return buf.getvalue()


class Utterance:
    """One thing said. Ends when stop() is called (the talk button let go), after `max_s`, or,
    when listening hands-free (a tap, or the UI's Talk button), once speech has started and then
    `quiet_s` of quiet follows; and gives up after `wait_s` with no speech at all.

    `quiet_s` was 0.9 s until 2026-12-19: "rewind ... five minutes" ended at the breath after
    "rewind". A mic that goes dead silent (exact zeros) after speech has been let go of (the W3
    remote streams sound only while its mic button is held): that ends it after `released_s`."""

    def __init__(self, chunks: AsyncIterator[bytes], hands_free: bool = True, max_s: float = 15.0,
                 quiet_s: float = 1.5, wait_s: float = 5.0, released_s: float = 0.2):
        self.chunks = chunks
        self.hands_free = hands_free
        self.max_s, self.quiet_s, self.wait_s, self.released_s = max_s, quiet_s, wait_s, released_s
        self._stop = asyncio.Event()
        self.heard_speech = False
        self.ended = ""  # why it ended: stopped, released, quiet, nothing, longest

    def stop(self) -> None:
        self._stop.set()

    async def record(self, on_level: Callable[[float], Awaitable[None]] | None = None) -> bytes:
        pcm = bytearray()
        per_s = RATE * 2
        floor: list[float] = []
        quiet = dead = 0.0
        sent = -1.0
        it = self.chunks.__aiter__()
        try:
            while not self._stop.is_set():
                nxt = asyncio.ensure_future(it.__anext__())
                stop = asyncio.ensure_future(self._stop.wait())
                done, _ = await asyncio.wait({nxt, stop}, return_when=asyncio.FIRST_COMPLETED)
                stop.cancel()
                if nxt not in done:
                    nxt.cancel()
                    with contextlib.suppress(asyncio.CancelledError, StopAsyncIteration):
                        await nxt
                    break
                try:
                    chunk = nxt.result()
                except StopAsyncIteration:
                    break
                pcm += chunk
                t = len(pcm) / per_s
                lv = level(chunk)
                if len(floor) < 6:
                    floor.append(lv)
                threshold = max(0.015, 3 * (sorted(floor)[len(floor) // 2] if floor else 0))
                if lv > threshold:
                    self.heard_speech = True
                    quiet = dead = 0.0
                else:
                    quiet += len(chunk) / per_s
                    dead = dead + len(chunk) / per_s if not chunk.strip(b"\0") else 0.0
                if on_level and t - sent >= 0.1:
                    sent = t
                    await on_level(min(1.0, lv * 8))
                if t >= self.max_s:
                    self.ended = "longest"
                    break
                if self.hands_free and self.heard_speech and dead >= self.released_s:
                    self.ended = "released"
                    break
                if self.hands_free and (self.heard_speech and quiet >= self.quiet_s or not self.heard_speech and t >= self.wait_s):
                    self.ended = "quiet" if self.heard_speech else "nothing"
                    break
            else:
                self.ended = "stopped"
        finally:
            with contextlib.suppress(Exception):
                await it.aclose()  # type: ignore[attr-defined]
        return bytes(pcm)
