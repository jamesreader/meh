import { FocusContext, doesFocusableExist, setFocus, useFocusable } from "@noriginmedia/norigin-spatial-navigation";
import { createContext, useContext, useEffect, useRef, useState } from "react";
import type { Section } from "../api/types";
import { isMenuKey } from "../nav/focus";
import { useNav, type Route } from "../nav/router";
import { Icon, type IconName } from "./Icon";

/** Which main menu the browse screens show: Plex's left-hand menu, or a bar of tabs across the top. */
export type MenuStyle = "side" | "top";
export const MenuContext = createContext<MenuStyle>("top");
/** Games in the menu (Steam is on the box): what pressing it does, or null for no Games. */
export const GamesContext = createContext<(() => void) | null>(null);

interface Dest {
  key: string;
  label: string;
  icon: IconName;
  route: Route;
  /** Not a screen: pressing it does this (Games hands the TV to Steam). */
  action?: () => void;
}

/** The focus key of a destination's item in the main menu, for the style in use. */
export const menuItemKey = (style: MenuStyle, dest: string): string => `${style === "top" ? "tab" : "side"}:${dest}`;

/** OK on the menu item of the screen you're already on (a library scrolls back to the top). */
const RESELECT = "meh:reselect";
function reselect(dest: string): void {
  window.dispatchEvent(new CustomEvent(RESELECT, { detail: dest }));
}
export function useReselect(dest: string, handler: () => void): void {
  const ref = useRef(handler);
  ref.current = handler;
  useEffect(() => {
    const on = (e: Event) => (e as CustomEvent<string>).detail === dest && ref.current();
    window.addEventListener(RESELECT, on);
    return () => window.removeEventListener(RESELECT, on);
  }, [dest]);
}

function destinations(sections: Section[], games: (() => void) | null): Dest[] {
  return [
    { key: "home", label: "Home", icon: "home", route: { name: "home" } },
    ...sections.map((s): Dest => ({
      key: `lib-${s.id}`, label: s.title, icon: s.type === "show" ? "show" : "film",
      route: { name: "library", sectionId: s.id, title: s.title, kind: s.type },
    })),
    { key: "youtube", label: "YouTube", icon: "youtube", route: { name: "youtube" } },
    ...(games ? [{ key: "games", label: "Games", icon: "gamepad" as IconName, route: { name: "home" } as Route, action: games }] : []),
    { key: "search", label: "Search", icon: "search", route: { name: "search" } },
    { key: "settings", label: "Settings", icon: "gear", route: { name: "settings" } },
  ];
}

export function Clock({ className = "clock" }: { className?: string }) {
  const [now, setNow] = useState(() => new Date());
  useEffect(() => {
    const t = setInterval(() => setNow(new Date()), 10_000);
    return () => clearInterval(t);
  }, []);
  return <div className={className}>{now.toLocaleTimeString([], { hour: "numeric", minute: "2-digit" })}</div>;
}

/** The main menu for a browse screen (Home, a library, Settings), in the style picked in Settings. */
export function MainNav(props: { sections: Section[]; current: string; rightOf?: string; below?: string }) {
  const { top } = useNav();
  // OK on a menu item opens that screen with focus still on the item (James: switching libraries
  // shouldn't mean climbing back out of a grid first).
  useEffect(() => {
    const key = top.focus;
    if (!isMenuKey(key)) return;
    const t = setTimeout(() => doesFocusableExist(key!) && setFocus(key!), 0);
    return () => clearTimeout(t);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);
  return useContext(MenuContext) === "top" ? <TopNav {...props} /> : <SideNav {...props} />;
}

// The menu is the edge of the screen: nothing is above the top bar or left of the side menu, so
// those presses stop here instead of letting geometry find something (James: Up from a tab wandered).
const notUp = (direction: string) => direction !== "up";
const notLeft = (direction: string) => direction !== "left";

function Tab({ label, icon, active, focusKey, onPress, onArrowPress = notUp }: {
  label: string;
  icon?: IconName; // an icon-only tab (Search, Settings): the label opens out only while focused
  active: boolean;
  focusKey: string;
  onPress: () => void;
  onArrowPress?: (direction: string) => boolean;
}) {
  const { ref, focused } = useFocusable<HTMLButtonElement>({ focusKey, onEnterPress: onPress, onArrowPress });
  return (
    <button ref={ref} type="button" tabIndex={-1} onClick={onPress} aria-label={label}
      className={`tab${icon ? " tab-iconic" : ""}${active ? " active" : ""}${focused ? " focused" : ""}`}>
      {icon ? <><Icon name={icon} className="tab-icon" /><span className="tab-label"><span>{label}</span></span></> : label}
    </button>
  );
}

/** Search and Settings sit at the right of the top bar as icons, like Plex. */
const ICON_TABS = new Set(["search", "settings"]);

/** MEH. · Home · Movies · TV Shows · Settings, and the time. Up from the top row lands here. */
function TopNav({ sections, current, rightOf, below }: {
  sections: Section[];
  current: string;
  rightOf?: string;
  below?: string;
}) {
  const nav = useNav();
  const dests = destinations(sections, useContext(GamesContext));
  // Down: straight into the screen (`below`), not whatever geometry finds while it's still
  // scrolling. Right from the last tab: the screen's own controls row (a library's Sort/Group).
  const arrow = (last: boolean) => (d: string) => {
    const to = d === "down" ? below : d === "right" && last ? rightOf : undefined;
    if (to && doesFocusableExist(to)) {
      setFocus(to);
      return false;
    }
    return notUp(d);
  };
  const { ref, focusKey } = useFocusable<HTMLElement>({ focusKey: "topnav", trackChildren: true, saveLastFocusedChild: false,
    preferredChildFocusKey: `tab:${current}` });
  return (
    <FocusContext.Provider value={focusKey}>
      <nav ref={ref} className="topnav">
        <div className="logo">MEH.</div>
        <div className="tabs">
          {dests.map((t, i) => (
            <Tab key={t.key} label={t.label} icon={ICON_TABS.has(t.key) ? t.icon : undefined} active={current === t.key}
              focusKey={`tab:${t.key}`} onArrowPress={arrow(i === dests.length - 1)}
              onPress={() => (t.action ? t.action() : current === t.key ? reselect(t.key) : nav.root(t.route, `tab:${t.key}`))} />
          ))}
        </div>
        <Clock />
      </nav>
    </FocusContext.Provider>
  );
}

function SideItem({ dest, active, focusKey, onPress }: { dest: Dest; active: boolean; focusKey: string; onPress: () => void }) {
  const { ref, focused } = useFocusable<HTMLButtonElement>({ focusKey, onEnterPress: onPress, onArrowPress: notLeft });
  return (
    <button ref={ref} type="button" tabIndex={-1} onClick={onPress} aria-label={dest.label}
      className={`side-item${active ? " active" : ""}${focused ? " focused" : ""}`}>
      <Icon name={dest.icon} className="side-icon" />
      <span className="side-label">{dest.label}</span>
    </button>
  );
}

/**
 * Plex's left-hand menu: a rail of icons that opens over the screen, labels and all, while it has
 * focus. Left from the first column reaches it, Right goes back to where you were.
 */
function SideNav({ sections, current }: { sections: Section[]; current: string }) {
  const nav = useNav();
  const { ref, focusKey, hasFocusedChild } = useFocusable<HTMLElement>({ focusKey: "sidenav", trackChildren: true,
    saveLastFocusedChild: false, preferredChildFocusKey: `side:${current}` });
  const dests = destinations(sections, useContext(GamesContext));
  const settings = dests.pop()!;
  const item = (d: Dest) => (
    <SideItem key={d.key} dest={d} active={current === d.key} focusKey={`side:${d.key}`}
      onPress={() => (d.action ? d.action() : current === d.key ? reselect(d.key) : nav.root(d.route, `side:${d.key}`))} />
  );
  return (
    <FocusContext.Provider value={focusKey}>
      <nav ref={ref} className={`sidenav${hasFocusedChild ? " open" : ""}`}>
        <div className="logo side-logo">MEH.</div>
        <div className="side-items">{dests.map(item)}</div>
        <div className="side-items side-bottom">{item(settings)}</div>
      </nav>
      <Clock className="clock clock-corner" />
    </FocusContext.Provider>
  );
}
