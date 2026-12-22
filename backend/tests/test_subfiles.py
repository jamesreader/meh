import asyncio
import json
import os
import stat

import pytest

from mehd import subfiles
from mehd.subfiles import SubtitleFiles, beside, built_in, moving, plain


def no_plex():
    return None  # Plex isn't on this box: its /status/sessions decides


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


def fake_ffmpeg(tmp_path, cues=30, sleep=0, line="Line {i}"):
    lines = "".join(f"{i}\\n00:00:{i:02d},000 --> 00:00:{i:02d},900\\n{line.format(i=i)}\\n\\n" for i in range(1, cues + 1))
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
    sf = SubtitleFiles(D(server), tmp_path / "state" / "subtitle-files.json", ffmpeg=fake_ffmpeg(tmp_path), reads=no_plex)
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
    sf = SubtitleFiles(D(Server({})), tmp_path / "s.json", ffmpeg=fake_ffmpeg(tmp_path, cues=3), reads=no_plex)
    assert await sf.copy(str(v), 2) == "failed: hardly any lines"
    assert not beside(str(v)).exists()


async def test_a_copy_stops_when_plex_starts_streaming(tmp_path, monkeypatch):
    monkeypatch.setattr(subfiles, "WATCH_S", 0.05)
    v = tmp_path / "v.mkv"
    v.write_bytes(b"x")
    server = Server({}, streaming=True)
    sf = SubtitleFiles(D(server), tmp_path / "s.json", ffmpeg=fake_ffmpeg(tmp_path, sleep=5), reads=no_plex)
    assert await sf.copy(str(v), 2) == "busy"
    assert not beside(str(v)).exists()


async def test_a_copy_cut_short_by_a_restart_is_tried_again(tmp_path):
    v = tmp_path / "v.mkv"
    v.write_bytes(b"x")
    script = tmp_path / "ffmpeg"
    script.write_text("#!/bin/sh\nexit 255\n")
    script.chmod(script.stat().st_mode | stat.S_IEXEC)
    state = tmp_path / "s.json"
    state.write_text(json.dumps({"/a.mkv": "failed: ffmpeg 255: ", "/b.mkv": "copied", "/c.mkv": "failed: hardly any lines"}))
    sf = SubtitleFiles(D(Server({})), state, ffmpeg=str(script), reads=no_plex)
    assert sf.done == {"/b.mkv": "copied", "/c.mkv": "failed: hardly any lines"}
    assert await sf.copy(str(v), 2) == "busy"


def test_moving_is_plex_reading_on_through_a_video():
    assert moving({"1:5": 1_000_000}, {"1:5": 9_000_000})  # playing
    assert not moving({"1:5": 1_000_000}, {"1:5": 1_000_000})  # paused: open, not moving
    assert not moving({}, {"1:7": 4096})  # a scan peeking at a header
    assert moving({}, {"1:7": 5_000_000})  # opened and well into it


async def test_streaming_is_seen_in_plex_reading_and_held_a_while(tmp_path, monkeypatch):
    monkeypatch.setattr(subfiles, "SAMPLE_S", 0)
    pos = {"n": 0}

    def reads():
        pos["n"] += step["by"]
        return {"9:4": pos["n"]}
    step = {"by": 0}
    sf = SubtitleFiles(D(Server({}, streaming=True)), tmp_path / "s.json", reads=reads)
    assert not await sf._streaming()  # Plex is here and still: /status/sessions isn't asked
    step["by"] = 10_000_000
    assert await sf._streaming()
    step["by"] = 0
    assert await sf._streaming()  # a player reads ahead in bursts: still streaming for a while
    sf._seen_streaming -= subfiles.HOLD_S
    assert not await sf._streaming()


async def test_a_look_soon_after_the_last_compares_with_it_instead_of_waiting(tmp_path, monkeypatch):
    monkeypatch.setattr(subfiles, "SAMPLE_S", 0.2)
    sf = SubtitleFiles(D(Server({})), tmp_path / "s.json", reads=lambda: {"9:4": 0})
    assert not await sf._streaming()  # first look: waits SAMPLE_S
    await asyncio.sleep(0.25)
    t = asyncio.get_running_loop().time()
    assert not await sf._streaming()
    assert asyncio.get_running_loop().time() - t < 0.1  # compared with the last look, no wait


FONTED = '<font face="sans-serif" size="71">Line {i}, <i>said softly</i></font>'


async def test_a_copy_of_a_styled_track_has_no_font_sizes(tmp_path):
    """ffmpeg turns an ASS track's style into <font size=...> on every line, and the player made
    Idiocracy's words half a foot tall (2026-12-21)."""
    v = tmp_path / "v.mkv"
    v.write_bytes(b"x")
    sf = SubtitleFiles(D(Server({})), tmp_path / "s.json", ffmpeg=fake_ffmpeg(tmp_path, line=FONTED), reads=no_plex)
    assert await sf.copy(str(v), 2) == "copied"
    text = beside(str(v)).read_text()
    assert "<font" not in text and "</font>" not in text
    assert "Line 7, <i>said softly</i>" in text  # italics stay


def test_old_copies_are_tidied_in_place_and_nothing_else_is_touched(tmp_path):
    made, failed, theirs, clean = (tmp_path / f"{n}.mkv" for n in ("made", "failed", "theirs", "clean"))
    fonted = "1\n00:00:01,000 --> 00:00:02,000\n" + FONTED.format(i=1) + "\n"
    for v in (made, failed, theirs):
        beside(str(v)).write_text(fonted)
    beside(str(clean)).write_text("1\n00:00:01,000 --> 00:00:02,000\nLine 1\n")
    sf = SubtitleFiles(D(Server({})), tmp_path / "s.json", reads=no_plex)
    sf.done = {str(made): "copied", str(failed): "failed: ffmpeg 1", str(clean): "copied",
               str(tmp_path / "gone.mkv"): "copied"}
    assert sf.tidy() == 1
    assert beside(str(made)).read_text() == "1\n00:00:01,000 --> 00:00:02,000\nLine 1, <i>said softly</i>\n"
    assert beside(str(failed)).read_text() == fonted  # not a copy it kept
    assert beside(str(theirs)).read_text() == fonted  # not its file at all (Bazarr's, say)
    assert sf.tidy() == 0
    assert not list(tmp_path.glob("*.part"))
    assert plain('<FONT color="#fff">a</FONT>') == "a"
