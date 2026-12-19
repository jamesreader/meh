import { useEffect, useRef } from "react";
import { api, useDaemonEvents } from "../api/client";
import { type Route, useNav } from "./router";

/** Y on a controller ("/" from mehd/pad.py), or a remote's own Search key. */
const SEARCH_KEYS = new Set(["/", "BrowserSearch"]);
/** Linux's KEY_SEARCH: the W3 voice remote's mic button sends it (2026-12-19). */
const KEY_SEARCH = 217;

/**
 * Where Search goes from this screen (James, 2026-12-19: Y opens "the current screen's Search").
 * A screen with its own Search opens that one, scoped like its Search button. Home and Settings
 * open the menu's Search; any other screen stacks Search for everything on itself, so Back
 * comes back. None on Search itself or over a video.
 */
export function searchFrom(r: Route): { route: Route; push: boolean } | null {
  switch (r.name) {
    case "library":
      return { route: { name: "search", scope: { kind: "section", id: r.sectionId, title: r.title, type: r.kind } }, push: true };
    case "youtube":
    case "channel":
      return { route: { name: "search", scope: { kind: "youtube" } }, push: true };
    case "games":
      return { route: { name: "search", scope: { kind: "games" } }, push: true };
    case "home":
    case "settings":
      return { route: { name: "search" }, push: false };
    case "search":
    case "player":
      return null;
    default:
      return { route: { name: "search" }, push: true };
  }
}

/** The search key, anywhere: the screen's own Search. */
export function useSearchKey(): void {
  const nav = useNav();
  const ref = useRef(nav);
  ref.current = nav;
  // The remote's Search key is its mic when it's the talk button: then it talks (mehd hears it), and
  // doesn't also open Search (James, 2026-12-19: "on the home screen the button instant opens the
  // search screen")
  const talks = useRef(false);
  useEffect(() => {
    api.voice().then((v) => { talks.current = v.talk.key === KEY_SEARCH; }, () => undefined);
  }, []);
  useDaemonEvents((e) => {
    if (e.type === "talk-learn" && e.key != null) talks.current = e.key === KEY_SEARCH;
  });
  useEffect(() => {
    const on = (e: KeyboardEvent) => {
      if (!SEARCH_KEYS.has(e.key) || e.ctrlKey || e.altKey || e.metaKey) return;
      if (e.key === "BrowserSearch" && talks.current) return;
      e.preventDefault();
      if (e.repeat) return;
      const n = ref.current;
      const to = searchFrom(n.top.route);
      if (!to) return;
      if (to.push) n.push(to.route);
      else n.root(to.route);
    };
    window.addEventListener("keydown", on);
    return () => window.removeEventListener("keydown", on);
  }, []);
}
