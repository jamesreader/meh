import { useEffect, useRef, useState } from "react";
import { useDaemonEvents } from "../api/client";
import type { VoiceGo } from "../api/types";
import { useNav } from "../nav/router";
import { Icon } from "./Icon";
import { startScreensaver } from "./Screensaver";

type Phase = "idle" | "listening" | "thinking" | "done" | "error";
const LINGER_MS = 4000;
const PER_CHAR_MS = 60; // a longer reply stays up longer, to be read from the couch
const MOST_MS = 10000;
const LONG_CHARS = 300; // a movie's story: up as long as it takes to say it (~14 characters a second)
const LONG_PER_CHAR_MS = 75;
const LONG_MOST_MS = 150_000;

/**
 * What voice is doing, over everything (video too): Listening (with the mic's level), then what
 * it heard, then what it did. Follows the command's `go` (a title page, search, home…).
 */
export function VoiceBubble() {
  const nav = useNav();
  const [phase, setPhase] = useState<Phase>("idle");
  const [level, setLevel] = useState(0);
  const [heard, setHeard] = useState<string | null>(null);
  const [reply, setReply] = useState<string | null>(null);
  const [doing, setDoing] = useState<string | null>(null);
  const [since, setSince] = useState(0); // when it started working
  const [now, setNow] = useState(0);
  const hide = useRef<number | undefined>(undefined);

  const go = (g: VoiceGo) => {
    if (g.name === "home") nav.root({ name: "home" });
    else if (g.name === "youtube") nav.root({ name: "youtube" });
    else if (g.name === "back") nav.pop();
    else if (g.name === "title") nav.push({ name: "title", id: g.id });
    else if (g.name === "search") nav.push({ name: "search", query: g.query });
    else if (g.name === "screensaver") startScreensaver();
  };

  useDaemonEvents((e) => {
    if (e.type !== "voice") return;
    window.clearTimeout(hide.current);
    if (e.state === "listening") {
      if (phase !== "listening") {
        setHeard(null);
        setReply(null);
      }
      setPhase("listening");
      setLevel(e.level);
      return;
    }
    if (e.state === "thinking") {
      if (phase !== "thinking") {
        setSince(Date.now());
        setNow(Date.now());
        setDoing(null);
      }
      setPhase("thinking");
      setHeard(e.heard);
      if (e.doing) setDoing(e.doing);
      return;
    }
    setPhase(e.state);
    if (e.heard) setHeard(e.heard);
    setReply(e.reply || null);
    if (e.state === "done" && e.go) go(e.go);
    const n = (e.reply || "").length;
    const linger = n > LONG_CHARS ? Math.min(LONG_MOST_MS, LINGER_MS + n * LONG_PER_CHAR_MS) : Math.min(MOST_MS, LINGER_MS + n * PER_CHAR_MS);
    hide.current = window.setTimeout(() => setPhase("idle"), linger);
  });
  useEffect(() => () => window.clearTimeout(hide.current), []);
  useEffect(() => { // the seconds counter while it works
    if (phase !== "thinking") return;
    const t = window.setInterval(() => setNow(Date.now()), 1000);
    return () => window.clearInterval(t);
  }, [phase]);

  if (phase === "idle") return null;
  const bars = [0.5, 0.8, 1, 0.8, 0.5].map((w) => Math.max(0.12, Math.min(1, level * w * 1.6)));
  const secs = Math.floor((now - since) / 1000);
  return (
    <div className={`voice voice-${phase}`} role="status" aria-live="polite">
      <div className={`voice-mic${phase === "thinking" ? " voice-working" : ""}`}>
        {phase === "listening" ? (
          <div className="voice-bars">{bars.map((h, i) => <span key={i} style={{ transform: `scaleY(${h})` }} />)}</div>
        ) : (
          <Icon name="mic" />
        )}
      </div>
      <div className="voice-text">
        {phase === "listening" && <div className="voice-heard">Listening…</div>}
        {phase !== "listening" && heard && <div className="voice-heard">“{heard}”</div>}
        {phase === "thinking" && !heard && <div className="voice-heard">One sec…</div>}
        {phase === "thinking" && (
          <div className="voice-doing">
            <span>{doing ?? "Thinking…"}</span>
            {secs >= 3 && <span className="voice-secs">{secs}s</span>}
          </div>
        )}
        {(phase === "done" || phase === "error") && reply && <div className="voice-reply">{reply}</div>}
      </div>
    </div>
  );
}
