"""What was meant. Everyday commands (pause, louder, skip ahead five minutes) are matched here
with no round trip; anything that names a title goes to the local LLM, which also fixes misheard
names ("doon part 3" -> "Dune: Part Three"). Without an LLM, simple patterns cover play / get /
search / YouTube / trailers.

An intent is a dict: {"action": ..., plus what that action needs}:
  pause, resume, stop, next, skip, home, back, mute, tv_off, screensaver
  seek {seconds}         volume {steps} (+ up, - down)
  picture {setting, value} | {setting, delta} | {preset} | {save_as} | {screen}   (the TV's picture)
  play / open / get {title, year, kind, season, episode}
  search / youtube {query}        trailers {channel}       unknown
  ambience {query}       a random video from the hand-picked lists ("pick a rainstorm ambience video")
"""

import json
import re
from typing import Any

import httpx

NUMBERS = {
    "a": 1, "an": 1, "one": 1, "two": 2, "three": 3, "four": 4, "five": 5, "six": 6, "seven": 7, "eight": 8,
    "nine": 9, "ten": 10, "eleven": 11, "twelve": 12, "fifteen": 15, "twenty": 20, "thirty": 30, "forty": 40,
    "forty five": 45, "fifty": 50, "sixty": 60, "ninety": 90, "a couple": 2, "a couple of": 2, "couple": 2,
    "a few": 3, "few": 3, "half an": 0.5, "half a": 0.5,
}
NUM = r"(\d+|" + "|".join(sorted((re.escape(k) for k in NUMBERS), key=len, reverse=True)) + r")"
CHANNELS = ("coming-soon", "horror", "sci-fi", "action", "comedy", "thriller", "animation", "80s", "90s", "00s")


def number(word: str) -> float:
    return float(word) if word.isdigit() else float(NUMBERS.get(word, 1))


def clean(text: str) -> str:
    t = text.lower().strip()
    t = re.sub(r"[^\w\s'-]", " ", t)
    t = re.sub(r"^(hey |ok |okay |um+ |uh+ |so |please |can you |could you |would you |i want to |i wanna |let's |lets )+", "", t)
    t = re.sub(r"\s+(please|now|for me|thanks|thank you)$", "", t)
    return re.sub(r"\s+", " ", t).strip()


UNITS = {"zero": 0, "one": 1, "two": 2, "three": 3, "four": 4, "five": 5, "six": 6, "seven": 7, "eight": 8,
         "nine": 9, "ten": 10, "eleven": 11, "twelve": 12, "thirteen": 13, "fourteen": 14, "fifteen": 15,
         "sixteen": 16, "seventeen": 17, "eighteen": 18, "nineteen": 19}
TENS = {"twenty": 20, "thirty": 30, "forty": 40, "fifty": 50, "sixty": 60, "seventy": 70, "eighty": 80, "ninety": 90}


def whole(words: str) -> int | None:
    """0-100 from digits or words ("seventy five", "a hundred"); None if it isn't one."""
    w = words.replace("-", " ").split()
    if len(w) == 1 and w[0].isdigit():
        return int(w[0])
    if w in (["hundred"], ["a", "hundred"], ["one", "hundred"]):
        return 100
    if len(w) == 1:
        return UNITS.get(w[0], TENS.get(w[0]))
    if len(w) == 2 and w[0] in TENS and w[1] in UNITS and 0 < UNITS[w[1]] < 10:
        return TENS[w[0]] + UNITS[w[1]]
    return None


PIC = r"(?P<s>back ?light|brightness)"
AMOUNT = r"(?P<n>\d{1,3}|(?:a |one )?hundred|[a-z]+(?: [a-z]+)?)"


def picture(t: str) -> dict[str, Any] | None:
    """The TV's picture: "backlight to 50", "brightness down a bit", "dim the TV", "remember this as night"."""
    def setting(m: re.Match) -> str:
        return "backlight" if m.group("s").startswith("back") else "brightness"
    if m := re.fullmatch(r"(?:set |turn |put )?(?:the )?screen brightness (?:(?:all the way )?(?:up|down) )?(?:to )?(?:the )?(?P<w>lowest|darkest|minimum|min|highest|brightest|maximum|max)", t):
        return {"action": "picture", "screen": "darkest" if m.group("w") in ("lowest", "darkest", "minimum", "min") else "brightest"}
    if m := re.fullmatch(rf"(?:(?:set|turn|put|change|make|bring) )?(?:the )?(?:tv'?s? )?{PIC}(?: (?:up|down|back))?(?: (?:up|down))? (?:to|at) {AMOUNT}(?: percent)?", t) \
            or re.fullmatch(rf"(?:the )?{PIC} {AMOUNT}(?: percent)?", t):
        n = whole(m.group("n"))
        if n is not None and 0 <= n <= 100:
            return {"action": "picture", "setting": setting(m), "value": n}
    if m := re.fullmatch(rf"(?:turn |bring |put )?(?:the )?{PIC} (?P<d>up|down)(?: (?:by )?{AMOUNT}| (?P<how>a lot|a little|a bit|a tad|some|more))?", t) \
            or re.fullmatch(rf"(?:turn|bring) (?P<d>up|down) the {PIC}(?: (?:by )?{AMOUNT}| (?P<how>a lot|a little|a bit|a tad|some|more))?", t):
        n = whole(m.group("n")) if m.group("n") else None
        step = n if n is not None else {"a lot": 25, "a little": 5, "a tad": 5}.get(m.group("how") or "", 10)
        return {"action": "picture", "setting": setting(m), "delta": step if m.group("d") == "up" else -step}
    if m := re.fullmatch(r"(?:remember|save|keep) (?:this|these|that|the picture|this picture|these settings)(?: settings)? (?:as|for) (?P<p>night|day)(?: ?time)?(?: mode)?", t):
        return {"action": "picture", "save_as": m.group("p")}
    if re.fullmatch(r"(?:dim|darken) (?:the )?(?:tv|screen|picture)(?: down)?|make (?:it|the (?:tv|screen|picture)) darker|(?:the )?(?:tv|screen|picture) is too bright|it's too bright|too bright|night ?mode|night ?time mode|movie night mode", t):
        return {"action": "picture", "preset": "night"}
    if re.fullmatch(r"(?:brighten|lighten) (?:the )?(?:tv|screen|picture)(?: (?:up|back up))?|make (?:it|the (?:tv|screen|picture)) brighter|(?:the )?(?:tv|screen|picture) is too dark|it's too dark|too dark|day ?mode|day ?time mode|normal (?:picture|brightness)", t):
        return {"action": "picture", "preset": "day"}
    return None


def quick(text: str) -> dict[str, Any] | None:
    """Transport, volume, TV and navigation: matched on the spot, no LLM."""
    t = clean(text)
    if p := picture(t):
        return p
    if re.search(r"\b(ambiance|ambience|ambient|fireplace)\b", t) and not re.search(r"\b(youtube|trailers?)\b", t):
        return {"action": "ambience", "query": t}
    if re.fullmatch(r"(pause|pause it|pause (this|that|the (movie|show|video))|hold on|wait|freeze)", t):
        return {"action": "pause"}
    if re.fullmatch(r"(play|resume|unpause|continue|keep (going|playing)|go on|carry on|play it)", t):
        return {"action": "resume"}
    if re.fullmatch(r"(stop|stop (it|this|that|playing|watching|the (movie|show|video))|quit|exit|i'm done|we're done)", t):
        return {"action": "stop"}
    if m := re.fullmatch(rf"(skip|jump|go|fast forward|move) ?(ahead|forward|forwards)? (by )?{NUM} (second|seconds|minute|minutes|min|mins)", t):
        if m.group(2) or m.group(1) in ("fast forward", "skip", "jump"):
            n = number(m.group(4)) * (60 if m.group(5).startswith("min") else 1)
            return {"action": "seek", "seconds": n}
    if m := re.fullmatch(rf"(go|skip|jump|rewind|move) ?(back|backward|backwards)? (by )?{NUM} (second|seconds|minute|minutes|min|mins)", t):
        if m.group(2) or m.group(1) == "rewind":
            n = number(m.group(4)) * (60 if m.group(5).startswith("min") else 1)
            return {"action": "seek", "seconds": -n}
    if re.fullmatch(r"(rewind|rewind (a bit|a little)|go back a (bit|little)|what did (he|she|they) say)", t):
        return {"action": "seek", "seconds": -10}
    if re.fullmatch(r"(skip (the )?(intro|credits|opening|recap|this)|skip it)", t):
        return {"action": "skip"}
    if re.fullmatch(r"(next|next episode|play the next (one|episode)|skip to the next (one|episode))", t):
        return {"action": "next"}
    if m := re.fullmatch(rf"(turn (it|the volume|the sound) up|volume up|louder|turn up the volume|crank it|i can't hear( it)?)( (by )?{NUM})?( (a lot|a little|a bit|a tad))?", t):
        return {"action": "volume", "steps": _steps(m.group(6), m.group(8), 1)}
    if m := re.fullmatch(rf"(turn (it|the volume|the sound) down|volume down|quieter|softer|turn down the volume|too loud)( (by )?{NUM})?( (a lot|a little|a bit|a tad))?", t):
        return {"action": "volume", "steps": _steps(m.group(5), m.group(7), -1)}
    if re.fullmatch(r"(mute|unmute|mute (it|the tv|the sound)|unmute (it|the tv|the sound)|silence)", t):
        return {"action": "mute"}
    if re.fullmatch(r"(turn (off )?the tv off|turn off the tv|tv off|turn it all off|good ?night|shut it down|power off)", t):
        return {"action": "tv_off"}
    if re.fullmatch(r"(?:(?:start|show|run|put on|turn on|bring up|go to|switch to) )?(?:the |a )?screen ?saver(?: on| mode)?", t):
        return {"action": "screensaver"}
    if re.fullmatch(r"(go home|home|home screen|take me home|main menu)", t):
        return {"action": "home"}
    if re.fullmatch(r"(go back|back)", t):
        return {"action": "back"}
    return None


def _steps(num: str | None, how: str | None, sign: int) -> int:
    if num:
        return sign * max(1, min(20, int(number(num))))
    return sign * {"a lot": 8, "a little": 1, "a bit": 2, "a tad": 1}.get(how or "", 4)


def rules(text: str) -> dict[str, Any]:
    """Without an LLM: the common shapes of play / get / search / YouTube / trailers."""
    t = clean(text)
    for word, era in (("eighties", "80s"), ("nineties", "90s"), ("two thousands", "00s"), ("noughties", "00s"), ("science fiction", "sci-fi")):
        t = t.replace(word, era)
    if m := re.search(r"\b(" + "|".join(c.replace("-", "[- ]?") for c in CHANNELS[1:]) + r"|new|upcoming|coming soon)\b.*\btrailers?\b|\btrailer park\b", t):
        word = (m.group(1) or "").replace(" ", "-")
        channel = "coming-soon" if word in ("new", "upcoming", "coming-soon", "") else word.replace("scifi", "sci-fi")
        return {"action": "trailers", "channel": channel if channel in CHANNELS else "coming-soon"}
    if m := re.fullmatch(r"(search|look|find|look up)( (on )?youtube for| youtube for| youtube)\s+(.+)", t):
        return {"action": "youtube", "query": m.group(4)}
    if m := re.fullmatch(r"(play|put on|watch|find|search for|show me)\s+(.+?)\s+on youtube", t):
        return {"action": "youtube", "query": m.group(2)}
    if m := re.fullmatch(r"youtube\s+(.+)", t):
        return {"action": "youtube", "query": m.group(1)}
    if m := re.fullmatch(r"(search for|search|find me|find|look for|look up|anything with|something with|movies with|shows with)\s+(.+)", t):
        return {"action": "search", "query": m.group(2)}
    if m := re.fullmatch(r"(get me|go get|get|download|grab|add|i want to get)\s+(.+)", t):
        return {"action": "get", **_title(m.group(2))}
    if m := re.fullmatch(r"(open|go to|show me|pull up|take me to)\s+(.+)", t):
        return {"action": "open", **_title(m.group(2))}
    if m := re.fullmatch(r"(play|put on|watch|start|let's watch|i want to watch)\s+(.+)", t):
        return {"action": "play", **_title(m.group(2))}
    return {"action": "unknown"}


def _title(words: str) -> dict[str, Any]:
    out: dict[str, Any] = {"title": words, "year": None, "kind": None, "season": None, "episode": None}
    if m := re.search(rf"\s+season {NUM}( episode {NUM})?$", words):
        out["season"] = int(number(m.group(1)))
        out["episode"] = int(number(m.group(3))) if m.group(3) else None
        out["kind"] = "show"
        out["title"] = words[: m.start()]
    elif m := re.search(r"\s+s(\d+) ?e(\d+)$", words):
        out.update(season=int(m.group(1)), episode=int(m.group(2)), kind="show", title=words[: m.start()])
    out["title"] = re.sub(r"^(the movie|the show|the film)\s+", "", out["title"]).strip()
    return out


SYSTEM = """You turn what someone said to their TV into one command for MEH., a media center (their Plex library, YouTube, and Radarr/Sonarr for getting things they don't have).
The words come from speech-to-text and may be misheard: fix obvious mishearings of movie, show, person and channel names ("doon" -> "Dune"), and keep every part of the title they said (sequel numbers, "Part Three", subtitles).
Answer with one JSON object and nothing else:
{"action": "play"|"open"|"get"|"search"|"youtube"|"trailers"|"ambience"|"picture"|"unknown",
 "title": "<movie or show name, properly spelled>" or null, "year": <int or null>, "kind": "movie"|"show"|null,
 "season": <int or null>, "episode": <int or null>, "query": "<search words>" or null, "channel": "<trailer channel>" or null,
 "setting": "backlight"|"brightness"|null, "value": <0-100 or null>, "delta": <int or null>, "preset": "night"|"day"|null}
- play: watch a movie or show ("play", "put on", "watch", "I want to see")
- open: show a title's page without playing ("show me Dune", "go to Severance", "what's Dune about")
- get: download or add something they don't have ("get me", "download", "add")
- search: find things in general ("find", "search for", "something with Tom Hanks", "movies about sharks"): query = what to search for
- youtube: anything on YouTube ("search YouTube for", "play MrBeast on YouTube"): query = what to search for
- picture: the TV's picture: setting + value for "backlight to 50", setting + delta for "brightness up a bit" (10; a lot 25), preset "night" to dim the screen or "day" to brighten it
- ambience: a cozy background video from their own hand-picked lists (fireplaces, rain and thunderstorms, snowy cabins, cozy jazz, Christmas): "put on something cozy", "play a thunderstorm", "pick a random ambience video": query = the mood words ("rainstorm", "christmas fireplace") or null for any
- trailers: Trailer Park, a run of trailers; channel is one of coming-soon, horror, sci-fi, action, comedy, thriller, animation, 80s, 90s, 00s
- unknown: anything else
kind: "movie" or "show" from what you know about the title (Severance and The Bear are shows), null if you don't know"""


async def understand(http: httpx.AsyncClient, url: str, model: str, text: str, hints: list[str] | None = None) -> dict[str, Any]:
    said = text
    if hints:
        said += ("\n\n(Titles in their library that sound close: " + "; ".join(hints)
                 + ". If one of these is clearly what they said, use it exactly; otherwise ignore them.)")
    r = await http.post(f"{url.rstrip('/')}/chat/completions", timeout=15, json={
        "model": model, "temperature": 0, "max_tokens": 200,
        "messages": [{"role": "system", "content": SYSTEM}, {"role": "user", "content": said}]})
    r.raise_for_status()
    content = r.json()["choices"][0]["message"]["content"] or ""
    m = re.search(r"\{.*\}", content, re.S)
    if not m:
        return {"action": "unknown"}
    out = json.loads(m.group(0))
    if out.get("action") == "trailers" and out.get("channel") not in CHANNELS:
        out["channel"] = "coming-soon"
    return out
