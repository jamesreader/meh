import asyncio
import json
import time

from mehd.youtube import posted as postedmod
from mehd.youtube.posted import Posted, parse


def vid(i, subtitle="Cozy Moments", ts=None):
    return {"source": "youtube", "id": i, "type": "video", "title": i, "subtitle": subtitle, "timestamp": ts}


async def test_each_video_gets_its_posted_date_asked_once_and_kept(tmp_path):
    asked = []
    three_years = time.time() - 3.2 * 365 * 86400

    async def lookup(ids):
        asked.append(ids)
        return {"aaaaaaaaaaa": three_years}
    p = Posted(tmp_path / "posted.json", lookup)
    row = [vid("aaaaaaaaaaa"), vid("bbbbbbbbbbb", "Fox · 84K views"), vid("ccccccccccc", "Lex · 2 weeks ago", ts=1.0)]
    await p.fill(row, [vid("aaaaaaaaaaa")])
    assert asked == [["aaaaaaaaaaa", "bbbbbbbbbbb"]]  # once each, and never one that had a date
    assert row[0]["subtitle"] == "Cozy Moments" and row[0]["timestamp"] == three_years
    assert not row[1]["timestamp"]  # gone or private: no date
    assert row[2]["timestamp"] == 1.0
    assert json.loads((tmp_path / "posted.json").read_text()) == {"aaaaaaaaaaa": three_years, "bbbbbbbbbbb": 0.0}

    # the next box start: from the file, nothing asked
    p2 = Posted(tmp_path / "posted.json", lookup)
    again = [vid("aaaaaaaaaaa"), vid("bbbbbbbbbbb")]
    await p2.fill(again)
    assert len(asked) == 1 and again[0]["timestamp"] == three_years


async def test_a_slow_or_signed_out_lookup_doesnt_hold_the_row(tmp_path, monkeypatch):
    monkeypatch.setattr(postedmod, "WAIT_S", 0.05)

    async def slow(ids):
        await asyncio.sleep(0.3)
        return {i: 1.6e9 for i in ids}
    p = Posted(tmp_path / "posted.json", slow)
    row = [vid("aaaaaaaaaaa")]
    t = time.monotonic()
    await p.fill(row)
    assert time.monotonic() - t < 0.2 and not row[0]["timestamp"]  # not waited for
    await asyncio.sleep(0.4)
    await p.fill(row)
    assert row[0]["timestamp"] == 1.6e9  # it was kept for next time

    asked = []

    async def lookup(ids):
        asked.append(ids)
        return {}
    out = Posted(tmp_path / "other.json", lookup, can=lambda: False)
    await out.fill([vid("ddddddddddd")])
    assert asked == []


def test_googles_dates_parse():
    assert parse("2019-03-04T17:00:08Z") == 1551718808.0
    assert parse("") is None and parse(None) is None  # type: ignore[arg-type]
