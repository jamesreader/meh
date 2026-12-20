"""The YouTube tab's extra rows (James, 2026-12-19: "more rows, more variety, more recommendations")."""

import asyncio

import httpx

from mehd.youtube.discover import Discover, lockups, popular


def lockup(vid, title, channel, length, views="1.2M"):
    return {"lockupViewModel": {
        "contentId": vid, "contentType": "LOCKUP_CONTENT_TYPE_VIDEO",
        "contentImage": {"thumbnailViewModel": {"overlays": [{"thumbnailBottomOverlayViewModel": {"badges": [
            {"thumbnailBadgeViewModel": {"text": length}}]}}]}},
        "metadata": {"lockupMetadataViewModel": {
            "title": {"content": title},
            "image": {"decoratedAvatarViewModel": {"rendererContext": {"commandContext": {"onTap": {"innertubeCommand": {
                "browseEndpoint": {"browseId": "UC" + channel}}}}}}},
            "metadata": {"contentMetadataViewModel": {"metadataRows": [
                {"metadataParts": [{"text": {"content": channel}}]},
                {"metadataParts": [{"text": {"content": views}}, {"text": {"content": "2w ago"}}]}]}}}}}}


def page(*items):
    return {"contents": {"twoColumnWatchNextResults": {"secondaryResults": {"secondaryResults": {"results": [
        *items, {"reelShelfRenderer": {}}, {"continuationItemRenderer": {}}]}}}}}


def test_up_next_is_read_from_youtubes_lockups():
    got = lockups(page(lockup("aaaaaaaaaaa", "A video", "Chan", "1:30:11"), lockup("bbbbbbbbbbb", "Short one", "Two", "0:41", "18K")))
    assert got[0] == {"id": "aaaaaaaaaaa", "title": "A video", "channel": "Chan", "channel_id": "UCChan",
                      "duration": 5411, "view_count": 1_200_000}
    assert got[1]["duration"] == 41 and got[1]["view_count"] == 18_000


def v(n, secs=600, channel=None):
    return {"source": "youtube", "id": f"vid{n:08d}", "title": f"Video {n}", "channel": channel or f"C{n}",
            "duration_ms": secs * 1000}


class Google:
    signed_in = True

    def __init__(self):
        self.asked = []

    async def api(self, method, path, params=None):
        self.asked.append(params["videoCategoryId"])
        cat = int(params["videoCategoryId"])
        if params.get("pageToken"):
            return {"items": []}
        return {"nextPageToken": "p2", "items": [
            {"id": f"pop{cat:03d}{i:05d}", "snippet": {"title": f"Popular {i}", "channelTitle": "P", "channelId": "UCp",
                                                       "publishedAt": "2026-12-01T00:00:00Z", "liveBroadcastContent": "none"},
             "contentDetails": {"duration": "PT45S" if i % 2 else "PT12M"}, "statistics": {"viewCount": "100"}}
            for i in range(12)]}


async def test_popular_leaves_out_shorts_and_pages_on():
    g = Google()
    got = await popular(g, "28")
    assert len(got) == 6 and all(x["duration_ms"] == 720_000 for x in got) and g.asked == ["28", "28"]
    assert got[0]["timestamp"] and got[0]["channel"] == "P"


async def test_because_you_watched_rows_from_history_and_later():
    asked = []

    def handler(req: httpx.Request) -> httpx.Response:
        import json
        vid = json.loads(req.content)["videoId"]
        asked.append(vid)
        n = int(vid[3:])
        return httpx.Response(200, json=page(*(lockup(f"rel{n:03d}{i:05d}", f"Rel {i}", "R", "10:00") for i in range(8)),
                                             lockup(f"clp{n:03d}00000", "A clip", "R", "0:30"),
                                             lockup("vid00000002", "Already watched", "R", "10:00")))

    async def no_shorts(vs):
        return vs

    history = [v(1), v(2, 30), v(3, channel="C1"), v(4, 4 * 3600), v(5, 5 * 3600), v(6), v(7), v(8), v(9)]
    later = [v(20), v(21), v(22)]
    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as http:
        g = Google()
        g.signed_in = False
        d = Discover(http, g, no_shorts)
        rows = await d.make(history, later, skip={"vid00000006"})
    # the first few, one per channel, no clip, one ambience video, not what's in a list
    assert asked == ["vid00000001", "vid00000004", "vid00000007", "vid00000008", "vid00000020", "vid00000021"]
    assert [r["title"] for r in rows] == ["Because you watched Video 1", "Because you watched Video 4",
                                          "Because you watched Video 7", "Because you watched Video 8",
                                          "More like Video 20", "More like Video 21"]
    ids = [x["id"] for r in rows for x in r["items"]]
    assert len(ids) == len(set(ids)) and "vid00000002" not in ids and not any(i.startswith("clp") for i in ids)


async def test_the_rows_are_kept_and_made_again_in_the_background():
    now = [0.0]
    made = []

    class D(Discover):
        async def make(self, history, later, skip):
            made.append(now[0])
            return [{"id": f"yt.because.{len(made)}", "title": "x", "items": []}]

    d = D(None, None, None, clock=lambda: now[0])
    assert (await d.rows([], [], set()))[0]["id"] == "yt.because.1"
    now[0] = 10
    assert (await d.rows([], [], set()))[0]["id"] == "yt.because.1" and made == [0.0]
    now[0] = 4000  # stale: this time the old rows, the new ones next time
    assert (await d.rows([], [], set()))[0]["id"] == "yt.because.1"
    await asyncio.sleep(0)
    await d._making
    assert (await d.rows([], [], set()))[0]["id"] == "yt.because.2"
