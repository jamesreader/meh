import asyncio
import json

import pytest

from marqueed.player import Mpv, MpvError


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
