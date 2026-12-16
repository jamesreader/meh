import { getCurrentFocusKey } from "@noriginmedia/norigin-spatial-navigation";
import { createContext, useCallback, useContext, useMemo, useRef, useState, type ReactNode } from "react";
import type { MediaItem } from "../api/types";

/** Every screen MEH. can show. Tabs (home, library, settings) are roots; the rest stack on top. */
export type Route =
  | { name: "home" }
  | { name: "library"; sectionId: string; title: string; kind: "movie" | "show" }
  | { name: "settings" }
  | { name: "title"; id: string }
  | { name: "season"; id: string; showId: string | null; showTitle: string }
  | { name: "person"; id: string; personName: string; photo: string | null }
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
  push: (route: Route) => void;
  pop: () => boolean;
  /** Switch tab: the stack becomes just this root. */
  root: (route: Route) => void;
  remember: (memo: Record<string, unknown>) => void;
}

const NavContext = createContext<Nav | null>(null);

export function NavProvider({ children }: { children: ReactNode }) {
  const [stack, setStack] = useState<Entry[]>([{ route: { name: "home" } }]);
  const depth = useRef(1);
  depth.current = stack.length;

  const push = useCallback((route: Route) => {
    const focus = getCurrentFocusKey();
    setStack((s) => [...s.slice(0, -1), { ...s[s.length - 1], focus }, { route }]);
  }, []);

  const pop = useCallback(() => {
    if (depth.current <= 1) return false;
    depth.current -= 1;
    setStack((s) => (s.length <= 1 ? s : s.slice(0, -1)));
    return true;
  }, []);

  const root = useCallback((route: Route) => setStack([{ route }]), []);

  const remember = useCallback((memo: Record<string, unknown>) => {
    setStack((s) => [...s.slice(0, -1), { ...s[s.length - 1], memo: { ...s[s.length - 1].memo, ...memo } }]);
  }, []);

  const value = useMemo(() => ({ stack, top: stack[stack.length - 1], push, pop, root, remember }), [stack, push, pop, root, remember]);
  return <NavContext.Provider value={value}>{children}</NavContext.Provider>;
}

export function useNav(): Nav {
  const n = useContext(NavContext);
  if (!n) throw new Error("useNav outside NavProvider");
  return n;
}

/** Where Enter on a card goes: a show's or movie's title page, a season's episode list. */
export function routeFor(item: MediaItem): Route {
  if (item.type === "season") {
    return { name: "season", id: item.id, showId: item.parent_id ?? null, showTitle: item.subtitle };
  }
  return { name: "title", id: item.id };
}
