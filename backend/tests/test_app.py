import time

from fastapi.testclient import TestClient

from marqueed.app import create_app
from marqueed.config import Settings


def make_client(tmp_path, transport):
    settings = Settings(state_dir=tmp_path / "state", ui_dir=None, mpv_socket=tmp_path / "mpv.sock")
    return TestClient(create_app(settings, transport=transport))


def test_link_flow_then_home_and_images(tmp_path, plex_transport):
    transport, _ = plex_transport
    with make_client(tmp_path, transport) as c:
        assert c.get("/api/health").json()["plex"]["linked"] is False
        assert c.get("/api/plex/home").status_code == 409

        r = c.post("/api/plex/link").json()
        assert r == {"state": "pending", "code": "ABCD", "url": "https://plex.tv/link"}
        for _ in range(50):
            if c.get("/api/plex/link").json()["state"] == "linked":
                break
            time.sleep(0.02)
        assert c.get("/api/plex/link").json() == {"state": "linked", "server": "FuturePlex"}

        hubs = c.get("/api/plex/home").json()["hubs"]
        assert hubs[0]["items"][0]["title"] == "Gran Turismo"

        img = c.get(hubs[0]["items"][0]["poster"])
        assert img.status_code == 200 and img.headers["content-type"] == "image/jpeg"
        assert c.get("/api/plex/image", params={"path": "https://evil/x"}).status_code == 400

    # the link survives a restart, and the state file is private
    state_file = tmp_path / "state" / "state.json"
    assert oct(state_file.stat().st_mode & 0o777) == "0o600"
    with make_client(tmp_path, transport) as c:
        assert c.get("/api/health").json()["plex"] == {"linked": True, "server": "FuturePlex"}
