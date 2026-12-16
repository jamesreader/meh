import { useEffect, useMemo, useState } from "react";
import { api, useDaemonEvents } from "../api/client";
import { useNav } from "../nav/router";
import { GIVE_UP_MS, SLOW_MS, dismissLoading, failLoading, onPlaybackEvent, setLoadingActions, useLoading } from "../player/loading";

const SLOW_TAGLINES = [
  "Still loading. It's a big one.",
  "Still loading. The pixels are taking the scenic route.",
  "Still loading. We're as surprised as you are.",
  "Still loading. Good things, waiting, all that.",
];

/**
 * Over everything while a video gets going: its art dimmed, its name, and a spinner, until its
 * first real frame (player/loading.ts says when). Back cancels; a failure says why, with OK.
 */
export function LoadingOverlay({ taglines }: { taglines: boolean }) {
  const nav = useNav();
  const s = useLoading();
  useDaemonEvents((e) => {
    if (e.type === "playback") onPlaybackEvent(e);
  });

  useEffect(() => {
    setLoadingActions(
      () => {
        const was = dismissLoading();
        if (was?.phase === "loading") api.player("stop").catch(() => undefined);
        nav.popIf("player"); // back where it started from
      },
      () => {
        dismissLoading();
        nav.popIf("player");
      },
    );
  }, [nav]);

  // "Still loading…" past SLOW_MS, and an error rather than a spinner forever
  const [, tick] = useState(0);
  const loadingN = s?.phase === "loading" ? s.n : null;
  const since = s?.phase === "loading" ? s.since : 0;
  useEffect(() => {
    if (loadingN === null) return;
    const left = since + SLOW_MS - Date.now();
    const slow = left > 0 ? window.setTimeout(() => tick((x) => x + 1), left) : undefined;
    const quit = window.setTimeout(() => {
      failLoading(loadingN, "It isn't starting. Gave up after 45 seconds.");
      api.player("stop").catch(() => undefined);
    }, Math.max(0, since + GIVE_UP_MS - Date.now()));
    return () => {
      window.clearTimeout(slow);
      window.clearTimeout(quit);
    };
  }, [loadingN, since]);
  const slowLine = useMemo(() => SLOW_TAGLINES[Math.floor(Math.random() * SLOW_TAGLINES.length)], [loadingN]); // eslint-disable-line react-hooks/exhaustive-deps

  if (!s) return null;
  const { look } = s;
  const slow = s.phase === "loading" && Date.now() - s.since >= SLOW_MS;
  const line = s.phase === "error" ? s.message : slow ? (taglines ? slowLine : "Still loading…") : "Loading…";
  return (
    <div className={`ld ld-${s.phase}`} role="status" aria-live="polite">
      {look.art && <div className="ld-art" style={{ backgroundImage: `url("${look.art}")` }} />}
      <div className="ld-scrim" />
      <div className="ld-body">
        <div className="ld-kicker">{s.phase === "error" ? "Couldn't play" : look.kicker}</div>
        <h1 className="ld-title">{look.title}</h1>
        {look.sub && <div className="ld-sub">{look.sub}</div>}
        <div className="ld-status">
          {s.phase !== "error" && <div className="ld-spinner" aria-hidden="true" />}
          <span className="ld-line">{line}</span>
        </div>
        {s.phase === "error" && <div className="ld-ok"><span className="btn btn-primary focused">OK</span></div>}
        {s.phase === "loading" && <div className="ld-hint">Back to cancel</div>}
      </div>
    </div>
  );
}
