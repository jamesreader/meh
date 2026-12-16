import { FocusContext, doesFocusableExist, setFocus, useFocusable } from "@noriginmedia/norigin-spatial-navigation";
import { createContext, useContext, useEffect, useState } from "react";
import type { Section } from "../api/types";
import { isMenuKey } from "../nav/focus";
import { useNav, type Route } from "../nav/router";
import { Icon, type IconName } from "./Icon";

/** Which main menu the browse screens show: Plex's left-hand menu, or a bar of tabs across the top. */
export type MenuStyle = "side" | "top";
export const MenuContext = createContext<MenuStyle>("top");

interface Dest {
  key: string;
  label: string;
  icon: IconName;
  route: Route;
}

/** The focus key of a destination's item in the main menu, for the style in use. */
export const menuItemKey = (style: MenuStyle, dest: string): string => `${style === "top" ? "tab" : "side"}:${dest}`;

function destinations(sections: Section[]): Dest[] {
  return [
    { key: "home", label: "Home", icon: "home", route: { name: "home" } },
    ...sections.map((s): Dest => ({
      key: `lib-${s.id}`, label: s.title, icon: s.type === "show" ? "show" : "film",
      route: { name: "library", sectionId: s.id, title: s.title, kind: s.type },
    })),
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
export function MainNav(props: { sections: Section[]; current: string }) {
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

function Tab({ label, active, focusKey, onPress }: { label: string; active: boolean; focusKey: string; onPress: () => void }) {
  const { ref, focused } = useFocusable<HTMLButtonElement>({ focusKey, onEnterPress: onPress });
  return (
    <button ref={ref} type="button" tabIndex={-1} onClick={onPress}
      className={`tab${active ? " active" : ""}${focused ? " focused" : ""}`}>
      {label}
    </button>
  );
}

/** MEH. · Home · Movies · TV Shows · Settings, and the time. Up from the top row lands here. */
function TopNav({ sections, current }: { sections: Section[]; current: string }) {
  const nav = useNav();
  const { ref, focusKey } = useFocusable<HTMLElement>({ focusKey: "topnav", trackChildren: true, saveLastFocusedChild: false,
    preferredChildFocusKey: `tab:${current}` });
  return (
    <FocusContext.Provider value={focusKey}>
      <nav ref={ref} className="topnav">
        <div className="logo">MEH.</div>
        <div className="tabs">
          {destinations(sections).map((t) => (
            <Tab key={t.key} label={t.label} active={current === t.key} focusKey={`tab:${t.key}`}
              onPress={() => current !== t.key && nav.root(t.route, `tab:${t.key}`)} />
          ))}
        </div>
        <Clock />
      </nav>
    </FocusContext.Provider>
  );
}

function SideItem({ dest, active, focusKey, onPress }: { dest: Dest; active: boolean; focusKey: string; onPress: () => void }) {
  const { ref, focused } = useFocusable<HTMLButtonElement>({ focusKey, onEnterPress: onPress });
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
  const dests = destinations(sections);
  const settings = dests.pop()!;
  const item = (d: Dest) => (
    <SideItem key={d.key} dest={d} active={current === d.key} focusKey={`side:${d.key}`}
      onPress={() => current !== d.key && nav.root(d.route, `side:${d.key}`)} />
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
