import json
import time

import httpx

from mehd.scenes import Scenes
from mehd.tvmaze import TVmaze, plain, summaries

OFFICE = {"title": "The Office (US)", "Guid": [{"id": "imdb://tt0386676"}, {"id": "tvdb://73244"}]}
EPISODES = [{"id": 1, "season": 2, "number": 12, "name": "The Injury",
             "summary": "<p>Michael accidentally burns his foot on his George Foreman Grill.</p>"},
            {"id": 2, "season": 4, "number": 13, "name": "Dinner Party", "summary": "<p>Michael traps Pam &amp; Jim.</p>"}]


def tvmaze_transport(calls, fail=False):
    def handler(req):
        calls.append(str(req.url))
        if fail:
            return httpx.Response(503)
        if req.url.path == "/lookup/shows":
            assert req.url.params.get("thetvdb") == "73244"  # only the show's id goes out
            return httpx.Response(200, json={"id": 526, "name": "The Office"})
        if req.url.path == "/shows/526/episodes":
            return httpx.Response(200, json=EPISODES)
        return httpx.Response(404)
    return httpx.MockTransport(handler)


async def test_episodes_are_fetched_kept_and_kept_when_tvmaze_is_down(tmp_path):
    calls = []
    async with httpx.AsyncClient(transport=tvmaze_transport(calls)) as http:
        tv = TVmaze(http, tmp_path)
        eps = await tv.episodes(OFFICE)
        assert eps[0] == {"season": 2, "number": 12, "name": "The Injury",
                          "summary": "Michael accidentally burns his foot on his George Foreman Grill."}
        assert eps[1]["summary"] == "Michael traps Pam & Jim."
        n = len(calls)
        assert await tv.episodes(OFFICE) == eps and len(calls) == n  # kept: no second fetch
        assert await tv.episodes({"title": "No ids"}) == []

    cached = tmp_path / "tvdb-73244.json"
    data = json.loads(cached.read_text())
    data["at"] = time.time() - 30 * 86400  # a month old
    cached.write_text(json.dumps(data))
    calls = []
    async with httpx.AsyncClient(transport=tvmaze_transport(calls, fail=True)) as http:
        assert await TVmaze(http, tmp_path).episodes(OFFICE) == eps and calls  # tried, then the old copy


def test_summaries_match_by_title_before_number():
    # Plex joined a double episode, so its numbers drift: "Dinner Party" is S4E9 in Plex, S4E13 on TVmaze
    plex = [{"ratingKey": 9002, "parentIndex": 2, "index": 12, "title": "The Injury"},
            {"ratingKey": 9010, "parentIndex": 4, "index": 9, "title": "Dinner Party"},
            {"ratingKey": 9011, "parentIndex": 4, "index": 13, "title": "Goodbye, Toby (1)"}]
    guide = [{"season": 2, "number": 12, "name": "The Injury", "summary": "Grill."},
             {"season": 4, "number": 13, "name": "Dinner Party", "summary": "Pam and Jim."}]
    assert summaries(plex, guide) == {"9002": "Grill.", "9010": "Pam and Jim."}
    assert plain("<p>A &amp; B</p>") == "A & B"


async def test_the_episode_pick_reads_tvmaze_where_it_says_more(tmp_path):
    asked = []

    def handler(req):
        asked.append(json.loads(req.content)["messages"][-1]["content"])
        return httpx.Response(200, json={"choices": [{"message": {"content": '{"episodes": [{"title": "The Injury"}]}'}}]})

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as http:
        s = Scenes(http, tmp_path, "http://llm/v1")
        eps = [{"ratingKey": 9002, "parentIndex": 2, "index": 12, "title": "The Injury",
                "summary": "Michael overreacts to an 'injury' he has."}]
        picks = await s.pick_episodes("The Office", eps, "Michael burns his foot on the grill",
                                      {"9002": "Michael accidentally burns his foot on his George Foreman Grill."})
        assert picks == eps
        assert "Michael overreacts to an 'injury' he has. / Michael accidentally burns his foot on his George Foreman Grill." in asked[0]
