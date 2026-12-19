import { FocusContext, useFocusable } from "@noriginmedia/norigin-spatial-navigation";
import { useContext, useEffect, useRef, useState } from "react";
import { api, useDataVersion } from "../api/client";
import type { MediaItem, SearchResults, SearchScope, Section, SteamGames } from "../api/types";
import { Icon } from "../components/Icon";
import { Keyboard, useTyping } from "../components/Keyboard";
import { MainNav, MenuContext, menuItemKey } from "../components/MainNav";
import { PersonCard } from "../components/PersonCard";
import { Row, cardKey } from "../components/Row";
import { useCopy } from "../copy";
import { useBackToMenu, useInitialFocus } from "../nav/focus";
import { openItem, routeFor, useNav } from "../nav/router";
import { OnYouTube } from "../components/OnYouTube";
import { Slide } from "../components/Slide";
import { playGame } from "./Games";

/**
 * Search: type on the on-screen keyboard (or the remote's own keys), results come in as you type.
 * From the menu it's everything: Movies, Shows, Episodes, then People, each a row on the right, and
 * what Radarr or Sonarr could get. A screen's own Search (2026-12-19: "library-scoped search on
 * each screen") is stacked on that screen and looks only there: one library, YouTube, or his
 * games. Back from it goes back to the screen.
 */
const DEBOUNCE_MS = 300;

interface ResultRow {
  id: string;
  title: string;
  items: MediaItem[];
}

const label = (s?: SearchScope) =>
  !s ? "Search" : s.kind === "section" ? `Search ${s.title}` : s.kind === "youtube" ? "Search YouTube" : "Search games";

function hint(s?: SearchScope): string {
  if (!s) return "Movies, shows, episodes and people on Plex, and anything Radarr or Sonarr can get.";
  if (s.kind === "section") {
    return s.type === "show" ? `Shows and episodes in ${s.title}, and any show Sonarr can get.`
      : `Movies in ${s.title}, the people in them, and any movie Radarr can get.`;
  }
  return s.kind === "youtube" ? "Videos on YouTube." : "Your games, and the games on your other PCs.";
}

const words = (s: string) => s.toLowerCase().replace(/[^\p{L}\p{N}]+/gu, " ").trim();

/** A game matches when what's typed is in its name, or each word typed starts a word of it ("gta 5"). */
export function gameMatches(title: string, typed: string): boolean {
  const t = words(title);
  const q = words(typed);
  if (!q) return false;
  if (t.includes(q) || t.replace(/ /g, "").includes(q.replace(/ /g, ""))) return true;
  const tw = t.split(" ");
  return q.split(" ").every((w) => tw.some((x) => x.startsWith(w)));
}

function gameRows(games: SteamGames, typed: string): ResultRow[] {
  const rows: ResultRow[] = [{ id: "games", title: "Your games", items: games.items.filter((g) => gameMatches(g.title, typed)) }];
  for (const pc of games.hosts ?? []) {
    rows.push({ id: `pc-${pc.id}`, title: pc.online ? `Stream from ${pc.hostname}` : `On ${pc.hostname} (off)`,
      items: pc.items.filter((g) => gameMatches(g.title, typed)) });
  }
  return rows.filter((r) => r.items.length);
}

export function Search({ sections, toast }: { sections: Section[]; toast: (m: string) => void }) {
  const nav = useNav();
  const menu = useContext(MenuContext);
  const route = nav.top.route.name === "search" ? nav.top.route : undefined;
  const scope = route?.scope;
  const said = route?.query; // "search for dune", said
  const [query, setQuery] = useState(() => (nav.top.memo?.query as string | undefined) ?? said ?? "");
  const [canTalk, setCanTalk] = useState(false);
  useEffect(() => {
    if (!scope) api.voice().then((v) => setCanTalk(v.available), () => undefined); // voice searches everything
  }, [scope]);
  const [results, setResults] = useState<SearchResults | null>(null); // Plex (everything, or one library)
  const [rows, setRows] = useState<ResultRow[] | null>(null); // YouTube's, or his games
  const [busy, setBusy] = useState(false);
  const version = useDataVersion();
  const copy = useCopy();
  const latest = useRef("");
  const games = useRef<Promise<SteamGames> | null>(null);
  const { ref, focusKey } = useFocusable<HTMLDivElement>({ focusKey: "search", trackChildren: true });

  const update = (q: string) => {
    setQuery(q);
    nav.remember({ query: q });
  };

  useEffect(() => {
    const q = query.trim();
    latest.current = q;
    const tooShort = scope?.kind === "youtube" && q.length < 2;
    if (!q || tooShort) {
      setResults(null);
      setRows(null);
      setBusy(false);
      return;
    }
    setBusy(true);
    const done = (r: { plex?: SearchResults; rows?: ResultRow[] }) => {
      if (latest.current !== q) return;
      setResults(r.plex ?? null);
      setRows(r.rows ?? null);
      setBusy(false);
    };
    const fail = () => latest.current === q && setBusy(false);
    const find = (): Promise<{ plex?: SearchResults; rows?: ResultRow[] }> => {
      if (scope?.kind === "games") {
        games.current ??= api.steamGames();
        return games.current.then((g) => ({ rows: gameRows(g, q) }));
      }
      if (scope?.kind === "youtube") {
        return Promise.all([api.youtubeSearch(q), api.youtubeSearch(q, true)]).then(([top, newest]) => {
          const shown = new Set(top.items.map((v) => v.id));
          return { rows: [{ id: "yt-top", title: "On YouTube", items: top.items },
            { id: "yt-new", title: "Newest", items: newest.items.filter((v) => !shown.has(v.id)) }].filter((r) => r.items.length) };
        });
      }
      return api.search(q, scope?.kind === "section" ? { id: scope.id, type: scope.type } : undefined).then((plex) => ({ plex }));
    };
    // his games are already here: no need to wait for the typing to stop
    const t = setTimeout(() => find().then(done, fail), scope?.kind === "games" ? 0 : DEBOUNCE_MS);
    return () => clearTimeout(t);
  }, [query, version, scope]); // and again when Plex's library changes: what was searched for may be here now

  useTyping(query, update);

  useInitialFocus(true, "kb:a");
  const firsts: Record<string, string> = {};
  results?.hubs.forEach((h) => h.items[0] && (firsts[`search-${h.id}`] = cardKey(`search-${h.id}`, h.items[0])));
  rows?.forEach((r) => (firsts[`search-${r.id}`] = cardKey(`search-${r.id}`, r.items[0])));
  if (results?.people[0]) firsts["search-people"] = `search-people:${results.people[0].id}`;
  // Back: to the start of the row, then to Search in the menu; a screen's own Search has no menu,
  // so Back from its keyboard goes back to the screen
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
  const found = inPlex || canGet.length > 0 || !!rows?.length;
  const nothing = (results || rows) && !found;
  const press = (it: MediaItem) => (scope?.kind === "games" ? playGame(it, toast) : openItem(nav, it));
  return (
    <FocusContext.Provider value={focusKey}>
      <div className={`search${scope ? " scoped" : ""}`}>
        {!scope && <MainNav sections={sections} current="search" />}
        <div ref={ref} className="search-body">
          <div className="search-side">
            {scope && <div className="title-kicker">{scope.kind === "section" ? scope.title : scope.kind === "youtube" ? "YouTube" : "Games"}</div>}
            <div className={`search-query${query ? "" : " empty"}`}>
              <Icon name="search" className="search-query-icon" />
              <span>{query || label(scope)}</span>
              <span className="caret" />
            </div>
            <Keyboard onKey={(c) => update(query + c)} onSpace={() => query && !query.endsWith(" ") && update(`${query} `)}
              onDelete={() => update(query.slice(0, -1))} onClear={() => update("")}
              onTalk={canTalk ? () => void api.voiceListen().catch(() => undefined) : undefined} />
          </div>
          <Slide className="search-results" axis="y">
            {!query && <p className="row-empty">{hint(scope)}</p>}
            {query && busy && !results && !rows && <p className="row-empty">Looking…</p>}
            {nothing && !busy && <p className="row-empty">{scope?.kind === "games" ? "No game by that name." : copy("neverHeard")}</p>}
            {results?.corrected && <p className="search-corrected">Showing results for <b>{results.corrected}</b></p>}
            {results && !inPlex && canGet.length > 0 && <p className="row-empty">{copy("notHereYet")}</p>}
            {results?.hubs.map((h) => (
              <Row key={h.id} rowKey={`search-${h.id}`} title={h.title} items={h.items}
                variant={h.id === "episode" ? "landscape" : "poster"} onPress={(it) => nav.push(routeFor(it))} />
            ))}
            {rows?.map((r) => (
              <Row key={r.id} rowKey={`search-${r.id}`} title={r.title} items={r.items}
                variant={scope?.kind === "youtube" ? "landscape" : undefined} onPress={press} />
            ))}
            {canGet.length > 0 && (
              <Row rowKey="search-get" title="Can get it" items={canGet} onPress={(it) => nav.push(routeFor(it))} />
            )}
            {!scope && query.trim().length >= 3 && <OnYouTube rowKey="search-yt" query={{ search: query.trim() }} />}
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
