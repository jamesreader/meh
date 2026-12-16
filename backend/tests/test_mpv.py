import asyncio
import json

import pytest

from mehd.player import Mpv, MpvError


async def fake_mpv_server(path, seen: list):
    async def handle(reader, writer):
        while line := await reader.readline():
            msg = json.loads(line)
            seen.append(msg["command"])
            rid = msg["request_id"]
            if msg["command"][0] == "get_property" and msg["command"][1] == "nope":
                reply = {"request_id": rid, "error": "property not found"}
            else:
                reply = {"request_id": rid, "error": "success", "data": "v"}
            # an unrelated event interleaved before the reply, like real mpv does
            writer.write((json.dumps({"event": "property-change", "id": 101, "name": "time-pos", "data": 12.5}) + "\n").encode())
            writer.write((json.dumps(reply) + "\n").encode())
            await writer.drain()

    return await asyncio.start_unix_server(handle, path=str(path))


async def test_commands_events_and_errors(tmp_path):
    sock = tmp_path / "mpv.sock"
    seen: list = []
    server = await fake_mpv_server(sock, seen)
    mpv = Mpv(sock, spawn=False)
    events = []
    mpv.on_event(events.append)
    try:
        assert await mpv.get("pause") == "v"
        await mpv.load("http://x/file.mkv", start_seconds=61.5, title="A, B")
        with pytest.raises(MpvError, match="property not found"):
            await mpv.get("nope")
    finally:
        await mpv.close(quit_player=False)
        server.close()
    assert seen[1] == ["loadfile", "http://x/file.mkv", "replace", -1, "start=61.500,force-media-title=A  B"]
    assert any(e.get("name") == "time-pos" and e.get("data") == 12.5 for e in events)


async def test_the_shells_embedded_mpv_is_used_when_it_answers(tmp_path):
    shell = tmp_path / "shell.sock"
    seen: list = []
    server = await fake_mpv_server(shell, seen)
    # mehd's own mpv can't start here: only the shell's socket can answer
    mpv = Mpv(tmp_path / "own.sock", mpv_bin=str(tmp_path / "no-such-mpv"), shell_socket=shell)
    try:
        await mpv.seek(42.5, "absolute")
        assert mpv.embedded
    finally:
        await mpv.close()  # the shell's mpv lives with the shell: no "quit"
        server.close()
    assert seen == [["seek", 42.5, "absolute"]]


async def test_moves_to_the_shell_once_it_comes_up(tmp_path):
    own_seen: list = []
    shell_seen: list = []
    own = await fake_mpv_server(tmp_path / "own.sock", own_seen)
    mpv = Mpv(tmp_path / "own.sock", spawn=False, shell_socket=tmp_path / "shell.sock")
    try:
        await mpv.use_shell_if_up()  # no shell yet: stays on its own
        await mpv.get("pause")
        assert not mpv.embedded
        shell = await fake_mpv_server(tmp_path / "shell.sock", shell_seen)
        await mpv.use_shell_if_up()
        await mpv.get("pause")
        assert mpv.embedded
    finally:
        await mpv.close()
        own.close()
        shell.close()
    assert own_seen == [["get_property", "pause"], ["quit"]] and shell_seen == [["get_property", "pause"]]
