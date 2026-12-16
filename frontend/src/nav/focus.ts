import { doesFocusableExist, getCurrentFocusKey, setFocus } from "@noriginmedia/norigin-spatial-navigation";
import { useEffect, useRef } from "react";
import { useNav } from "./router";

let instantUntil = 0;

/**
 * Scroll a newly focused node into view: smooth for a move, instant when a screen first lands,
 * and instant while the page is hidden (a kiosk window behind Plex HTPC never runs the animation).
 */
export function scrollToFocus(node: HTMLElement, block: ScrollLogicalPosition = "nearest"): void {
  const instant = performance.now() < instantUntil || document.visibilityState !== "visible";
  node.scrollIntoView({ behavior: instant ? "instant" : "smooth", block, inline: "nearest" });
}

/**
 * Put focus somewhere sensible once a screen's content is on screen: back where the user left
 * it (coming Back to this screen), else the screen's default. Runs once per screen visit.
 */
/** The main menu's items (top bar tabs, side menu entries). */
export const isMenuKey = (key: string | undefined): boolean => !!key && /^(tab|side):/.test(key);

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
    setTimeout(() => {
      const target = top.focus && doesFocusableExist(top.focus) ? top.focus : typeof fallback === "function" ? fallback() : fallback;
      instantUntil = performance.now() + 250; // the first focus on a screen jumps, no animation
      setFocus(target);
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
