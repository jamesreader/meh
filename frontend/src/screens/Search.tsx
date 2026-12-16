import { FocusContext, useFocusable } from "@noriginmedia/norigin-spatial-navigation";
import { useContext, useEffect, useRef, useState } from "react";
import { api } from "../api/client";
import type { SearchResults, Section } from "../api/types";
import { Icon, type IconName } from "../components/Icon";
import { MainNav, MenuContext, menuItemKey } from "../components/MainNav";
import { PersonCard } from "../components/PersonCard";
import { Row, cardKey } from "../components/Row";
import { useBackToMenu, useInitialFocus } from "../nav/focus";
import { routeFor, useNav } from "../nav/router";

const LETTERS = "abcdefghijklmnopqrstuvwxyz1234567890".split("");
const DEBOUNCE_MS = 300;

function Key({ label, icon, focusKey, wide, onPress }: {
  label: string;
  icon?: IconName;
  focusKey: string;
  wide?: boolean;
  onPress: () => void;
}) {
  const { ref, focused } = useFocusable<HTMLButtonElement>({ focusKey, onEnterPress: onPress });
  return (
    <button ref={ref} type="button" tabIndex={-1} onClick={onPress} aria-label={label}
      className={`key${wide ? " key-wide" : ""}${focused ? " focused" : ""}`}>
      {icon ? <Icon name={icon} className="key-icon" /> : label}
    </button>
  );
}

/** Letters and digits in a grid, then Space, Delete and Clear: typing with arrows and OK. */
function Keyboard({ onKey, onSpace, onDelete, onClear }: {
  onKey: (c: string) => void;
  onSpace: () => void;
  onDelete: () => void;
  onClear: () => void;
}) {
  const { ref, focusKey } = useFocusable<HTMLDivElement>({ focusKey: "keyboard", trackChildren: true,
    saveLastFocusedChild: true, preferredChildFocusKey: "kb:a" });
  return (
    <FocusContext.Provider value={focusKey}>
      <div ref={ref} className="keyboard">
        {LETTERS.map((c) => <Key key={c} label={c} focusKey={`kb:${c}`} onPress={() => onKey(c)} />)}
        <Key label="Space" focusKey="kb:space" wide onPress={onSpace} />
        <Key label="Delete" icon="backspace" focusKey="kb:delete" onPress={onDelete} />
        <Key label="Clear" icon="close" focusKey="kb:clear" onPress={onClear} />
      </div>
    </FocusContext.Provider>
  );
}

/**
 * Plex search: type on the on-screen keyboard (or the remote's own keys), results come in as you
 * type. Movies, Shows, Episodes, then People, each a row on the right.
 */
export function Search({ sections }: { sections: Section[] }) {
  const nav = useNav();
  const menu = useContext(MenuContext);
  const [query, setQuery] = useState(() => (nav.top.memo?.query as string | undefined) ?? "");
  const [results, setResults] = useState<SearchResults | null>(null);
  const [busy, setBusy] = useState(false);
  const latest = useRef("");
  const { ref, focusKey } = useFocusable<HTMLDivElement>({ focusKey: "search", trackChildren: true });

  const update = (q: string) => {
    setQuery(q);
    nav.remember({ query: q });
  };

  useEffect(() => {
    const q = query.trim();
    latest.current = q;
    if (!q) {
      setResults(null);
      setBusy(false);
      return;
    }
    setBusy(true);
    const t = setTimeout(() => {
      api.search(q).then((r) => {
        if (latest.current !== q) return;
        setResults(r);
        setBusy(false);
      }, () => latest.current === q && setBusy(false));
    }, DEBOUNCE_MS);
    return () => clearTimeout(t);
  }, [query]);

  // The remote's (or a keyboard's) own keys type too. Backspace deletes while there's something to
  // delete, and only then is Back again.
  const queryRef = useRef(query);
  queryRef.current = query;
  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if (e.ctrlKey || e.altKey || e.metaKey) return;
      if (e.key === "Backspace" && queryRef.current) {
        update(queryRef.current.slice(0, -1));
      } else if (e.key.length === 1 && /[\p{L}\p{N} '&:.,!?-]/u.test(e.key)) {
        update(queryRef.current + e.key.toLowerCase());
      } else {
        return;
      }
      e.preventDefault();
      e.stopImmediatePropagation();
    };
    window.addEventListener("keydown", onKey, true);
    return () => window.removeEventListener("keydown", onKey, true);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  useInitialFocus(true, "kb:a");
  const firsts: Record<string, string> = {};
  results?.hubs.forEach((h) => h.items[0] && (firsts[`search-${h.id}`] = cardKey(`search-${h.id}`, h.items[0])));
  if (results?.people[0]) firsts["search-people"] = `search-people:${results.people[0].id}`;
  useBackToMenu((key) => {
    for (const [row, first] of Object.entries(firsts)) if (key.startsWith(`${row}:`)) return first;
    return null;
  }, menuItemKey(menu, "search"));

  const nothing = results && !results.hubs.length && !results.people.length;
  return (
    <FocusContext.Provider value={focusKey}>
      <div className="search">
        <MainNav sections={sections} current="search" />
        <div ref={ref} className="search-body">
          <div className="search-side">
            <div className={`search-query${query ? "" : " empty"}`}>
              <Icon name="search" className="search-query-icon" />
              <span>{query || "Search"}</span>
              <span className="caret" />
            </div>
            <Keyboard onKey={(c) => update(query + c)} onSpace={() => query && !query.endsWith(" ") && update(`${query} `)}
              onDelete={() => update(query.slice(0, -1))} onClear={() => update("")} />
          </div>
          <div className="search-results">
            {!query && <p className="row-empty">Movies, shows, episodes and people, from everything on Plex.</p>}
            {query && busy && !results && <p className="row-empty">Looking…</p>}
            {nothing && !busy && <p className="row-empty">Nothing on Plex matches "{query.trim()}".</p>}
            {results?.hubs.map((h) => (
              <Row key={h.id} rowKey={`search-${h.id}`} title={h.title} items={h.items}
                variant={h.id === "episode" ? "landscape" : "poster"} onPress={(it) => nav.push(routeFor(it))} />
            ))}
            {!!results?.people.length && (
              <Row rowKey="search-people" title="People" items={[]}>
                {results.people.map((p) => (
                  <PersonCard key={p.id} person={p} focusKey={`search-people:${p.id}`}
                    onPress={(x) => x.id && nav.push({ name: "person", id: x.id, personName: x.name, photo: x.photo })} />
                ))}
              </Row>
            )}
          </div>
        </div>
      </div>
    </FocusContext.Provider>
  );
}
