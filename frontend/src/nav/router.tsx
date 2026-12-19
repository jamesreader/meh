import { getCurrentFocusKey } from "@noriginmedia/norigin-spatial-navigation";
import { createContext, useCallback, useContext, useMemo, useRef, useState, type ReactNode } from "react";
import type { MediaItem, SearchScope } from "../api/types";

/** Every screen MEH. can show. Tabs (home, library, settings) are roots; the rest stack on top. */
export type Route =
  | { name: "home" }
  | { name: "library"; sectionId: string; title: string; kind: "movie" | "show" }
  | { name: "settings" }
  | { name: "search"; query?: string; scope?: SearchScope } // scope: a screen's own Search, stacked on it
  | { name: "title"; id: string }
  | { name: "franchise"; id: string; title: string }
  | { name: "season"; id: string; showId: string | null; showTitle: string }
  | { name: "person"; id: string; personName: string; photo: string | null }
  | { name: "artwork"; id: string; kind: "poster" | "art"; title: string }
  | { name: "match"; id: string; title: string; year: number | null }
  | { name: "youtube" }
  | { name: "games" }
  | { name: "matchcheck" }
  | { name: "channel"; id: string; title: string }
  | { name: "player" };

interface Entry {
  route: Route;
  /** Focus to restore when the user comes Back to this screen. */
  focus?: string;
  /** Screen-specific state worth keeping across Back (e.g. how many grid pages were loaded). */
  memo?: Record<string, unknown>;
}

interface Nav {
  stack: Entry[];
  top: Entry;
  /** `from`: where focus goes back to on this screen (default: where it is now). */
  push: (route: Route, from?: string) => void;
  pop: () => boolean;
  /** Switch tab: the stack becomes just this root. `focus`: where focus starts on it (a menu item). */
  root: (route: Route, focus?: string) => void;
  remember: (memo: Record<string, unknown>) => void;
  /** The top route's name right now, even before React re-renders. */
  topName: () => Route["name"];
  /** Pop only if `name` is on top: two sources of one Back (a key and a daemon event) pop once. */
  popIf: (name: Route["name"]) => boolean;
}

const NavContext = createContext<Nav | null>(null);

// A reload (after a deploy, or the shell retrying a page that failed) comes back where it was:
// the screens, each one's memo (the search text, how far a grid had loaded) and where focus was.
// Session storage outlives a reload of this page, not a restart of the shell: that starts at Home.
const SAVED = "meh.nav";
const SAVED_FOR_MS = 6 * 3600_000;
let liveStack: Entry[] = [];

function saveStack(stack: Entry[], withFocus = false): void {
  try {
    const top = stack[stack.length - 1];
    const focus = withFocus ? getCurrentFocusKey() : undefined;
    const out = focus ? [...stack.slice(0, -1), { ...top, focus }] : stack;
    sessionStorage.setItem(SAVED, JSON.stringify({ at: Date.now(), stack: out }));
  } catch {
    // storage full or off: a reload starts at Home, as it used to
  }
}

/** The stack the page had before it reloaded, if it's recent. */
function savedStack(): Entry[] | null {
  try {
    const raw = sessionStorage.getItem(SAVED);
    if (!raw) return null;
    const { at, stack } = JSON.parse(raw) as { at: number; stack: Entry[] };
    if (Date.now() - at > SAVED_FOR_MS || !Array.isArray(stack) || !stack.length) return null;
    if (!stack.every((e) => e && typeof e.route?.name === "string")) return null;
    return stack;
  } catch {
    return null;
  }
}

/** Whether this page load picked up where a reload left off (App skips the splash's wait then). */
export const restored = savedStack() !== null;

// focus at the moment the page goes away (a reload): pagehide fires for location.reload() and the
// shell's own reload alike
window.addEventListener("pagehide", () => liveStack.length && saveStack(liveStack, true));

export function NavProvider({ children }: { children: ReactNode }) {
  const [stack, setStack] = useState<Entry[]>(() => savedStack() ?? [{ route: { name: "home" } }]);
  // The stack as of the last change, updated synchronously: a key handler and a daemon event in
  // the same tick both see the pop the first one made.
  const live = useRef(stack);
  liveStack = live.current;
  const set = useCallback((next: Entry[]) => {
    live.current = next;
    liveStack = next;
    saveStack(next);
    setStack(next);
  }, []);

  const push = useCallback((route: Route, from?: string) => {
    const s = live.current;
    const focus = from ?? getCurrentFocusKey();
    set([...s.slice(0, -1), { ...s[s.length - 1], focus }, { route }]);
  }, [set]);

  const pop = useCallback(() => {
    if (live.current.length <= 1) return false;
    set(live.current.slice(0, -1));
    return true;
  }, [set]);

  const topName = useCallback(() => live.current[live.current.length - 1].route.name, []);
  const popIf = useCallback((name: Route["name"]) => topName() === name && pop(), [topName, pop]);

  const root = useCallback((route: Route, focus?: string) => set([{ route, focus }]), [set]);

  const remember = useCallback((memo: Record<string, unknown>) => {
    const s = live.current;
    set([...s.slice(0, -1), { ...s[s.length - 1], memo: { ...s[s.length - 1].memo, ...memo } }]);
  }, [set]);

  const value = useMemo(() => ({ stack, top: stack[stack.length - 1], push, pop, root, remember, topName, popIf }),
    [stack, push, pop, root, remember, topName, popIf]);
  return <NavContext.Provider value={value}>{children}</NavContext.Provider>;
}

export function useNav(): Nav {
  const n = useContext(NavContext);
  if (!n) throw new Error("useNav outside NavProvider");
  return n;
}

/** Plays a YouTube video (App sets it): OK on a video card plays it at once, as YouTube's TV app does. */
export const videoPlayer: { current: ((video: MediaItem) => void) | null } = { current: null };

/** OK on a card: a YouTube video plays; anything else opens its page. */
export function openItem(nav: { push: (r: Route) => void }, item: MediaItem): void {
  if (item.source === "youtube") videoPlayer.current?.(item);
  else nav.push(routeFor(item));
}

/** Where Enter on a card goes: a show's or movie's title page, a season's episode list. */
export function routeFor(item: MediaItem): Route {
  if (item.type === "franchise") return { name: "franchise", id: item.id, title: item.title };
  if (item.source === "reclinarr") return { name: "title", id: item.id }; // a title key: Plex doesn't have it
  if (item.type === "season") {
    return { name: "season", id: item.id, showId: item.parent_id ?? null, showTitle: item.subtitle };
  }
  return { name: "title", id: item.id };
}
