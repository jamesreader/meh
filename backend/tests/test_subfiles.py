import json
import os
import stat

import pytest

from mehd import subfiles
from mehd.subfiles import SubtitleFiles, beside, built_in


def episode(file, streams):
    return {"ratingKey": "9", "Media": [{"Part": [{"file": file, "Stream": streams}]}]}


def test_built_in_finds_an_english_text_track_with_no_file_beside_it():
    srt = {"streamType": 3, "codec": "srt", "index": 2, "languageCode": "eng"}
    pgs = {"streamType": 3, "codec": "pgs", "index": 3, "languageCode": "eng"}
    forced = {**srt, "index": 4, "forced": True}
    sdh = {**srt, "index": 5, "title": "English SDH"}
    assert built_in(episode("/v/a.mkv", [pgs, forced, sdh, srt])) == [("/v/a.mkv", 2)]
    assert built_in(episode("/v/a.mkv", [pgs, forced])) == []  # pictures, or only the foreign bits
    beside_it = {"streamType": 3, "codec": "srt", "key": "/library/streams/7", "languageCode": "eng"}
    assert built_in(episode("/v/a.mkv", [srt, beside_it])) == []  # already readable
    assert beside("/v/Show - S01E01 - Pilot Bluray-720p.mkv").name == "Show - S01E01 - Pilot Bluray-720p.en.srt"


def fake_ffmpeg(tmp_path, cues=30, sleep=0):
    lines = "".join(f"{i}\\n00:00:{i:02d},000 --> 00:00:{i:02d},900\\nLine {i}\\n\\n" for i in range(1, cues + 1))
    script = tmp_path / "ffmpeg"
    wait = f"exec sleep {sleep}\n" if sleep else ""  # exec: killing it kills the sleep, as with ffmpeg
    script.write_text(f'#!/bin/sh\n{wait}for a; do last="$a"; done\nprintf "{lines}" > "$last"\n')
    script.chmod(script.stat().st_mode | stat.S_IEXEC)
    return str(script)


class Server:
    def __init__(self, metas, streaming=False):
        self.metas, self.streaming, self.refreshed = metas, streaming, []

    async def sections(self):
        return [{"id": "1", "type": "movie"}, {"id": "2", "type": "show"}]

    async def _get(self, path, **params):
        if path == "/status/sessions":
            return {"size": 1 if self.streaming else 0}
        if params.get("type") == 2:
            return {"Metadata": [{"ratingKey": "show"}]}
        return {"Metadata": [{"ratingKey": rk} for rk, m in self.metas.items() if m["kind"] == 1]}

    async def all_leaves(self, show):
        return [{"ratingKey": rk} for rk, m in self.metas.items() if m["kind"] == 4]

    async def metadata(self, rk):
        return self.metas[rk]["meta"]

    async def refresh_item(self, rk):
        self.refreshed.append(rk)


class D:
    def __init__(self, server):
        self.server = server


async def test_a_pass_writes_the_file_beside_the_video_and_asks_plex_to_look(tmp_path):
    vids = tmp_path / "media"
    vids.mkdir()
    ep, movie, pics = vids / "ep.mkv", vids / "movie.mkv", vids / "pics.mkv"
    for v in (ep, movie, pics):
        v.write_bytes(b"x")
    srt = {"streamType": 3, "codec": "subrip", "index": 2, "languageCode": "eng"}
    server = Server({
        "1": {"kind": 1, "meta": episode(str(movie), [srt])},
        "2": {"kind": 4, "meta": episode(str(ep), [srt])},
        "3": {"kind": 4, "meta": episode(str(pics), [{**srt, "codec": "pgs"}])},
        "4": {"kind": 4, "meta": episode(str(vids / "gone.mkv"), [srt])},  # not readable from this box
    })
    order = []
    sf = SubtitleFiles(D(server), tmp_path / "state" / "subtitle-files.json", ffmpeg=fake_ffmpeg(tmp_path))
    real = sf.copy

    async def copy(video, index):
        order.append(os.path.basename(video))
        return await real(video, index)
    sf.copy = copy
    assert await sf.pass_once() == 2
    assert order == ["ep.mkv", "movie.mkv"]  # shows first
    assert "Line 30" in beside(str(ep)).read_text()
    assert server.refreshed == ["2", "1"]
    assert not list(vids.glob("*.part"))
    kept = json.loads((tmp_path / "state" / "subtitle-files.json").read_text())
    assert kept == {str(ep): "copied", str(movie): "copied"}
    assert sf.status() == {"copied": 2, "failed": 0, "waiting": 0, "now": None}
    assert await sf.pass_once() == 0  # done ones aren't copied again


async def test_a_bad_copy_is_kept_as_failed_and_leaves_nothing_beside_the_video(tmp_path):
    v = tmp_path / "v.mkv"
    v.write_bytes(b"x")
    sf = SubtitleFiles(D(Server({})), tmp_path / "s.json", ffmpeg=fake_ffmpeg(tmp_path, cues=3))
    assert await sf.copy(str(v), 2) == "failed: hardly any lines"
    assert not beside(str(v)).exists()


async def test_a_copy_stops_when_plex_starts_streaming(tmp_path, monkeypatch):
    monkeypatch.setattr(subfiles, "WATCH_S", 0.05)
    v = tmp_path / "v.mkv"
    v.write_bytes(b"x")
    server = Server({}, streaming=True)
    sf = SubtitleFiles(D(server), tmp_path / "s.json", ffmpeg=fake_ffmpeg(tmp_path, sleep=5))
    assert await sf.copy(str(v), 2) == "busy"
    assert not beside(str(v)).exists()


async def test_an_mkv_is_fed_no_faster_than_the_cap(tmp_path):
    import time

    v = tmp_path / "v.mkv"
    v.write_bytes(b"x" * 1_000_000)
    got = bytearray()

    class Writer:
        def write(self, b):
            got.extend(b)

        async def drain(self):
            pass

        def close(self):
            pass

    t = time.monotonic()
    await SubtitleFiles._feed(str(v), Writer(), rate=2_000_000)
    assert len(got) == 1_000_000 and time.monotonic() - t >= 0.45


async def test_a_copy_cut_short_by_a_restart_is_tried_again(tmp_path):
    v = tmp_path / "v.mkv"
    v.write_bytes(b"x")
    script = tmp_path / "ffmpeg"
    script.write_text("#!/bin/sh\nexit 255\n")
    script.chmod(script.stat().st_mode | stat.S_IEXEC)
    state = tmp_path / "s.json"
    state.write_text(json.dumps({"/a.mkv": "failed: ffmpeg 255: ", "/b.mkv": "copied", "/c.mkv": "failed: hardly any lines"}))
    sf = SubtitleFiles(D(Server({})), state, ffmpeg=str(script))
    assert sf.done == {"/b.mkv": "copied", "/c.mkv": "failed: hardly any lines"}
    assert await sf.copy(str(v), 2) == "busy"
