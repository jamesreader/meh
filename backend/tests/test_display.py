from mehd.display import RefreshMatcher, parse_xrandr, pick_rate

# lilfucker's Hisense, from `xrandr --query`
XRANDR = """Screen 0: minimum 320 x 200, current 3840 x 2160, maximum 16384 x 16384
HDMI-A-0 connected primary 3840x2160+0+0 (normal left inverted right x axis y axis) 800mm x 450mm
   3840x2160     60.00*+  59.94    30.00    24.00    29.97    23.98
   4096x2160     60.00    59.94    30.00    24.00    29.97    23.98
   1920x1080     60.00    59.94    30.00    24.00    29.97    23.98
   1280x720      60.00    30.00    59.94    29.97    24.00    23.98
HDMI-A-1 disconnected (normal left inverted right x axis y axis)
DisplayPort-0 disconnected (normal left inverted right x axis y axis)
"""
RATES = (60.0, 59.94, 30.0, 24.0, 29.97, 23.98)


def xrandr_at(rate: str) -> str:
    """XRANDR with the TV at `rate`, the way xrandr writes it: "*" current, "+" preferred, and a
    space where a mark isn't ("60.00 +" when the TV is at 23.98)."""
    line = "   3840x2160   " + "".join(f"{r:6.2f}" + ("*" if f"{r:.2f}" == rate else " ") + ("+" if r == 60.0 else " ")
                                       for r in RATES)
    return "\n".join(line if ln.startswith("   3840x2160") else ln for ln in XRANDR.splitlines())


def test_parse_the_current_mode():
    m = parse_xrandr(XRANDR)
    assert m and m.output == "HDMI-A-0" and m.size == "3840x2160" and m.rate == 60.0 and m.rates == RATES


def test_pick_rate_tells_film_from_24_and_prefers_the_higher_multiple():
    assert pick_rate(23.976, RATES) == 23.98
    assert pick_rate(24.0, RATES) == 24.0
    assert pick_rate(29.97, RATES) == 59.94  # 59.94 over 29.97: same cadence, smoother UI
    assert pick_rate(30.0, RATES) == 60.0
    assert pick_rate(59.94, RATES) == 59.94
    assert pick_rate(25.0, RATES) is None  # no 50 Hz on this TV: stay put
    assert pick_rate(0, RATES) is None


async def test_matcher_switches_and_restores():
    state = {"text": XRANDR}
    runs: list[list[str]] = []

    async def run(args):
        runs.append(args)
        if args[0] == "--output":
            state["text"] = xrandr_at(args[-1])
        return state["text"]

    m = RefreshMatcher(run, settle_s=0)
    assert await m.match(23.976) == 23.98
    assert runs[-1] == ["--output", "HDMI-A-0", "--mode", "3840x2160", "--rate", "23.98"]
    assert (await m.current()).rate == 23.98
    assert await m.match(23.976) is None  # already there: no second re-sync for the next episode
    assert await m.restore() is True
    assert runs[-1][-1] == "60.00"
    assert await m.restore() is False  # nothing to go back to
    assert await m.match(25.0) is None and m.original is None


async def test_a_crash_mid_film_puts_the_screen_back_on_the_next_start():
    state = {"text": XRANDR}
    saved = {}

    async def run(args):
        if args[0] == "--output":
            state["text"] = xrandr_at(args[-1])
        return state["text"]

    first = RefreshMatcher(run, settle_s=0, save=lambda m: saved.update(m=m), load=lambda: saved.get("m"))
    assert await first.match(23.976) == 23.98
    assert saved["m"] == {"output": "HDMI-A-0", "size": "3840x2160", "rate": 60.0}
    # mehd dies here; the next one starts
    second = RefreshMatcher(run, settle_s=0, save=lambda m: saved.update(m=m), load=lambda: saved.get("m"))
    assert await second.recover() is True
    assert (await second.current()).rate == 60.0 and saved["m"] is None
    assert await second.recover() is False  # nothing left to put back


def test_parse_with_the_tv_at_a_film_rate():
    """lilfucker 2026-12-16: "60.00 +" (two words) broke parsing, so the TV stayed at 23.98 Hz."""
    m = parse_xrandr(xrandr_at("23.98"))
    assert m and m.rate == 23.98 and m.preferred == 60.0 and m.rates == RATES
    assert parse_xrandr(XRANDR).preferred == 60.0


async def test_reset_puts_a_stuck_tv_back_to_its_own_rate():
    """Steam's games want 60 Hz: back from a film's rate even with nothing remembered to go back to."""
    state = {"text": xrandr_at("23.98")}
    runs: list[list[str]] = []

    async def run(args):
        runs.append(args)
        if args[0] == "--output":
            state["text"] = xrandr_at(args[-1])
        return state["text"]

    m = RefreshMatcher(run, settle_s=0)
    assert await m.reset() is True and runs[-1][-2:] == ["--rate", "60.00"]
    assert await m.reset() is False  # already there
    assert await m.match(23.976) == 23.98
    assert await m.reset() is True and (await m.current()).rate == 60.0 and m.original is None
