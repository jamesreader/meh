"""Backdrops for the screensaver: the library's own background art, leaning to what's new and
what hasn't been watched yet, with a little of everything else mixed in."""

import asyncio
import random
from typing import Any

RECENT = 24  # newest additions per library
UNWATCHED = 40  # a random handful of the unwatched, per library
ANY = 24  # and of everything, so old favourites turn up too
SLIDES = 60  # per run; the screensaver asks again when it runs out
EVERY = 4  # one slide in EVERY is from the "anything" pile


def slide(item: dict[str, Any]) -> dict[str, Any] | None:
    if not item.get("backdrop") or not item.get("id"):
        return None
    return {"id": item["id"], "title": item.get("title", ""), "year": item.get("year"),
            "type": item.get("type", ""), "backdrop": item["backdrop"]}


async def gather(server: Any) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """(lean, rest): recently added and unwatched titles, then a random sample of everything."""
    sections = await server.sections()

    async def one(sid: str) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
        recent, fresh, anything = await asyncio.gather(
            server.section_items(sid, 0, RECENT, sort="addedAt", desc=True),
            server.section_items(sid, 0, UNWATCHED, sort="random", unwatched=True),
            server.section_items(sid, 0, ANY, sort="random"))
        return recent["items"] + fresh["items"], anything["items"]

    lean: dict[str, dict[str, Any]] = {}
    rest: dict[str, dict[str, Any]] = {}
    for got_lean, got_rest in await asyncio.gather(*(one(s["id"]) for s in sections)):
        for it in got_lean:
            if s := slide(it):
                lean.setdefault(s["id"], s)
        for it in got_rest:
            if (s := slide(it)) and s["id"] not in lean:
                rest.setdefault(s["id"], s)
    return list(lean.values()), list(rest.values())


def mix(lean: list[dict[str, Any]], rest: list[dict[str, Any]], rng: random.Random | None = None,
        size: int = SLIDES) -> list[dict[str, Any]]:
    """Shuffled, three new-or-unwatched slides to every one from anywhere."""
    rng = rng or random.Random()
    a = rng.sample(lean, len(lean))
    b = rng.sample(rest, len(rest))
    out: list[dict[str, Any]] = []
    while len(out) < size and (a or b):
        from_rest = (len(out) % EVERY == EVERY - 1 and b) or not a
        out.append(b.pop() if from_rest else a.pop())
    return out
