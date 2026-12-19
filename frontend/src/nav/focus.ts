import { doesFocusableExist, getCurrentFocusKey, setFocus } from "@noriginmedia/norigin-spatial-navigation";
import { useEffect, useRef } from "react";
import { useBack } from "./keys";
import { useNav } from "./router";
import { slideIntoView, slideTo } from "./slide";

let instantUntil = 0;

/**
 * Scroll a newly focused node into view: smooth for a move, instant when a screen first lands,
 * and instant while the page is hidden (a kiosk window behind Plex HTPC never runs the animation).
 */
/**
 * The card (or episode) that has focus, if any: the remote's Play key plays it straight away,
 * like Plex's, without opening its page first. Cards set it on focus and clear it on blur.
 */
export const focusedItem: { current: import("../api/types").MediaItem | null; key: string | null } = { current: null, key: null };
export const holdFocusedItem = (item: import("../api/types").MediaItem, key: string) => {
  focusedItem.current = item;
  focusedItem.key = key;
};
/** What the Play key plays on a page with no card in focus (a title page: its title). */
export const pagePlay: { current: (() => void) | null } = { current: null };
export function usePagePlay(play: (() => void) | null): void {
  const ref = useRef(play);
  ref.current = play;
  useEffect(() => {
    const own = () => ref.current?.();
    pagePlay.current = own;
    return () => {
      if (pagePlay.current === own) pagePlay.current = null;
    };
  }, []);
}

/** The focused card's item, only while that card really still has focus (a screen change can skip blur). */
export const itemUnderFocus = () => (focusedItem.key && getCurrentFocusKey() === focusedItem.key ? focusedItem.current : null);

export function scrollToFocus(node: HTMLElement, block: ScrollLogicalPosition = "nearest"): void {
  const instant = performance.now() < instantUntil || document.visibilityState !== "visible";
  slideIntoView(node, block === "center" || block === "start" ? block : "nearest", instant);
}

/**
 * Put focus somewhere sensible once a screen's content is on screen: back where the user left
 * it (coming Back to this screen), else the screen's default. Runs once per screen visit.
 */
/** The main menu's items (top bar tabs, side menu entries). */
export const isMenuKey = (key: string | undefined): boolean => !!key && /^(tab|side):/.test(key);

/** The first tile of the row (or grid) holding the tile `key` (see useTile, ROW_ATTR). */
export function rowStart(key: string): string | null {
  const tile = document.querySelector(`[data-tile="${CSS.escape(key)}"]`);
  return tile?.closest("[data-row]")?.querySelector<HTMLElement>("[data-tile]")?.dataset.tile ?? null;
}

/**
 * Back on a browse screen, like Plex: from deep in a row (or grid), first to the start of it; from
 * a row's start, to the screen's `top` if it has one (Search's keyboard); then up to this screen's
 * menu item (the screen slides back to its top, and `onMenu` runs); from the menu, on to the next
 * handler (App: Home from a library, nothing on Home). Which row a tile is in comes from the page
 * itself (rowStart), so every row on every screen works the same.
 */
export function useBackToMenu(menuKey: string, { top, toTop, onMenu }: { top?: string; toTop?: () => void; onMenu?: () => void } = {}): void {
  useBack(() => {
    const key = getCurrentFocusKey();
    if (!key || isMenuKey(key)) return false;
    const start = rowStart(key);
    if (start && start !== key && doesFocusableExist(start)) {
      setFocus(start);
      toTop?.(); // the whole way up, header and all, not just far enough to show the first title
      return;
    }
    if (start && top && doesFocusableExist(top)) {
      setFocus(top);
      return;
    }
    if (!doesFocusableExist(menuKey)) return false;
    setFocus(menuKey);
    onMenu?.();
    // back on the menu: the screen slides back to its top, hero and first row in view (James)
    for (const el of document.querySelectorAll<HTMLElement>('[data-slide="y"]')) if (el.offsetParent) slideTo(el, 0);
  });
}

export function useInitialFocus(ready: boolean, fallback: string | (() => string)): void {
  const { top } = useNav();
  const done = useRef(false);
  useEffect(() => {
    if (!ready || done.current) return;
    done.current = true;
    // Picked from the main menu: focus stays on the menu (MainNav puts it there), so the next
    // library is one press away. Down goes into the screen.
    if (isMenuKey(top.focus)) return;
    // after this commit's effects, so freshly rendered focusables have registered (not rAF: it
    // stalls while the window is hidden, and a kiosk window can be behind Plex HTPC)
    const want = top.focus;
    setTimeout(() => {
      const there = !!want && doesFocusableExist(want);
      const target = there ? want! : typeof fallback === "function" ? fallback() : fallback;
      instantUntil = performance.now() + 250; // the first focus on a screen jumps, no animation
      setFocus(target);
      if (there || !want) return;
      // what had focus is in a row that's still loading (Back to Search's results, or the page
      // reloaded after a deploy): move there once it shows up, unless a press already moved on
      const until = Date.now() + 5000;
      const wait = () => {
        if (getCurrentFocusKey() !== target) return;
        if (doesFocusableExist(want!)) {
          instantUntil = performance.now() + 250;
          setFocus(want!);
        } else if (Date.now() < until) setTimeout(wait, 100);
      };
      setTimeout(wait, 100);
    }, 0);
  }, [ready, top.focus, fallback]);
}

/**
 * After a screen reloads its data (watch state changed), keep focus where it was; if that button
 * or card is gone (Play from start after finishing, say), move to the screen's default.
 */
export function useKeepFocus(dep: unknown, fallback: string | (() => string)): void {
  const first = useRef(true);
  useEffect(() => {
    if (first.current) {
      first.current = false;
      return;
    }
    setTimeout(() => {
      if (!doesFocusableExist(getCurrentFocusKey())) setFocus(typeof fallback === "function" ? fallback() : fallback);
    }, 0);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [dep]);
}
