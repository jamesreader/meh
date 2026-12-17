import { FocusContext, useFocusable } from "@noriginmedia/norigin-spatial-navigation";
import { useContext, useEffect, useRef, useState } from "react";
import { api, useDataVersion } from "../api/client";
import type { MediaItem, SearchResults, Section } from "../api/types";
import { Icon } from "../components/Icon";
import { Keyboard, useTyping } from "../components/Keyboard";
import { MainNav, MenuContext, menuItemKey } from "../components/MainNav";
import { PersonCard } from "../components/PersonCard";
import { Row, cardKey } from "../components/Row";
import { useCopy } from "../copy";
import { useBackToMenu, useInitialFocus } from "../nav/focus";
import { routeFor, useNav } from "../nav/router";
import { OnYouTube } from "../components/OnYouTube";
import { Slide } from "../components/Slide";

/**
 * Plex search: type on the on-screen keyboard (or the remote's own keys), results come in as you
 * type. Movies, Shows, Episodes, then People, each a row on the right.
 */
const DEBOUNCE_MS = 300;

export function Search({ sections }: { sections: Section[] }) {
  const nav = useNav();
  const menu = useContext(MenuContext);
  const said = nav.top.route.name === "search" ? nav.top.route.query : undefined;  // "search for dune", said
  const [query, setQuery] = useState(() => (nav.top.memo?.query as string | undefined) ?? said ?? "");
  const [canTalk, setCanTalk] = useState(false);
  useEffect(() => {
    api.voice().then((v) => setCanTalk(v.available), () => undefined);
  }, []);
  const [results, setResults] = useState<SearchResults | null>(null);
  const [busy, setBusy] = useState(false);
  const version = useDataVersion();
  const copy = useCopy();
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
  }, [query, version]); // and again when Plex's library changes: what was searched for may be here now

  useTyping(query, update);

  useInitialFocus(true, "kb:a");
  const firsts: Record<string, string> = {};
  results?.hubs.forEach((h) => h.items[0] && (firsts[`search-${h.id}`] = cardKey(`search-${h.id}`, h.items[0])));
  if (results?.people[0]) firsts["search-people"] = `search-people:${results.people[0].id}`;
  useBackToMenu((key) => {
    for (const [row, first] of Object.entries(firsts)) if (key.startsWith(`${row}:`)) return first;
    return null;
  }, menuItemKey(menu, "search"));

  const canGet: MediaItem[] = (results?.get ?? []).map((g) => ({
    source: "reclinarr", id: g.key, type: g.kind, title: g.title, subtitle: g.year ? String(g.year) : "", summary: "",
    year: g.year, poster: g.poster, still: null, backdrop: null, duration_ms: 0, view_offset_ms: 0, progress: 0, watched: false,
  }));
  if (canGet[0]) firsts["search-get"] = cardKey("search-get", canGet[0]);
  const inPlex = !!results && (results.hubs.length > 0 || results.people.length > 0);
  const nothing = results && !inPlex && !canGet.length;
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
              onDelete={() => update(query.slice(0, -1))} onClear={() => update("")}
              onTalk={canTalk ? () => void api.voiceListen().catch(() => undefined) : undefined} />
          </div>
          <Slide className="search-results" axis="y">
            {!query && <p className="row-empty">Movies, shows, episodes and people on Plex, and anything Radarr or Sonarr can get.</p>}
            {query && busy && !results && <p className="row-empty">Looking…</p>}
            {nothing && !busy && <p className="row-empty">{copy("neverHeard")}</p>}
            {results?.corrected && <p className="search-corrected">Showing results for <b>{results.corrected}</b></p>}
            {results && !inPlex && canGet.length > 0 && <p className="row-empty">{copy("notHereYet")}</p>}
            {results?.hubs.map((h) => (
              <Row key={h.id} rowKey={`search-${h.id}`} title={h.title} items={h.items}
                variant={h.id === "episode" ? "landscape" : "poster"} onPress={(it) => nav.push(routeFor(it))} />
            ))}
            {canGet.length > 0 && (
              <Row rowKey="search-get" title="Can get it" items={canGet} onPress={(it) => nav.push(routeFor(it))} />
            )}
            {query.trim().length >= 3 && <OnYouTube rowKey="search-yt" query={{ search: query.trim() }} />}
            {!!results?.people.length && (
              <Row rowKey="search-people" title="People" items={[]}>
                {results.people.map((p) => (
                  <PersonCard key={p.id} person={p} focusKey={`search-people:${p.id}`}
                    onPress={(x) => x.id && nav.push({ name: "person", id: x.id, personName: x.name, photo: x.photo })} />
                ))}
              </Row>
            )}
          </Slide>
        </div>
      </div>
    </FocusContext.Provider>
  );
}
