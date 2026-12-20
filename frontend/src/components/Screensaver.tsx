import { useEffect, useRef, useState, type CSSProperties } from "react";
import { api, useDaemonEvents } from "../api/client";
import type { Slide } from "../api/types";
import { useTaglines } from "../copy";
import { lastInput, onWake, setSaverUp, touch } from "../nav/idle";
import { useNav } from "../nav/router";
import { Clock } from "./MainNav";

const CHECK_MS = 5_000;
const SLIDE_MS = 14_000; // each backdrop, from the start of its fade to the start of the next
const FADE_MS = 2_500;
const FADE_IN_MS = 1_500; // the whole screensaver, over the page (matches .ss in styles.css)
const TAGLINE_EVERY = 4; // with Taglines on, one slide in four says something

const SAVER_TAGLINES = [
  "Still here. Still fine.",
  "Resting our eyes.",
  "Any button. No pressure.",
  "Doing nothing, beautifully.",
  "Waiting, as one does.",
  "Screensaving. It's harder than it looks.",
];

/** Settings → Preview now, and "start the screensaver" by voice. */
const starters = new Set<() => void>();
export function startScreensaver(): void {
  starters.forEach((f) => f());
}

type PlayState = { state: "none" | "playing" | "paused"; since: number };

/**
 * Backdrops from the library after a while with no key pressed on any screen, or with a video
 * paused that long (Plex's way); never while something plays. The first press only wakes it (with
 * `opens`, OK opens the title on screen instead). Under it, everything stays as it was: the same
 * focus, a paused film still paused at the same spot.
 */
export function Screensaver({ enabled, minutes, ready, opens = false }: { enabled: boolean; minutes: number; ready: boolean; opens?: boolean }) {
  const nav = useNav();
  const [on, setOn] = useState(false);
  const play = useRef<PlayState>({ state: "none", since: Date.now() });
  const current = useRef<Slide | null>(null);

  useEffect(() => {
    api.playing().then((r) => {
      if (r.playing) play.current = { state: r.playing.paused ? "paused" : "playing", since: Date.now() };
    }, () => undefined);
  }, []);

  useEffect(() => {
    const start = () => setOn(true);
    starters.add(start);
    return () => {
      starters.delete(start);
    };
  }, []);

  // Idle for long enough: counted from the last press, or from when playback last changed (a film
  // that ends after two hours untouched doesn't drop straight into the screensaver).
  useEffect(() => {
    if (!enabled || !ready || on) return;
    const t = setInterval(() => {
      const p = play.current;
      if (p.state === "playing") return;
      if (Date.now() - Math.max(lastInput(), p.since) >= minutes * 60_000) setOn(true);
    }, CHECK_MS);
    return () => clearInterval(t);
  }, [enabled, ready, on, minutes]);

  // Up: the next press wakes it. With `opens`, OK opens the title on screen.
  useEffect(() => {
    setSaverUp(on); // mehd: a deploy may go ahead now
    if (!on) return;
    onWake((key) => {
      setOn(false);
      const s = current.current;
      if (opens && key === "Enter" && s) nav.push({ name: "title", id: s.id });
    });
    // once it has faded in, the page under it stops being drawn (light on the GPU)
    const t = window.setTimeout(() => document.documentElement.classList.add("ss-up"), FADE_IN_MS + 200);
    return () => {
      onWake(null);
      window.clearTimeout(t);
      document.documentElement.classList.remove("ss-up");
    };
  }, [on, nav, opens]);

  useDaemonEvents((e) => {
    if (e.type === "playback") {
      const state = e.state === "paused" ? "paused" : e.state === "stopping" || e.state === "ended" ? "none" : "playing";
      if (state !== play.current.state) play.current = { state, since: Date.now() };
      if (state === "playing") setOn(false); // something started (voice, a phone): it shows
    }
    if (e.type === "voice" || e.type === "ui") {
      touch();
      if (e.type === "ui" || e.state === "listening" || e.state === "thinking") setOn(false);
    }
  });

  if (!on) return null;
  return <SaverView onSlide={(s) => (current.current = s)} />;
}

interface Shown {
  n: number;
  slide: Slide;
  motion: CSSProperties;
  tagline: string | null;
}

const rand = (a: number, b: number) => a + Math.random() * (b - a);

/** A slow push in or pull out toward a random side: transform only, so the GPU does it. */
function motion(): CSSProperties {
  const x = `${rand(-2.5, 2.5).toFixed(2)}%`;
  const y = `${rand(-1.8, 1.8).toFixed(2)}%`;
  const zoomIn = Math.random() < 0.6;
  return {
    "--s0": zoomIn ? 1.04 : 1.12, "--s1": zoomIn ? 1.12 : 1.04,
    "--x0": zoomIn ? "0%" : x, "--y0": zoomIn ? "0%" : y,
    "--x1": zoomIn ? x : "0%", "--y1": zoomIn ? y : "0%",
    animationDuration: `${FADE_MS}ms, ${SLIDE_MS + FADE_MS + 1500}ms`,
  } as CSSProperties;
}

/** Where the words sit: a little off their corner, a different little each time, against burn-in. */
const drift = () => ({ transform: `translate(${rand(0, 3).toFixed(2)}rem, ${-rand(0, 2.2).toFixed(2)}rem)` });

/** Loads the picture all the way (decoded) before it's put on screen, so the fade never stutters. */
async function ready(url: string): Promise<boolean> {
  const img = new Image();
  img.src = url;
  try {
    await img.decode();
    return true;
  } catch {
    return false;
  }
}

function SaverView({ onSlide }: { onSlide: (s: Slide | null) => void }) {
  const taglines = useTaglines();
  const [shown, setShown] = useState<Shown[]>([]);
  const [where, setWhere] = useState(drift);
  const [clockAt, setClockAt] = useState(drift);
  const [empty, setEmpty] = useState(false); // no pictures at all: the clock, the logo and maybe a line
  const [lone, setLone] = useState<string | null>(null);

  useEffect(() => {
    let alive = true;
    let timer = 0;
    let pool: Slide[] = [];
    let i = 0;
    let n = 0;
    const next = async (): Promise<Slide | null> => {
      for (let tries = 0; tries < 8; tries++) {
        if (i >= pool.length) {
          pool = await api.screensaver().then((r) => r.slides, () => []);
          i = 0;
          if (!pool.length) return null;
        }
        const s = pool[i++];
        if (await ready(s.backdrop)) return s;
      }
      return null;
    };
    const step = async () => {
      const s = await next();
      if (!alive) return;
      n++;
      const line = taglines && n % TAGLINE_EVERY === 2 ? SAVER_TAGLINES[Math.floor(Math.random() * SAVER_TAGLINES.length)] : null;
      if (s) {
        setShown((xs) => [...xs.slice(-1), { n, slide: s, motion: motion(), tagline: line }]);
        setEmpty(false);
      } else {
        setEmpty(true);
        setLone(taglines ? line ?? SAVER_TAGLINES[0] : null);
      }
      onSlide(s);
      setWhere(drift());
      if (n % 3 === 0) setClockAt(drift());
      timer = window.setTimeout(() => void step(), SLIDE_MS);
    };
    void step();
    return () => {
      alive = false;
      window.clearTimeout(timer);
    };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  const top = shown[shown.length - 1];
  return (
    <div className="ss" aria-hidden>
      {shown.map((x) => (
        <img key={x.n} className="ss-img" src={x.slide.backdrop} alt="" style={x.motion} />
      ))}
      <div className="ss-scrim" />
      <div className="ss-clock" style={clockAt}><Clock className="ss-time" /></div>
      <div className="ss-info" style={where}>
        {top ? (
          <div key={top.n} className="ss-words">
            <div className="ss-title">{top.slide.title}{top.slide.year ? <span className="ss-year">{top.slide.year}</span> : null}</div>
            {top.tagline && <div className="ss-tagline">{top.tagline}</div>}
          </div>
        ) : empty ? (
          <div className="ss-words">
            <div className="logo">MEH.</div>
            {lone && <div className="ss-tagline">{lone}</div>}
          </div>
        ) : null}
      </div>
    </div>
  );
}
