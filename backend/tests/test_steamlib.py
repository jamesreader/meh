import time
from datetime import datetime

import httpx
from fastapi.testclient import TestClient

from mehd import steamlib
from mehd.app import create_app
from mehd.config import Settings
from mehd.windows import Switcher

from .test_switch import MEH, FakeWindows, NoListener

MANIFEST = '''"AppState"
{
	"appid"		"%(appid)s"
	"name"		"%(name)s"
	"StateFlags"		"%(flags)s"
	"SizeOnDisk"		"%(size)s"
	"BytesToDownload"		"%(want)s"
	"BytesDownloaded"		"%(got)s"
	"LastPlayed"		"%(played)s"
	"UserConfig"
	{
		"language"		"english"
	}
}
'''


def manifest(d, appid, name, flags=4, size=0, want=0, got=0, played=0):
    (d / f"appmanifest_{appid}.acf").write_text(MANIFEST % dict(appid=appid, name=name, flags=flags, size=size,
                                                                want=want, got=got, played=played))


def steam_root(tmp_path):
    root = tmp_path / "Steam"
    apps = root / "steamapps"
    apps.mkdir(parents=True)
    other = tmp_path / "games2"
    (other / "steamapps").mkdir(parents=True)
    (apps / "libraryfolders.vdf").write_text('"libraryfolders"\n{\n\t"0"\n\t{\n\t\t"path"\t\t"%s"\n\t}\n'
                                             '\t"1"\n\t{\n\t\t"path"\t\t"%s"\n\t}\n}\n' % (root, other))
    manifest(apps, 1245620, "ELDEN RING", size=60_000_000_000, played=1_700_000_000)
    manifest(apps, 228980, "Steamworks Common Redistributables")
    manifest(apps, 1493710, "Proton Experimental")
    manifest(other / "steamapps", 413150, "Stardew Valley", size=600_000_000)
    manifest(other / "steamapps", 1145360, "Hades", flags=1026, want=10_000, got=2_500)
    cfg = root / "userdata/123/config"
    cfg.mkdir(parents=True)
    (cfg / "localconfig.vdf").write_text('"UserLocalConfigStore"\n{\n"Software"\n{\n"Valve"\n{\n"Steam"\n{\n"apps"\n{\n'
                                         '"413150"\n{\n"LastPlayed"\t"1800000000"\n}\n}\n}\n}\n}\n}\n')
    return root


def test_parse_vdf_escapes_and_nesting():
    v = steamlib.parse_vdf('"a"\n{\n\t"b"\t"say \\"hi\\""\n\t"c"\n\t{\n\t\t"d"\t"1"\n\t}\n}\n')
    assert v == {"a": {"b": 'say "hi"', "c": {"d": "1"}}}


def test_installed_games_played_last_first_without_steams_tools(tmp_path):
    games = steamlib.games(steam_root(tmp_path))
    assert [g["name"] for g in games] == ["Stardew Valley", "ELDEN RING", "Hades"]
    assert games[0]["last_played"] == 1_800_000_000  # from his localconfig
    hades = games[2]
    assert hades["ready"] is False and hades["progress"] == 0.25
    it = steamlib.item(games[1], now=1_700_000_000 + 3 * 86400)
    assert it["id"] == "steam:1245620" and it["type"] == "game" and it["source"] == "steam"
    assert it["subtitle"] == "Played 3 days ago · 60 GB"
    assert steamlib.plain_name("Street Fighter™ 6") == "Street Fighter 6" and steamlib.plain_name("DOOM®") == "DOOM"
    assert it["poster"] == "/api/steam/art/1245620/portrait"
    assert steamlib.item(hades)["subtitle"] == "Downloading · 25%" and steamlib.item(hades)["progress"] == 0.25
    assert steamlib.signed_in(tmp_path / "Steam") is False


def test_played_text():
    now = datetime(2026, 12, 16, 21, 0).timestamp()
    assert steamlib.played_text(0, now) == "Not played yet"
    assert steamlib.played_text(datetime(2026, 12, 16, 1, 0).timestamp(), now) == "Played today"
    assert steamlib.played_text(datetime(2026, 12, 15, 23, 0).timestamp(), now) == "Played yesterday"
    assert steamlib.played_text(datetime(2026, 3, 2).timestamp(), now) == "Played in March"
    assert steamlib.played_text(datetime(2025, 3, 2).timestamp(), now) == "Played Mar 2025"


def test_art_from_steams_cache_or_its_cdn(tmp_path, monkeypatch):
    root = steam_root(tmp_path)
    cached = root / "appcache/librarycache/1245620/abc123"
    cached.mkdir(parents=True)
    (cached / "library_600x900.jpg").write_bytes(b"local-art")
    monkeypatch.setattr(steamlib, "find_root", lambda: root)
    asked: list[str] = []

    def cdn(req: httpx.Request) -> httpx.Response:
        asked.append(str(req.url))
        if "413150/library_hero" in str(req.url):
            return httpx.Response(200, content=b"cdn-art", headers={"content-type": "image/jpeg"})
        return httpx.Response(404)

    settings = Settings(state_dir=tmp_path / "state", ui_dir=None, mpv_socket=tmp_path / "mpv.sock",
                        mpv_bin=str(tmp_path / "no-such-mpv"), steam_cmd=("steam",))
    app = create_app(settings, transport=httpx.MockTransport(cdn), switcher=Switcher(FakeWindows(MEH)),
                     listener_factory=NoListener)
    with TestClient(app) as c:
        assert c.get("/api/steam/art/1245620/portrait").content == b"local-art" and not asked
        assert c.get("/api/steam/art/413150/hero").content == b"cdn-art"
        n = len(asked)
        assert c.get("/api/steam/art/413150/hero").content == b"cdn-art" and len(asked) == n  # kept
        assert c.get("/api/steam/art/1145360/logo").status_code == 404
        n = len(asked)
        assert c.get("/api/steam/art/1145360/logo").status_code == 404 and len(asked) == n  # a miss remembered
        assert c.get("/api/steam/art/1/../../etc").status_code == 404
        games = c.get("/api/steam/games").json()
        assert [g["title"] for g in games["items"]] == ["Stardew Valley", "ELDEN RING", "Hades"]
        assert games["signed_in"] is False
