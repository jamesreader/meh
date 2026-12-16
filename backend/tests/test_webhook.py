"""The webhook-only listener: the token or nothing, and nothing but the webhook."""

import base64

from fastapi.testclient import TestClient

from mehd.webhook import create_webhook_app, split_listen

TOKEN = "test-token-not-a-real-one"


def basic(user: str, password: str) -> dict[str, str]:
    return {"Authorization": "Basic " + base64.b64encode(f"{user}:{password}".encode()).decode()}


def test_only_the_webhook_and_only_with_the_token():
    got = []
    c = TestClient(create_webhook_app(got.append, TOKEN))
    body = {"eventType": "Test", "instanceName": "Radarr"}

    for headers in ({}, basic("meh", "wrong"), {"X-MEH-Token": "wrong"}, {"Authorization": "Bearer " + TOKEN},
                    {"Authorization": "Basic not-base64!"}):
        r = c.post("/api/reclinarr/webhook", json=body, headers=headers)
        assert r.status_code == 401 and r.content == b""  # no detail
    assert got == []

    assert c.post("/api/reclinarr/webhook", json=body, headers=basic("anything", TOKEN)).status_code == 204
    assert c.post("/api/reclinarr/webhook", json=body, headers={"X-MEH-Token": TOKEN}).status_code == 204
    assert got == [body, body]

    # everything else is not here, token or not
    for method, path in (("GET", "/api/health"), ("GET", "/api/reclinarr/webhook"), ("GET", "/docs"),
                         ("GET", "/openapi.json"), ("POST", "/api/play"), ("GET", "/")):
        r = c.request(method, path, headers={"X-MEH-Token": TOKEN})
        assert r.status_code == 404 and r.content == b"", path
    assert c.post("/api/reclinarr/webhook", content=b"[1]", headers={"X-MEH-Token": TOKEN}).status_code == 400


def test_listen_addresses():
    assert split_listen("0.0.0.0:8766") == ("0.0.0.0", 8766)
    assert split_listen("[::]:8766") == ("::", 8766)
    assert split_listen("8766") == ("0.0.0.0", 8766)
