"""What was meant. Everyday commands (pause, louder, skip ahead five minutes) are matched here
with no round trip; anything else goes to the voice agent (agent.py: the local LLM with MEH.'s
tools, for whole sentences), which also fixes misheard names ("doon part 3" -> "Dune: Part
Three"). Without an LLM, simple patterns cover play / get / search / YouTube / trailers / ambience.

An intent is a dict: {"action": ..., plus what that action needs}:
  pause, resume, stop, next, skip, home, back, mute, tv_on, tv_off, screensaver
  seek {seconds | to_seconds}       volume {steps} (+ up, - down)
  picture {setting, value} | {setting, delta} | {preset} | {save_as} | {screen}   (the TV's picture)
  play / open / get {title, year, kind, season, episode}
  search / youtube {query}        trailers {channel}       unknown
  ambience {query}       a random video from the hand-picked lists ("pick a rainstorm ambience video")
"""

import re
from typing import Any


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


TIME_UNIT = {"second": 1, "seconds": 1, "sec": 1, "secs": 1, "minute": 60, "minutes": 60, "min": 60, "mins": 60,
             "hour": 3600, "hours": 3600, "hr": 3600, "hrs": 3600}
COUNT = (r"(?:\d+(?:\.\d+)?|a couple(?: of)?|couple(?: of)?|a few|an|a|"
         + "|".join(sorted([rf"{t}(?:[ -](?:{'|'.join(k for k in UNITS if 0 < UNITS[k] < 10)}))?" for t in TENS]
                           + [k for k in UNITS], key=len, reverse=True)) + ")")
SPAN_PART = re.compile(rf"(?P<n>{COUNT})(?P<h1> and a half)? (?P<u>{'|'.join(sorted(TIME_UNIT, key=len, reverse=True))})\b(?P<h2> and a half)?")


def span(t: str) -> float | None:
    """A spoken length of time in seconds: "37 seconds", "a half hour", "half an hour", "an hour and
    15 minutes", "a minute and a half", "two and a half minutes", "a couple of minutes". None if
    there's anything else in it."""
    t = re.sub(r"\b(?:a |one )?half (?:an |a )?(hour|minute)\b", r"0.5 \1", t.strip())
    total, rest, at = 0.0, [], 0
    for m in SPAN_PART.finditer(t):
        rest.append(t[at:m.start()])
        at = m.end()
        w = m.group("n")
        n = (float(w) if w[0].isdigit() else 1 if w in ("a", "an") else 2 if "couple" in w else 3 if w == "a few"
             else whole(w))
        if n is None:
            return None
        total += (n + (0.5 if m.group("h1") or m.group("h2") else 0)) * TIME_UNIT[m.group("u")]
    rest.append(t[at:])
    if at == 0 or re.sub(r"\b(and|plus)\b|[ ,]", "", "".join(rest)):
        return None
    return total


def seek_words(t: str) -> dict[str, Any] | None:
    """Rewind or fast-forward by any amount ("rewind 37 seconds", "fast forward a half hour", "back
    up a minute and a half"), or jump to a time ("go to the 45 minute mark", "start it over")."""
    if re.fullmatch(r"(?:start (?:it |this |the (?:movie|show|episode|video) )?(?:over|from the (?:beginning|start|top))|"
                    r"restart(?: it| this)?|(?:go|rewind|take it|skip|jump)(?: it)?(?: back| all the way back)? to the (?:beginning|start|top)|"
                    r"from the (?:top|beginning))", t):
        return {"action": "seek", "to_seconds": 0}
    if m := re.fullmatch(r"(?:go|skip|jump|seek|start|play|pick it up)(?: it| this)?(?: (?:back|ahead|forward))? (?:to|at|from) "
                         r"(?:the )?(?P<s>.+?)(?: (?:mark|point|spot|in))?", t):
        s = span(re.sub(r"\b(minute|hour|second)\b$", r"\1s", m.group("s")))
        if s is not None:
            return {"action": "seek", "to_seconds": s}
    if m := re.fullmatch(r"(?:(?:skip|jump|go|move|zip|scoot)(?: it)? (?:ahead|forward|forwards)|fast ?forward(?: it)?|skip(?: it)?|"
                         r"jump(?: it)? ahead|forward)(?: by)? (?P<s>.+)", t):
        if (s := span(m.group("s"))) is not None:
            return {"action": "seek", "seconds": s}
    if m := re.fullmatch(r"(?:(?:go|skip|jump|move|scoot|take it|bring it)(?: it)? (?:back|backward|backwards)|rewind(?: it)?|"
                         r"back(?: it)? up)(?: by)? (?P<s>.+)", t):
        if (s := span(m.group("s"))) is not None:
            return {"action": "seek", "seconds": -s}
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
    if re.fullmatch(r"(pause|paws|paz|pas|pawz|pause it|pause (this|that|the (movie|show|video))|hold on|wait|freeze)", t):
        return {"action": "pause"}
    if re.fullmatch(r"(play|resume|unpause|continue|keep (going|playing)|go on|carry on|play it)", t):
        return {"action": "resume"}
    if re.fullmatch(r"(stop|stop (it|this|that|playing|watching|the (movie|show|video))|quit|exit|i'm done|we're done)", t):
        return {"action": "stop"}
    if s := seek_words(t):
        return s
    if re.fullmatch(r"(rewind|rewind (it )?(a bit|a little)|go back a (bit|little)|back it up( a bit)?|what did (he|she|they) say)", t):
        return {"action": "seek", "seconds": -10}
    if re.fullmatch(r"(skip (the )?(intro|credits|opening|recap|this)|skip it)", t):
        return {"action": "skip"}
    if re.fullmatch(r"(next|next (episode|video)|play the next (one|episode|video)|skip to the next (one|episode|video))", t):
        return {"action": "next"}
    if re.fullmatch(r"(previous|previous (episode|video)|play the (previous|last) (one|episode|video)|go back (one|an episode|a video))", t):
        return {"action": "previous"}
    if m := re.fullmatch(rf"(turn (it|the volume|the sound) up|volume up|louder|turn up the volume|crank it|i can't hear( it)?)( (by )?{NUM})?( (a lot|a little|a bit|a tad))?", t):
        return {"action": "volume", "steps": _steps(m.group(6), m.group(8), 1)}
    if m := re.fullmatch(rf"(turn (it|the volume|the sound) down|volume down|quieter|softer|turn down the volume|too loud)( (by )?{NUM})?( (a lot|a little|a bit|a tad))?", t):
        return {"action": "volume", "steps": _steps(m.group(5), m.group(7), -1)}
    if re.fullmatch(r"(mute|unmute|mute (it|the tv|the sound)|unmute (it|the tv|the sound)|silence)", t):
        return {"action": "mute"}
    if re.fullmatch(r"(turn (off )?the tv off|turn off the tv|tv off|turn it all off|good ?night|shut it down|power off)", t) or re.fullmatch(
            r"(?:(?:all ?right|alright|ok|okay|well|so) )?(?:(?:it's |it is )?(?:time (?:to go to|for) (?:bed|sleep)|bed ?time)"
            r"|(?:i'm|we're|i am|we are) (?:going|off) to (?:bed|sleep))(?: now)?", t):
        return {"action": "tv_off"}
    if re.fullmatch(r"(?:turn|switch|power) (?:on (?:the )?(?:tv|television)|(?:the )?(?:tv|television)(?: back)? on)|(?:the )?tv on|wake up the tv", t):
        return {"action": "tv_on"}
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
    if re.search(r"\b(ambiance|ambience|ambient|fireplace)\b", t) and not re.search(r"\b(youtube|trailers?)\b", t):
        return {"action": "ambience", "query": t}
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
    if m := re.fullmatch(r"(?:send|upload)\s+(.+?)(?:\s+(?:to|for)\s+\w+)?", t):
        here = re.fullmatch(r"(?:this|it|that)(?: movie| one)?|the movie", m.group(1))
        return {"action": "send"} if here else {"action": "send", **_title(m.group(1))}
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
