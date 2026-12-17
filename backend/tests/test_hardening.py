import asyncio
import datetime as dt
import json
import logging

from mehd.health import JsonLines, Problems
from mehd.nightly import Nightly, next_run

from .test_app import linked_client


def test_problems_keep_the_last_warnings_and_json_logs_are_one_line_each():
    p = Problems(keep=2)
    log = logging.getLogger("t")
    log.addHandler(p)
    log.info("fine")
    for i in range(3):
        log.warning("bad %d", i)
    log.removeHandler(p)
    assert [x["what"] for x in p.items] == ["bad 2", "bad 1"]
    rec = logging.LogRecord("mehd.x", logging.ERROR, __file__, 1, "it broke: %s", ("why",), None)
    line = JsonLines().format(rec)
    assert "\n" not in line and json.loads(line)["msg"] == "it broke: why"


def test_full_health(tmp_path, plex_transport):
    transport, _ = plex_transport
    with linked_client(tmp_path, transport) as c:
        h = c.get("/api/health/full").json()
        assert h["checks"]["plex"]["ok"] is True and h["player"]["playing"] is False
        assert h["ok"] is True and h["free_gb"] > 0 and "problems" in h


def test_next_run():
    now = dt.datetime(2026, 12, 16, 3, 0)
    assert next_run(now, "04:10") == dt.datetime(2026, 12, 16, 4, 10)
    assert next_run(dt.datetime(2026, 12, 16, 5, 0), "04:10") == dt.datetime(2026, 12, 17, 4, 10)


class Mpv:
    def __init__(self, embedded):
        self.connected, self.embedded, self.closed = True, embedded, []

    async def close(self, quit_player=True):
        self.closed.append(quit_player)


class TV:
    def __init__(self, mode):
        self.mode = mode

    async def power_mode(self):
        return self.mode


class Switcher:
    def __init__(self, front):
        self.front = front

    def status(self):
        return {"front": self.front}


class D:
    def __init__(self, embedded=False, tv="Ready", front="meh"):
        self.mpv, self.tv, self.switcher = Mpv(embedded), TV(tv), Switcher(front)
        self.steam = type("Steam", (), {"active": False})()
        self.session = None
        self.last_played = 0.0


async def test_nightly_refresh_only_when_quiet_and_never_over_plex():
    calls = []

    async def systemctl(*args):
        calls.append(args)
        return 0, "active"

    d = D(embedded=False)
    assert await Nightly(d, at="04:10", systemctl=systemctl).run() == ["player", "shell"]
    assert d.mpv.closed == [True] and calls[-1] == ("restart", "meh-ui")

    calls.clear()
    d = D(embedded=True, front="plex")  # Plex HTPC has the screen: leave it
    assert await Nightly(d, at="04:10", systemctl=systemctl).run() == []
    assert ("restart", "meh-ui") not in calls

    assert await Nightly(D(tv="PowerOn"), systemctl=systemctl).run() == []  # someone's watching
    d = D()
    d.last_played = asyncio.get_running_loop().time() - 60
    assert await Nightly(d, systemctl=systemctl).run() == []
    assert not Nightly(D(), at="off").enabled
