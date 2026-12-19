import asyncio
import json
from collections.abc import Callable
from pathlib import Path
from typing import Any

import httpx
import pytest

USER_TOKEN = "tok-user"
SERVER_TOKEN = "tok-server"
LOCAL = "http://192.0.2.10:32400"  # TEST-NET: no real addresses in the repo

GT = {
    "ratingKey": "127876",
    "type": "movie",
    "title": "Gran Turismo",
    "year": 2023,
    "thumb": "/library/metadata/127876/thumb/1700000000",
    "art": "/library/metadata/127876/art/1700000000",
    "duration": 8055590,
    "viewOffset": 2561890,
}
NEXT_EP = {
    "ratingKey": "901", "type": "episode", "title": "The Barn", "grandparentTitle": "Homestead",
    "parentIndex": 1, "index": 4, "parentRatingKey": "900", "grandparentRatingKey": "899",
    "grandparentThumb": "/library/metadata/899/thumb/1", "thumb": "/library/metadata/901/thumb/1",
    "duration": 3000000,
}

HUBS = {
    "MediaContainer": {
        "Hub": [
            # Plex's merged hub: in-progress items and next-up episodes together
            {"hubIdentifier": "home.continue", "title": "Continue Watching", "key": "/hubs/home/continueWatching",
             "more": True, "Metadata": [GT, NEXT_EP]},
            {"hubIdentifier": "home.empty", "title": "Empty"},
            {"hubIdentifier": "home.playlists", "title": "Playlists", "Metadata": [{"ratingKey": "5", "type": "playlist", "title": "P"}]},
            {"hubIdentifier": "home.movies.recent", "title": "Recently Added Movies", "key": "/hubs/home/recentlyAdded?type=1",
             "more": True, "Metadata": [{"ratingKey": "7", "type": "movie", "title": "Arrival", "year": 2016}]},
            {"hubIdentifier": "home.music.recent", "title": "Recently Added Music",
             "Metadata": [{"ratingKey": "17", "type": "album", "title": "Venom"}]},
        ]
    }
}

# Gran Turismo with full detail: two audio tracks, an embedded forced English subtitle, an embedded
# full English one (selected in Plex), a Bazarr sidecar, and extras.
GT_DETAIL = {
    **GT,
    "tagline": "From gamer to racer.",
    "Marker": [
        {"id": 7, "type": "credits", "startTimeOffset": 7800000, "endTimeOffset": 8055590, "final": True},
        {"id": 6, "type": "intro", "startTimeOffset": 120000, "endTimeOffset": 180000},
        {"id": 8, "type": "commercial", "startTimeOffset": 4000000, "endTimeOffset": 4100000},
    ],
    "contentRating": "PG-13",
    "audienceRating": 6.9,
    "Genre": [{"tag": "Action"}, {"tag": "Drama"}],
    "Director": [{"tag": "Neill Blomkamp"}],
    "Role": [{"id": 31, "tag": "David Harbour", "role": "Jack Salter",
              "thumb": "https://metadata-static.plex.tv/people/5d7768.jpg"},
             {"id": 32, "tag": "Archie Madekwe", "role": "Jann", "thumb": "https://evil.example/x.jpg"}],
    "Media": [{
        "videoResolution": "4k", "videoCodec": "hevc", "audioCodec": "eac3", "audioChannels": 6, "container": "mkv",
        "bitrate": 24000,
        "Part": [{
            "id": 555, "key": "/library/parts/555/1700000000/file.mkv", "duration": 8055590, "size": 24165900000,
            "indexes": "sd",
            "Stream": [
                {"id": 1, "streamType": 1, "index": 0, "codec": "hevc", "colorTrc": "smpte2084"},
                {"id": 2, "streamType": 2, "index": 1, "codec": "eac3", "languageCode": "eng", "selected": True,
                 "displayTitle": "English (EAC3 5.1)", "extendedDisplayTitle": " (English EAC3 5.1)"},
                {"id": 3, "streamType": 2, "index": 2, "codec": "ac3", "languageCode": "spa",
                 "extendedDisplayTitle": "Español (AC3 5.1)"},
                {"id": 4, "streamType": 3, "index": 3, "codec": "subrip", "languageCode": "eng", "forced": True,
                 "extendedDisplayTitle": "English Forced (SRT)"},
                {"id": 5, "streamType": 3, "index": 4, "codec": "subrip", "languageCode": "eng", "selected": True,
                 "extendedDisplayTitle": "English (SRT)"},
                {"id": 6, "streamType": 3, "key": "/library/streams/6", "codec": "srt", "languageCode": "eng",
                 "hearingImpaired": True, "extendedDisplayTitle": "English SDH (SRT External)"},
            ],
        }],
    }],
    "Extras": {"size": 2, "Metadata": [
        {"ratingKey": "70001", "type": "clip", "subtype": "behindTheScenes", "title": "Building the Track",
         "thumb": "/library/metadata/70001/thumb/1", "duration": 300000,
         "Media": [{"Part": [{"id": 7001, "key": "/library/parts/7001/1/bts.mkv"}]}]},
        {"ratingKey": "70002", "type": "clip", "extraType": 3, "title": "Cast Interviews",
         "thumb": "/library/metadata/70002/thumb/1", "duration": 600000,
         "Media": [{"Part": [{"id": 7002, "key": "/services/iva/assets/58693/video.mp4?fmt=4&bitrate=5000"}]}]},
    ]},
}

SHOW = {
    "ratingKey": "899", "type": "show", "title": "Homestead", "year": 2024, "childCount": 2, "leafCount": 16,
    "viewedLeafCount": 3, "thumb": "/library/metadata/899/thumb/1",
    "OnDeck": {"Metadata": [NEXT_EP]},
}
SEASONS = [
    {"ratingKey": "900", "type": "season", "title": "Season 1", "index": 1, "parentTitle": "Homestead",
     "parentRatingKey": "899", "leafCount": 8, "viewedLeafCount": 3, "thumb": "/library/metadata/900/thumb/1"},
    {"ratingKey": "910", "type": "season", "title": "Season 2", "index": 2, "parentTitle": "Homestead",
     "parentRatingKey": "899", "leafCount": 8, "viewedLeafCount": 0},
]
EPISODES = [
    {**NEXT_EP, "index": i, "ratingKey": str(950 + i), "title": f"Episode {i}", "viewCount": 1 if i < 4 else 0}
    for i in range(1, 9)
]
SECTIONS = [
    {"key": "1", "title": "Movies", "type": "movie", "agent": "tv.plex.agents.movie"},
    {"key": "2", "title": "TV Shows", "type": "show", "agent": "tv.plex.agents.series"},
    {"key": "3", "title": "Music", "type": "artist"},
]
METADATA = {"127876": GT_DETAIL, "899": SHOW, "901": {**NEXT_EP, "Media": [{"Part": [{"id": 9011, "key": "/library/parts/9011/1/e.mkv"}]}]},
            "70001": GT_DETAIL["Extras"]["Metadata"][0]}


# Gran Turismo's poster choices: the current one (Plex's own copy), a TMDB one through Plex's
# resizer, and one on a host the image proxy won't fetch (left out).
POSTERS = [
    {"ratingKey": "metadata://posters/tv.plex.agents.movie_abc", "selected": True, "provider": "gracenote",
     "key": "/library/metadata/127876/file?url=metadata%3A%2F%2Fposters%2Fabc",
     "thumb": "/library/metadata/127876/file?url=metadata%3A%2F%2Fposters%2Fabc"},
    {"ratingKey": "https://image.tmdb.org/t/p/original/gt2.jpg", "selected": False, "provider": "tmdb",
     "key": "https://image.tmdb.org/t/p/original/gt2.jpg",
     "thumb": "https://images.plex.tv/photo?height=336&width=225&minSize=1&upscale=1&url=https%3A%2F%2Fimage.tmdb.org%2Ft%2Fp%2Foriginal%2Fgt2.jpg"},
    {"ratingKey": "https://evil.example/p.jpg", "selected": False, "provider": "x",
     "key": "https://evil.example/p.jpg", "thumb": "https://evil.example/p.jpg"},
]
GT_GUID = "plex://movie/gt-right"
# Plex's manual search for "Gran Turismo": a joke entry first, the real one later
MATCHES = [
    {"guid": "plex://movie/gt-riff", "name": "RiffTrax: Gran Turismo", "year": 2023},
    {"guid": "plex://movie/gt-short", "name": "Gran Turismo", "year": 2023, "summary": "A short."},
    {"guid": "plex://movie/gt-other", "name": "Gran Turismo", "year": 2023, "summary": "The film.",
     "thumb": "https://images.plex.tv/photo?height=336&width=225&url=https%3A%2F%2Fimage.tmdb.org%2Fa.jpg"},
    {"guid": GT_GUID, "name": "Gran Turismo", "year": 2023, "summary": "The one we have."},
]


def fake_plex(calls: list[httpx.Request] | None = None) -> Callable[[httpx.Request], httpx.Response]:
    matched = {"127876": GT_GUID}

    def handler(req: httpx.Request) -> httpx.Response:
        if calls is not None:
            calls.append(req)
        url = str(req.url)
        if req.method == "POST" and url.startswith("https://plex.tv/api/v2/pins"):
            return httpx.Response(201, json={"id": 42, "code": "ABCD", "expiresAt": "soon"})
        if url.startswith("https://plex.tv/api/v2/pins/42"):
            return httpx.Response(200, json={"id": 42, "authToken": USER_TOKEN})
        if url.startswith("https://discover.provider.plex.tv/library/people/5d7768harbour"):
            assert req.headers["X-Plex-Token"] == USER_TOKEN  # the account token, not the server's
            return httpx.Response(200, json={"MediaContainer": {"Metadata": [{
                "title": "David Harbour", "summary": "David\u00a0Harbour is an American actor.",
                "bornAt": "1975-04-10", "birthPlace": "White Plains, New York, USA"}]}})
        if url.startswith("https://plex.tv/api/v2/resources"):
            assert req.headers["X-Plex-Token"] == USER_TOKEN
            return httpx.Response(200, json=[
                {"name": "SomePlayer", "provides": "player", "connections": []},
                {
                    "name": "Test Server", "provides": "server", "clientIdentifier": "af10",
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
            if path == "/hubs/home/recentlyAdded":  # 45 movies, paged
                q = req.url.params
                start, size = int(q["X-Plex-Container-Start"]), int(q["X-Plex-Container-Size"])
                assert q["type"] == "1"  # the hub's own query survives paging
                page = [{"ratingKey": str(1000 + i), "type": "movie", "title": f"Movie {i}"} for i in range(start, min(start + size, 45))]
                return httpx.Response(200, json={"MediaContainer": {"totalSize": 45, "Metadata": page}})
            if path == "/hubs/home/continueWatching":
                # the merged hub's two items, then 29 more started ones it had no room for
                more = [{**GT, "ratingKey": str(2000 + i), "title": f"Started {i}", "viewOffset": 1000} for i in range(29)]
                return httpx.Response(200, json={"MediaContainer": {"Metadata": [GT, NEXT_EP, *more]}})
            if path == "/hubs/home/onDeck":
                return httpx.Response(404)
            if path.startswith("/library/parts/555/indexes/sd/"):
                return httpx.Response(200, content=b"\xff\xd8bif", headers={"content-type": "image/jpeg"})
            if path.startswith("/library/parts/") and "/indexes/" in path:
                return httpx.Response(404, text="no index")
            if path == "/photo/:/transcode":
                return httpx.Response(200, content=b"\xff\xd8jpeg", headers={"content-type": "image/jpeg"})
            if path == "/library/sections":
                return httpx.Response(200, json={"MediaContainer": {"Directory": SECTIONS}})
            if path == "/library/people/31":
                return httpx.Response(200, json={"MediaContainer": {"Directory": [
                    {"id": 31, "tag": "David Harbour", "tagKey": "5d7768harbour",
                     "thumb": "https://metadata-static.plex.tv/people/5d7768.jpg"}]}})
            if path == "/library/people/31/media":
                return httpx.Response(200, json={"MediaContainer": {"Metadata": [
                    {"ratingKey": "8", "type": "movie", "title": "Hellboy", "year": 2019}, GT,
                    {**SHOW, "year": 2016, "title": "Stranger Things"},
                    {"ratingKey": "9", "type": "album", "title": "Not a video"}]}})
            if path == "/hubs/search":
                return httpx.Response(200, json={"MediaContainer": {"Hub": [
                    {"type": "track", "hubIdentifier": "track", "title": "Tracks",
                     "Metadata": [{"ratingKey": "70", "type": "track", "title": "Harbinger"}]},
                    {"type": "episode", "hubIdentifier": "episode", "title": "Episodes",
                     "Metadata": [{"ratingKey": "71", "type": "episode", "title": "Pearl Harbor",
                                   "grandparentTitle": "Band of Brothers", "parentIndex": 1, "index": 3}]},
                    {"type": "movie", "hubIdentifier": "movie", "title": "Movies", "Metadata": [GT]},
                    {"type": "actor", "hubIdentifier": "actor", "title": "Actors", "Directory": [
                        {"id": 31, "tag": "David Harbour", "thumb": "https://metadata-static.plex.tv/people/31.jpg"},
                        {"id": 31, "tag": "David Harbour", "thumb": "https://metadata-static.plex.tv/people/31.jpg"}]},
                    {"type": "genre", "hubIdentifier": "genre", "title": "Genres", "Directory": [{"id": 5, "tag": "Harbor"}]},
                ]}})
            if path.startswith("/library/sections/") and path.endswith("/sorts"):
                return httpx.Response(200, json={"MediaContainer": {"Directory": [
                    {"key": "titleSort", "title": "Title"}, {"key": "addedAt", "title": "Date Added"},
                    {"key": "random", "title": "Randomly"}]}})
            if path.startswith("/library/sections/") and path.endswith("/firstCharacter"):
                return httpx.Response(200, json={"MediaContainer": {"Directory": [
                    {"key": "%23", "title": "#", "size": 3}, {"key": "A", "title": "A", "size": 0},
                    {"key": "M", "title": "M", "size": 127}]}})
            if path.startswith("/library/sections/") and path.rsplit("/", 1)[1] in ("genre", "contentRating", "decade"):
                return httpx.Response(200, json={"MediaContainer": {"Directory": [
                    {"key": "16%2B", "title": "16+"}, {"key": "185", "title": "Action",
                                                       "fastKey": "/library/sections/1/all?genre=185"}]}})
            if path.startswith("/library/sections/") and path.endswith("/all"):
                start = int(req.url.params.get("X-Plex-Container-Start", 0))
                size = int(req.url.params.get("X-Plex-Container-Size", 60))
                movies = [{"ratingKey": str(1000 + i), "type": "movie", "title": f"Movie {i:03}", "year": 2000 + i % 25}
                          for i in range(130)]
                return httpx.Response(200, json={"MediaContainer": {"totalSize": len(movies), "size": size,
                                                                    "Metadata": movies[start:start + size]}})
            if path == "/library/metadata/127876/related":
                return httpx.Response(200, json={"MediaContainer": {"Hub": [
                    {"hubIdentifier": "movie.similar", "title": "More Like This", "Metadata": [GT]},
                    {"hubIdentifier": "movie.empty", "title": "Nothing"}]}})
            if path == "/library/metadata/899/children":
                return httpx.Response(200, json={"MediaContainer": {"Metadata": SEASONS}})
            if path == "/library/metadata/898":  # Homestead seen through: Plex gives no next episode
                done = {k: v for k, v in SHOW.items() if k != "OnDeck"}
                return httpx.Response(200, json={"MediaContainer": {"Metadata": [{**done, "ratingKey": "898", "viewedLeafCount": 16}]}})
            if path == "/library/metadata/898/allLeaves":
                assert req.url.params["X-Plex-Container-Size"] == "1"
                return httpx.Response(200, json={"MediaContainer": {"Metadata": EPISODES[:1]}})
            if path == "/library/metadata/899/allLeaves":  # the show's episodes in order; 901 is S1E4
                return httpx.Response(200, json={"MediaContainer": {"Metadata": EPISODES[:3] + [NEXT_EP] + EPISODES[4:]}})
            if path == "/library/metadata/900/children":
                return httpx.Response(200, json={"MediaContainer": {"Metadata": EPISODES}})
            if path == "/library/metadata/127876/posters":
                return httpx.Response(200, json={"MediaContainer": {"Metadata": POSTERS}})
            if path == "/library/metadata/127876/arts":
                return httpx.Response(200, json={"MediaContainer": {}})
            if path in ("/library/metadata/127876/poster", "/library/metadata/127876/art") and req.method == "PUT":
                return httpx.Response(200)
            if path == "/library/metadata/127876/matches":
                return httpx.Response(200, json={"MediaContainer": {"SearchResult": MATCHES}})
            if path == "/library/metadata/127876/match" and req.method == "PUT":
                matched["127876"] = req.url.params["guid"]
                return httpx.Response(200)
            if path == "/library/metadata/127876":
                return httpx.Response(200, json={"MediaContainer": {"Metadata": [
                    {**GT_DETAIL, "guid": matched["127876"], "librarySectionID": 1}]}})
            if path.startswith("/library/metadata/"):
                key = path.split("/")[3]
                if key in METADATA:
                    return httpx.Response(200, json={"MediaContainer": {"Metadata": [METADATA[key]]}})
                return httpx.Response(404)
            if path in ("/:/timeline", "/:/scrobble", "/:/unscrobble"):
                return httpx.Response(200)
            if path.startswith("/library/parts/") and req.method == "PUT":
                return httpx.Response(200)
        return httpx.Response(404, text=json.dumps({"unhandled": url}))

    return handler


@pytest.fixture
def plex_transport():
    calls: list[httpx.Request] = []
    return httpx.MockTransport(fake_plex(calls)), calls


class FakeMpv:
    """A stand-in mpv on a unix socket: records commands, answers like mpv, and can send events."""

    def __init__(self, path: Path, track_list: list[dict[str, Any]] | None = None):
        self.path = path
        self.track_list = track_list or []
        self.commands: list[list[Any]] = []
        self.props: dict[str, Any] = {"pause": False}
        self.entries = 0  # mpv numbers each loadfile's playlist entry: 1, 2, ...
        self.writers: list[asyncio.StreamWriter] = []
        self.server: asyncio.base_events.Server | None = None

    async def __aenter__(self) -> "FakeMpv":
        self.server = await asyncio.start_unix_server(self._handle, path=str(self.path))
        return self

    async def __aexit__(self, *exc) -> None:
        for w in self.writers:
            w.close()
        assert self.server
        self.server.close()

    async def _handle(self, reader, writer) -> None:
        self.writers.append(writer)
        while line := await reader.readline():
            msg = json.loads(line)
            cmd = msg["command"]
            self.commands.append(cmd)
            data: Any = None
            if cmd[0] == "get_property":
                data = self.track_list if cmd[1] == "track-list" else self.props.get(cmd[1])
            elif cmd[0] == "set_property":
                self.props[cmd[1]] = cmd[2]
                if cmd[1] in ("sid", "aid"):
                    kind = "sub" if cmd[1] == "sid" else "audio"
                    for t in self.track_list:
                        if t["type"] == kind:
                            t["selected"] = t["id"] == cmd[2]
            elif cmd[0] == "loadfile":
                self.entries += 1
                data = {"playlist_entry_id": self.entries}
            elif cmd[0] == "sub-add":
                n = max([t["id"] for t in self.track_list if t["type"] == "sub"], default=0) + 1
                self.track_list.append({"id": n, "type": "sub", "external": True, "external-filename": cmd[1],
                                        "title": cmd[3], "lang": cmd[4], "selected": False})
            writer.write((json.dumps({"request_id": msg["request_id"], "error": "success", "data": data}) + "\n").encode())
            await writer.drain()

    async def send(self, event: dict[str, Any]) -> None:
        for w in self.writers:
            w.write((json.dumps(event) + "\n").encode())
            await w.drain()

    def sent(self, name: str) -> list[list[Any]]:
        return [c for c in self.commands if c[0] == name]


# mpv's view of GT_DETAIL's file (ff-index = Plex stream index)
GT_TRACKS = [
    {"id": 1, "type": "video", "ff-index": 0, "codec": "hevc", "selected": True},
    {"id": 1, "type": "audio", "ff-index": 1, "lang": "eng", "codec": "eac3", "selected": True},
    {"id": 2, "type": "audio", "ff-index": 2, "lang": "spa", "codec": "ac3"},
    {"id": 1, "type": "sub", "ff-index": 3, "lang": "eng", "forced": True, "codec": "subrip"},
    {"id": 2, "type": "sub", "ff-index": 4, "lang": "eng", "codec": "subrip"},
]


@pytest.fixture(autouse=True)
def no_real_xrandr(monkeypatch):
    """Never switch the machine running the tests: a Daemon's RefreshMatcher gets no xrandr."""
    import mehd.display

    async def none(args):
        raise RuntimeError("no xrandr in tests")

    monkeypatch.setattr(mehd.display, "_xrandr", none)


@pytest.fixture(autouse=True)
def no_real_controllers(monkeypatch):
    """Never read the test machine's game controllers or make a virtual keyboard on it."""
    import mehd.pad

    def no_keyboard():
        raise OSError("no uinput in tests")

    monkeypatch.setattr(mehd.pad, "pads", lambda: {})
    monkeypatch.setattr(mehd.pad, "Keyboard", no_keyboard)


@pytest.fixture(autouse=True)
def no_real_lan(monkeypatch):
    """Never broadcast Steam's discovery on the test machine's network."""
    import mehd.remoteplay

    monkeypatch.setattr(mehd.remoteplay, "discover", lambda *a, **k: {})


@pytest.fixture(autouse=True)
def no_real_box_files(monkeypatch, tmp_path):
    """Never read the test machine's own MEH. files: a dev machine can be a box too (lostandfound,
    2026-12-19), with hand-picked YouTube lists and YouTube cookies of its own."""
    import mehd.youtube.client
    import mehd.youtube.lists

    monkeypatch.setattr(mehd.youtube.lists, "FILE", tmp_path / "no-youtube-lists.json")
    monkeypatch.setattr(mehd.youtube.client, "COOKIES", tmp_path / "no-youtube-cookies.txt")
