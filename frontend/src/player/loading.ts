import { useSyncExternalStore } from "react";
import type { MediaItem, PlaybackEvent } from "../api/types";
import { isBack } from "../nav/keys";
import { clock } from "../util";

/**
 * The loading screen, from the press that starts a video to its first real frame (James: the
 * last frame of the previous video sat there until the new one started, and looked frozen).
 * It goes up on the key press, before mehd answers, and comes down on mehd's "ready" (mpv's
 * playback-restart), not when the file is merely handed to mpv. A seek or a network stall that
 * holds the picture still for more than half a second puts it up too.
 *
 * Back on it cancels the play; on a failure it says why, with OK back to where he was. Its key
 * handler is registered at load, ahead of every screen's, so a press here never reaches the
 * screen underneath (a second OK would start a second play).
 */

export interface Look {
  kicker: string;
  title: string;
  sub?: string;
  art?: string | null;
}

export type LoadState =
  | { phase: "loading"; look: Look; since: number; id: string | null; n: number }
  | { phase: "stall"; look: Look; why: "seek" | "cache" | "upgrade"; n: number }
  | { phase: "error"; look: Look; message: string; n: number }
  | { phase: "leaving"; look: Look; n: number };

export const STALL_MS = 500; // a seek shorter than this never shows the screen
export const SLOW_MS = 8000; // "Still loading…"
export const GIVE_UP_MS = 45_000; // never spin forever
const FADE_OUT_MS = 300;

let state: LoadState | null = null;
let seq = 0;
const cancelled = new Set<number>();
const subs = new Set<() => void>();
let stallTimer: number | undefined;
let leaveTimer: number | undefined;

function set(s: LoadState | null): void {
  state = s;
  subs.forEach((f) => f());
}

export function loadState(): LoadState | null {
  return state;
}

export function useLoading(): LoadState | null {
  return useSyncExternalStore((f) => {
    subs.add(f);
    return () => subs.delete(f);
  }, () => state);
}

/** What the loading screen shows for an item: its art dimmed, and its name the way the player shows it. */
export function lookOf(item: Pick<MediaItem, "type" | "title" | "subtitle" | "episode_title" | "backdrop" | "still" | "poster" | "source">,
  kicker: string): Look {
  const ep = item.type === "episode";
  return {
    kicker,
    title: (ep ? item.episode_title : null) || item.title,
    sub: ep ? `${item.title} · ${item.subtitle.split("  ")[0]}` : item.subtitle || undefined,
    art: item.backdrop || item.still || item.poster || null,
  };
}

/** The kicker for a press: where it starts. */
export function startKicker(item: Pick<MediaItem, "source" | "view_offset_ms" | "type">, resume: boolean): string {
  if (item.source === "youtube") return "YouTube";
  const at = resume && item.type !== "clip" ? item.view_offset_ms ?? 0 : 0;
  return at > 60_000 ? `Resuming at ${clock(at)}` : "Starting";
}

/** Up at once on a press. The token says, later, whether this play is still the one on screen. */
export function beginLoading(look: Look, id: string | null = null): number {
  window.clearTimeout(stallTimer);
  window.clearTimeout(leaveTimer);
  const n = ++seq;
  set({ phase: "loading", look, since: Date.now(), id, n });
  return n;
}

export function wasCancelled(n: number): boolean {
  return cancelled.has(n);
}

/** The press's request failed: say why (only if this play is still the one loading). */
export function failLoading(n: number, message: string): void {
  if (state?.phase === "loading" && state.n === n) set({ phase: "error", look: state.look, message, n });
}

/** Back, or OK on an error: off the screen. A loading play is marked cancelled for its caller. */
export function dismissLoading(): LoadState | null {
  const was = state;
  window.clearTimeout(stallTimer);
  window.clearTimeout(leaveTimer);
  if (was?.phase === "loading") cancelled.add(was.n);
  set(null);
  return was;
}

function leave(): void {
  window.clearTimeout(stallTimer);
  if (!state || state.phase === "error" || state.phase === "leaving") return;
  const n = state.n;
  set({ phase: "leaving", look: state.look, n });
  window.clearTimeout(leaveTimer);
  leaveTimer = window.setTimeout(() => state?.n === n && state.phase === "leaving" && set(null), FADE_OUT_MS);
}

function errorText(e: string): string {
  return `It didn't open (${e}).`;
}

/** mehd's playback events: the loading screen for plays mehd starts itself (the next episode,
 * the next trailer, a voice request), the real art once mehd knows the item, and the way down. */
export function onPlaybackEvent(e: PlaybackEvent): void {
  if (e.state === "stopping" || e.state === "ended") {
    window.clearTimeout(stallTimer);
    if (e.continuing && e.next) {
      // the next episode (or trailer) starts right after: the last frame of this one never shows
      if (state?.phase !== "loading") {
        const kicker = e.trailer_park ? `Trailer Park · ${e.trailer_park.channel_title}` : e.next.source === "youtube" ? "Up next" : "Next episode";
        beginLoading(lookOf(e.next, kicker), e.next.id);
      }
      return;
    }
    if (!state) return;
    if (state.phase === "stall" || state.phase === "leaving") return set(null);
    // a play ending while another is loading (the one it replaced): not ours
    if (state.phase === "loading" && state.id !== null && state.id === e.id) {
      if (e.error) set({ phase: "error", look: state.look, message: errorText(e.error), n: state.n });
      else set(null); // stopped from somewhere else (voice, the other remote)
    }
    return;
  }
  if (e.state === "ready") {
    window.clearTimeout(stallTimer); // a seek that was over before the screen came up
    if (state && (state.phase === "loading" || state.phase === "stall")) leave();
    return;
  }
  if (e.state === "buffering") {
    if (state && state.phase !== "leaving") return;
    const why = e.why ?? "seek";
    window.clearTimeout(stallTimer);
    stallTimer = window.setTimeout(() => {
      if (state && state.phase !== "leaving") return;
      const kicker = why === "seek" ? `Jumping to ${clock(e.position_ms)}` : why === "upgrade" ? "Switching to the better copy" : "Buffering";
      set({ phase: "stall", look: lookOf(e.item, kicker), why, n: ++seq });
    }, STALL_MS);
    return;
  }
  if (e.loading && (e.state === "loading" || e.state === "started" || e.state === "transcoding")) {
    if (state?.phase === "loading") {
      // mehd knows the item now: its art and name (a press on a show only knew the show)
      const look = lookOf(e.item, state.look.kicker);
      set({ ...state, id: e.id, look: { ...look, art: look.art || state.look.art } });
    } else if (state?.phase !== "error") {
      const resume = e.position_ms > 60_000 && e.item.source !== "youtube";
      beginLoading(lookOf(e.item, resume ? `Resuming at ${clock(e.position_ms)}` : e.item.source === "youtube" ? "YouTube" : "Starting"), e.id);
    }
  }
}

// ---- keys: ahead of every screen ------------------------------------------------------------

const actions = { back: () => undefined as void, ok: () => undefined as void };

/** The overlay's Back (cancel the play, back where he was) and OK (on an error). */
export function setLoadingActions(back: () => void, ok: () => void): void {
  actions.back = back;
  actions.ok = ok;
}

function swallow(e: Event): void {
  e.preventDefault();
  e.stopImmediatePropagation();
}

window.addEventListener("keydown", (e) => {
  // a stall keeps the player's own keys (Back there stops, as always); so does the way down
  if (!state || state.phase === "stall" || state.phase === "leaving") return;
  swallow(e);
  if (e.repeat) return;
  if (isBack(e)) actions.back();
  else if (state.phase === "error" && (e.key === "Enter" || e.key === " ")) actions.ok();
}, true);

window.addEventListener("mouseup", (e) => {
  if (e.button !== 3 || !state || state.phase === "stall" || state.phase === "leaving") return;
  swallow(e);
  actions.back();
}, true);
