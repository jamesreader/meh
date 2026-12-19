"""mpv over its JSON IPC socket.

One long-lived mpv process (--idle) owns the screen during playback. We send commands with
request ids and get property changes and events back on the same socket.
Docs: https://mpv.io/manual/stable/#json-ipc
"""

import asyncio
import contextlib
import itertools
import json
import logging
from collections.abc import Awaitable, Callable
from pathlib import Path
from typing import Any

log = logging.getLogger(__name__)

EventHandler = Callable[[dict[str, Any]], Awaitable[None] | None]

# Remote-friendly key bindings for playback (OK pauses, Back opens MEH.'s player screen).
INPUT_CONF = Path(__file__).with_name("input.conf")

# Zero-copy VA-API needs an EGL-capable mpv (Ubuntu's is); gpu-next is the modern renderer.
# Subtitles: prefer English and fall back to any full track, so they come up even before
# mehd makes its own pick (tracks.py).
DEFAULT_ARGS = (
    "--idle=yes",
    "--force-window=no",
    "--fullscreen=yes",
    "--hwdec=vaapi",
    "--vo=gpu-next",
    "--keep-open=no",
    "--ytdl=yes",
    "--input-default-bindings=yes",
    "--input-ar-delay=300",  # holding Left/Right: 5 s steps, 12 a second
    "--input-ar-rate=12",
    f"--input-conf={INPUT_CONF}",
    "--osc=yes",
    "--slang=en,eng",
    "--subs-fallback=yes",
    "--sub-visibility=yes",
    "--title=${?media-title:${media-title}}${!media-title:MEH.}",
)


class MpvError(RuntimeError):
    pass


class Mpv:
    """mpv over IPC. If the native shell is running (its socket answers at `shell_socket`), that is
    the player: the shell embeds mpv under the UI in one window (`embedded`). Otherwise mehd starts
    its own mpv, which opens its own window."""

    def __init__(self, socket_path: Path, mpv_bin: str = "mpv", extra_args: tuple[str, ...] = (),
                 spawn: bool = True, shell_socket: Path | None = None):
        self.socket_path = Path(socket_path)
        self.shell_socket = Path(shell_socket) if shell_socket else None
        self.embedded = False
        self.mpv_bin = mpv_bin
        self.extra_args = extra_args
        self.spawn = spawn
        self._proc: asyncio.subprocess.Process | None = None
        self._reader: asyncio.StreamReader | None = None
        self._writer: asyncio.StreamWriter | None = None
        self._read_task: asyncio.Task | None = None
        self._ids = itertools.count(1)
        self._pending: dict[int, asyncio.Future] = {}
        self._handlers: list[EventHandler] = []
        self._lock = asyncio.Lock()

    # ---- lifecycle ---------------------------------------------------------------------------

    @property
    def connected(self) -> bool:
        return self._writer is not None and not self._writer.is_closing()

    async def start(self, timeout: float = 10.0) -> None:
        async with self._lock:
            if self.connected:
                return
            if self.shell_socket:
                with contextlib.suppress(OSError):
                    self._reader, self._writer = await asyncio.open_unix_connection(str(self.shell_socket))
            self.embedded = self.connected
            if self.embedded:
                log.info("mpv: using the shell's embedded player")
                self._read_task = asyncio.create_task(self._read_loop(), name="mpv-ipc-reader")
                return
            if self.spawn and (self._proc is None or self._proc.returncode is not None):
                with contextlib.suppress(FileNotFoundError):
                    self.socket_path.unlink()
                self._proc = await asyncio.create_subprocess_exec(
                    self.mpv_bin, *DEFAULT_ARGS, f"--input-ipc-server={self.socket_path}",
                    *self.extra_args,
                    stdout=asyncio.subprocess.DEVNULL, stderr=asyncio.subprocess.DEVNULL,
                )
            deadline = asyncio.get_running_loop().time() + timeout
            while True:
                try:
                    self._reader, self._writer = await asyncio.open_unix_connection(str(self.socket_path))
                    break
                except (FileNotFoundError, ConnectionRefusedError):
                    if asyncio.get_running_loop().time() > deadline:
                        raise MpvError(f"mpv IPC socket never came up at {self.socket_path}")
                    await asyncio.sleep(0.1)
            self._read_task = asyncio.create_task(self._read_loop(), name="mpv-ipc-reader")

    async def shell_up(self) -> bool:
        """The UI's shell is running, with its mpv answering on shell_socket."""
        if not self.shell_socket:
            return False
        try:
            _, w = await asyncio.open_unix_connection(str(self.shell_socket))
        except OSError:
            return False
        w.close()
        return True

    async def use_shell_if_up(self) -> None:
        """Before a new video: if the shell has come up since we started our own mpv, move to its
        mpv (quitting ours), so the next video plays under the UI."""
        if self.embedded or not await self.shell_up():
            return
        await self.close()
        await self.start()

    async def close(self, quit_player: bool = True) -> None:
        if quit_player and self.connected and not self.embedded:  # the shell's mpv lives with the shell
            with contextlib.suppress(Exception):
                await asyncio.wait_for(self.command("quit"), 2)
        if self._writer:
            self._writer.close()
        if self._read_task:
            self._read_task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await self._read_task
        if self._proc and self._proc.returncode is None:
            with contextlib.suppress(ProcessLookupError):
                self._proc.terminate()
            with contextlib.suppress(asyncio.TimeoutError):
                await asyncio.wait_for(self._proc.wait(), 5)
        self._reader = self._writer = None

    # ---- protocol ----------------------------------------------------------------------------

    def on_event(self, handler: EventHandler) -> None:
        self._handlers.append(handler)

    def off_event(self, handler: EventHandler) -> None:
        if handler in self._handlers:
            self._handlers.remove(handler)

    async def command(self, *args: Any, timeout: float = 5.0) -> Any:
        if not self.connected:
            await self.start()
        assert self._writer is not None
        rid = next(self._ids)
        fut: asyncio.Future = asyncio.get_running_loop().create_future()
        self._pending[rid] = fut
        self._writer.write((json.dumps({"command": list(args), "request_id": rid}) + "\n").encode())
        await self._writer.drain()
        try:
            return await asyncio.wait_for(fut, timeout)
        finally:
            self._pending.pop(rid, None)

    async def _read_loop(self) -> None:
        assert self._reader is not None
        try:
            while line := await self._reader.readline():
                try:
                    msg = json.loads(line)
                except ValueError:
                    log.warning("mpv: unparseable IPC line %r", line[:200])
                    continue
                rid = msg.get("request_id")
                if rid is not None and "error" in msg and rid in self._pending:
                    fut = self._pending[rid]
                    if not fut.done():
                        if msg["error"] == "success":
                            fut.set_result(msg.get("data"))
                        else:
                            fut.set_exception(MpvError(msg["error"]))
                elif "event" in msg:
                    await self._dispatch(msg)
        finally:
            for fut in self._pending.values():
                if not fut.done():
                    fut.set_exception(MpvError("mpv IPC connection closed"))
            self._writer = None
            await self._dispatch({"event": "ipc-closed"})

    async def _dispatch(self, msg: dict[str, Any]) -> None:
        for h in list(self._handlers):
            try:
                res = h(msg)
                if asyncio.iscoroutine(res):
                    await res
            except Exception:  # a bad handler must not kill the reader
                log.exception("mpv event handler failed")

    # ---- conveniences ------------------------------------------------------------------------

    async def observe(self, observe_id: int, name: str) -> None:
        await self.command("observe_property", observe_id, name)

    async def get(self, name: str) -> Any:
        return await self.command("get_property", name)

    async def set(self, name: str, value: Any) -> None:
        await self.command("set_property", name, value)

    async def load(self, url: str, start_seconds: float | None = None, title: str | None = None) -> Any:
        opts = []
        if start_seconds:
            opts.append(f"start={start_seconds:.3f}")
        if title:
            # mpv's per-file option list is comma-separated; strip commas from the title
            opts.append(f"force-media-title={title.replace(',', ' ')}")
        # loadfile <url> <flags> <index> <options>: the index argument exists since mpv 0.38
        # mpv answers with {"playlist_entry_id": N}, which later events for this file carry too.
        return await self.command("loadfile", url, "replace", -1, ",".join(opts))

    async def stop(self) -> None:
        await self.command("stop")

    async def toggle_pause(self) -> None:
        await self.command("cycle", "pause")

    async def seek(self, seconds: float, mode: str = "relative") -> None:
        await self.command("seek", seconds, mode)
