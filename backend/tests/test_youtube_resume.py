import httpx
import pytest

from mehd.player import Mpv
from mehd.youtube.resume import MAX, ResumePoints
from mehd.youtube.session import YouTubeSession

from .conftest import FakeMpv

MIN = 60_000


def v(n: int, mins: int = 20) -> dict:
    return {"source": "youtube", "id": f"vid{n:08d}", "type": "video", "title": f"Video {n}", "duration_ms": mins * MIN,
            "view_offset_ms": 0, "progress": 0, "watched": False}


def test_a_video_left_part_way_is_kept_with_its_place(tmp_path):
    p = ResumePoints(tmp_path / "resume.json")
    p.note(v(1), 5 * MIN, 20 * MIN)
    p.note(v(2), 7 * MIN, 20 * MIN)
    p = ResumePoints(tmp_path / "resume.json")  # mehd restarted
    assert p.at("vid00000001") == 5 * MIN and p.at("vid00000003") is None
    assert [x["id"] for x in p.items()] == ["vid00000002", "vid00000001"]  # the latest first
    row = [v(1), v(3), {**v(4), "duration_ms": 0}, {"source": "plex", "id": "1", "progress": 0.5}]
    p.note(v(4), 5 * MIN, 10 * MIN)
    p.mark(row)
    assert (row[0]["view_offset_ms"], row[0]["progress"]) == (5 * MIN, 0.25)
    assert row[1]["progress"] == 0 and row[2]["duration_ms"] == 10 * MIN and row[3]["progress"] == 0.5
    p.note(v(1), 20 * MIN, 20 * MIN, finished=True)
    p.mark(row)  # the same, cached, row
    assert row[0]["view_offset_ms"] == 0 and row[0]["progress"] == 0


@pytest.mark.parametrize("at,mins,kept", [(4_000, 20, False), (19 * MIN + 30_000, 20, False), (18 * MIN, 20, True),
                                          (100_000, 2, True), (116_000, 2, False)])
def test_barely_started_or_nearly_over_starts_from_the_top(tmp_path, at, mins, kept):
    p = ResumePoints(tmp_path / "resume.json")
    p.note(v(1, mins), mins * MIN // 2, mins * MIN)
    p.note(v(1, mins), at, mins * MIN)
    assert (p.at("vid00000001") is not None) is kept


def test_only_the_latest_are_kept_and_playing_saves_now_and_then(tmp_path):
    p = ResumePoints(tmp_path / "resume.json")
    for n in range(MAX + 5):
        p.note(v(n), 5 * MIN, 20 * MIN)
    assert len(p.items()) == MAX and p.at("vid00000004") is None
    p.note(v(50), 6 * MIN, 20 * MIN, playing=True)  # within a minute of the last save: memory only
    assert ResumePoints(p.path).at("vid00000050") == 5 * MIN
    p.note(v(50), 7 * MIN, 20 * MIN)  # paused or stopped
    assert ResumePoints(p.path).at("vid00000050") == 7 * MIN


async def test_back_out_and_play_again_picks_up_there(tmp_path):
    points = ResumePoints(tmp_path / "resume.json")

    async def emit(e):
        pass

    async with FakeMpv(tmp_path / "mpv.sock") as fake, httpx.AsyncClient() as http:
        mpv = Mpv(tmp_path / "mpv.sock", spawn=False)
        s = YouTubeSession(mpv, None, emit, http=http, sponsorblock="off", resume_points=points)
        await s.start("vid00000001", video=v(1))
        await s.end()
        assert points.at("vid00000001") is None  # left on the loading screen
        s = YouTubeSession(mpv, None, emit, http=http, sponsorblock="off", resume_points=points)
        await s.start("vid00000001", video=v(1))
        s.ready, s.position_ms = True, 5 * MIN
        await s.end()
        assert points.at("vid00000001") == 5 * MIN
        await mpv.close(quit_player=False)


async def test_the_daemon_resumes_videos_but_not_trailers_or_ambience(tmp_path, monkeypatch):
    from mehd import app

    started = []

    class Session:
        def __init__(self, *a, resume_points=None, **kw):
            self.kept = resume_points is not None

        async def start(self, vid, video=None, at_ms=None):
            started.append((vid, at_ms, self.kept))

    class Lists:
        def list_of(self, vid):
            return {"id": "cozy"} if vid == "vid00000002" else None

    monkeypatch.setattr(app, "YouTubeSession", Session)
    d = app.Daemon.__new__(app.Daemon)
    d.session, d.park, d.mpv, d.server, d.http, d.prefs = None, None, None, None, None, {}
    d.on_playback = d.on_player_message = None
    d.yt_lists, d.yt_resume = Lists(), ResumePoints(tmp_path / "resume.json")
    for n in (1, 2, 3):
        d.yt_resume.note(v(n), 5 * MIN, 20 * MIN)

    class Shell:
        async def use_shell_if_up(self):
            pass

    d.mpv = Shell()

    async def play(*a, **kw):
        d.session = None
        await d.play_youtube(*a, **kw)

    await play("vid00000001", v(1))
    await play("vid00000001", v(1), at_ms=0)  # "from the beginning"
    await play("vid00000002", v(2))  # ambience: from the top
    d.park = object()
    await play("vid00000003", v(3))  # Trailer Park
    assert started == [("vid00000001", 5 * MIN, True), ("vid00000001", 0, True), ("vid00000002", None, False),
                       ("vid00000003", None, False)]
