import { FocusContext, useFocusable } from "@noriginmedia/norigin-spatial-navigation";
import { useEffect, useState } from "react";
import type { Section } from "../api/types";
import { useNav, type Route } from "../nav/router";

function Tab({ label, active, focusKey, onPress }: { label: string; active: boolean; focusKey: string; onPress: () => void }) {
  const { ref, focused } = useFocusable<HTMLButtonElement>({ focusKey, onEnterPress: onPress });
  return (
    <button ref={ref} type="button" tabIndex={-1} onClick={onPress}
      className={`tab${active ? " active" : ""}${focused ? " focused" : ""}`}>
      {label}
    </button>
  );
}

function Clock() {
  const [now, setNow] = useState(() => new Date());
  useEffect(() => {
    const t = setInterval(() => setNow(new Date()), 10_000);
    return () => clearInterval(t);
  }, []);
  return <div className="clock">{now.toLocaleTimeString([], { hour: "numeric", minute: "2-digit" })}</div>;
}

/** MEH. · Home · Movies · TV Shows · Settings, and the time. Up from the top row lands here. */
export function TopNav({ sections, current }: { sections: Section[]; current: string }) {
  const nav = useNav();
  const { ref, focusKey } = useFocusable<HTMLElement>({ focusKey: "topnav", trackChildren: true, saveLastFocusedChild: false,
    preferredChildFocusKey: `tab:${current}` });
  const tabs: { key: string; label: string; route: Route }[] = [
    { key: "home", label: "Home", route: { name: "home" } },
    ...sections.map((s) => ({ key: `lib-${s.id}`, label: s.title,
      route: { name: "library" as const, sectionId: s.id, title: s.title, kind: s.type } })),
    { key: "settings", label: "Settings", route: { name: "settings" } },
  ];
  return (
    <FocusContext.Provider value={focusKey}>
      <nav ref={ref} className="topnav">
        <div className="logo">MEH.</div>
        <div className="tabs">
          {tabs.map((t) => (
            <Tab key={t.key} label={t.label} active={current === t.key} focusKey={`tab:${t.key}`}
              onPress={() => current !== t.key && nav.root(t.route)} />
          ))}
        </div>
        <Clock />
      </nav>
    </FocusContext.Provider>
  );
}
