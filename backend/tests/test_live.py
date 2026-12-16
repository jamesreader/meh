"""Plex's notification socket: which messages count, the debounce, and reconnecting."""

import asyncio
import json

from mehd.plex.live import PlexLive, relevant


def timeline(**e):
    return {"NotificationContainer": {"type": "timeline", "TimelineEntry": [{"identifier": "com.plexapp.plugins.library", **e}]}}


def test_what_counts_as_the_library_changing():
    assert relevant(timeline(type=1, state=5, itemID="1"))  # a movie, processed
    assert relevant(timeline(type=4, state=9, itemID="2"))  # an episode, deleted
    assert not relevant(timeline(type=1, state=0, itemID="1"))  # still being added
    assert not relevant(timeline(type=8, state=5, itemID="3"))  # music: not MEH.'s
    assert relevant({"NotificationContainer": {"type": "activity", "ActivityNotification": [
        {"event": "ended", "Activity": {"type": "library.refresh.items"}}]}})
    assert not relevant({"NotificationContainer": {"type": "activity", "ActivityNotification": [
        {"event": "started", "Activity": {"type": "library.refresh.items"}}]}})
    assert not relevant({"NotificationContainer": {"type": "playing", "PlaySessionStateNotification": [{}]}})
    assert not relevant({})


class FakeSocket:
    def __init__(self, messages, then_drop=True):
        self.messages = messages
        self.then_drop = then_drop

    async def __aenter__(self):
        return self

    async def __aexit__(self, *exc):
        return False

    def __aiter__(self):
        return self._gen()

    async def _gen(self):
        for m in self.messages:
            yield json.dumps(m)
        if not self.then_drop:
            await asyncio.Event().wait()
        raise ConnectionError("dropped")


async def test_a_burst_runs_the_handler_once_and_reconnects():
    calls, connects = [], []
    burst = [timeline(type=1, state=5, itemID=str(i)) for i in range(5)] + [timeline(type=1, state=0, itemID="9")]

    def connect(url, **kw):
        connects.append((url, kw["additional_headers"]))
        # first connection: a burst, then it drops; the second stays up quietly
        return FakeSocket(burst) if len(connects) == 1 else FakeSocket([], then_drop=False)

    async def on_change():
        calls.append(1)

    live = PlexLive("https://plex.example:32400", {"X-Plex-Token": "t"}, on_change, debounce=0.05, connect=connect)
    live.start()
    for _ in range(60):
        await asyncio.sleep(0.05)
        if len(connects) >= 2 and len(calls) >= 2:
            break
    await live.close()
    assert connects[0] == ("wss://plex.example:32400/:/websockets/notifications", {"X-Plex-Token": "t"})
    # one for the burst; one after reconnecting (whatever happened while it was down)
    assert len(calls) == 2 and len(connects) == 2
