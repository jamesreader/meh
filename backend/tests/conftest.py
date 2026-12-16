import json
from collections.abc import Callable

import httpx
import pytest

USER_TOKEN = "tok-user"
SERVER_TOKEN = "tok-server"
LOCAL = "http://192.168.2.10:32400"

HUBS = {
    "MediaContainer": {
        "Hub": [
            {
                "hubIdentifier": "home.continue",
                "title": "Continue Watching",
                "Metadata": [
                    {
                        "ratingKey": "127876",
                        "type": "movie",
                        "title": "Gran Turismo",
                        "year": 2023,
                        "thumb": "/library/metadata/127876/thumb/1700000000",
                        "art": "/library/metadata/127876/art/1700000000",
                        "duration": 8055590,
                        "viewOffset": 2561890,
                    }
                ],
            },
            {"hubIdentifier": "home.empty", "title": "Empty"},
        ]
    }
}


def fake_plex(calls: list[httpx.Request] | None = None) -> Callable[[httpx.Request], httpx.Response]:
    def handler(req: httpx.Request) -> httpx.Response:
        if calls is not None:
            calls.append(req)
        url = str(req.url)
        if req.method == "POST" and url.startswith("https://plex.tv/api/v2/pins"):
            return httpx.Response(201, json={"id": 42, "code": "ABCD", "expiresAt": "soon"})
        if url.startswith("https://plex.tv/api/v2/pins/42"):
            return httpx.Response(200, json={"id": 42, "authToken": USER_TOKEN})
        if url.startswith("https://plex.tv/api/v2/resources"):
            assert req.headers["X-Plex-Token"] == USER_TOKEN
            return httpx.Response(200, json=[
                {"name": "SomePlayer", "provides": "player", "connections": []},
                {
                    "name": "FuturePlex", "provides": "server", "clientIdentifier": "af10",
                    "accessToken": SERVER_TOKEN, "owned": True,
                    "connections": [
                        {"uri": "https://relay.plex.direct:8443", "local": False, "relay": True},
                        {"uri": "https://remote.plex.direct:32400", "local": False, "relay": False},
                        {"uri": LOCAL, "local": True, "relay": False},
                    ],
                },
            ])
        if url.startswith(LOCAL):
            assert req.headers["X-Plex-Token"] == SERVER_TOKEN
            path = req.url.path
            if path == "/identity":
                return httpx.Response(200, json={"MediaContainer": {"machineIdentifier": "af10"}})
            if path == "/hubs":
                return httpx.Response(200, json=HUBS)
            if path == "/photo/:/transcode":
                return httpx.Response(200, content=b"\xff\xd8jpeg", headers={"content-type": "image/jpeg"})
        return httpx.Response(404, text=json.dumps({"unhandled": url}))

    return handler


@pytest.fixture
def plex_transport():
    calls: list[httpx.Request] = []
    return httpx.MockTransport(fake_plex(calls)), calls
