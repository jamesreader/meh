import { FocusContext, setFocus, useFocusable } from "@noriginmedia/norigin-spatial-navigation";
import { useEffect, useRef, useState } from "react";
import { api } from "../api/client";
import type { MatchCandidate } from "../api/types";
import { Button } from "../components/Button";
import { Icon } from "../components/Icon";
import { Keyboard, useTyping } from "../components/Keyboard";
import { useCopy } from "../copy";
import { scrollToFocus, useInitialFocus, useKeepFocus } from "../nav/focus";
import { useNav } from "../nav/router";

function Candidate({ m, focusKey, onPress }: { m: MatchCandidate; focusKey: string; onPress: (m: MatchCandidate) => void }) {
  const { ref, focused } = useFocusable<HTMLDivElement>({
    focusKey,
    onEnterPress: () => onPress(m),
    onFocus: (l) => scrollToFocus(l.node),
  });
  return (
    <div ref={ref} className={`match-row${focused ? " focused" : ""}`} onClick={() => onPress(m)}>
      {m.image ? <img className="match-poster" src={m.image} alt="" loading="lazy" /> : <div className="match-poster match-poster-none">No poster</div>}
      <div className="match-text">
        <div className="match-title">
          {m.title}
          {m.year ? <span className="muted"> {m.year}</span> : null}
          {m.current && <span className="pill">Current match</span>}
        </div>
        {m.summary && <p className="match-summary">{m.summary}</p>}
      </div>
    </div>
  );
}

/**
 * Fix match: what Plex's agent thinks the file could be, best guesses first. OK rematches. The
 * keyboard on the left types a new title and its Search key looks it up (nothing searches as you
 * type: on a remote that's a search per letter); the Year toggle searches again with or without it.
 */
export function FixMatch({ id, title, year, toast }: { id: string; title: string; year: number | null; toast: (msg: string) => void }) {
  const nav = useNav();
  const copy = useCopy();
  const [query, setQuery] = useState(title.toLowerCase());
  const [useYear, setUseYear] = useState(year != null);
  // what the list on the right is for: changes only on Search (or the Year toggle)
  const [searched, setSearched] = useState({ q: title.toLowerCase(), useYear: year != null, jump: false });
  const [items, setItems] = useState<MatchCandidate[] | null>(null);
  const [loading, setLoading] = useState(true);
  const [failed, setFailed] = useState(false);
  const [busy, setBusy] = useState(false);
  const latest = useRef(0);
  const { ref, focusKey } = useFocusable<HTMLDivElement>({ focusKey: "match", trackChildren: true });
  useTyping(query, setQuery);

  useEffect(() => {
    const n = ++latest.current;
    if (!searched.q) {
      setItems([]);
      setLoading(false);
      return;
    }
    // the old list stays up (dimmed) until the new one lands, so focus on it isn't dropped
    setFailed(false);
    setLoading(true);
    api.matches(id, searched.q, searched.useYear ? year : null).then((r) => {
      if (latest.current !== n) return;
      setItems(r.items);
      setLoading(false);
      if (searched.jump && r.items.length) setFocus("match:0"); // from Search, straight to what it found
    }, () => {
      if (latest.current !== n) return;
      setFailed(true);
      setLoading(false);
    });
  }, [id, searched, year]);

  const search = (withYear: boolean, jump: boolean) => setSearched({ q: query.trim(), useYear: withYear, jump });
  const typed = query.trim() !== searched.q;

  // Land on the first guess: most of the time the right one is right there.
  useInitialFocus(items !== null, () => (items?.length ? "match:0" : "kb:a"));
  useKeepFocus(items, () => (items?.length ? "match:0" : "kb:a"));

  const pick = async (m: MatchCandidate) => {
    if (busy) return;
    if (m.current) {
      nav.pop();
      return;
    }
    setBusy(true);
    try {
      const r = await api.fixMatch(id, m.guid, m.title, m.year);
      const name = m.year ? `${m.title} (${m.year})` : m.title;
      toast(r.refreshed ? `Matched to ${name}.` : `Matched to ${name}. Plex is still updating it.`);
      nav.pop();
    } catch {
      toast(copy("error"));
      setBusy(false);
    }
  };

  return (
    <FocusContext.Provider value={focusKey}>
      <div className="fix-match">
        <div ref={ref} className="search-body">
          <div className="search-side">
            <h1 className="match-heading">Fix match</h1>
            <div className={`search-query${query ? "" : " empty"}`}>
              <Icon name="search" className="search-query-icon" />
              <span>{query || "Title"}</span>
              <span className="caret" />
            </div>
            <Keyboard onKey={(c) => setQuery(query + c)} onSpace={() => query && !query.endsWith(" ") && setQuery(`${query} `)}
              onDelete={() => setQuery(query.slice(0, -1))} onClear={() => setQuery("")} onSubmit={() => search(useYear, true)} />
            {year != null && (
              <div className="match-year">
                <Button focusKey="match:year" icon={useYear ? "check" : "unwatched"}
                  onPress={() => {
                    setUseYear(!useYear);
                    search(!useYear, false);
                    setFocus("match:year");
                  }}>
                  Year
                </Button>
                <span className="muted">{useYear ? `${year} only` : "Any year"}</span>
              </div>
            )}
          </div>
          <div className={`search-results match-results${loading && items?.length ? " stale" : ""}`}>
            {!busy && (
              <p className="match-for">
                {loading ? "Searching for " : "Results for "}
                <strong>“{searched.q}”</strong>
                {searched.useYear && year != null ? ` · ${year} only` : " · any year"}
                {typed && !loading && <span className="muted"> · press Search for “{query.trim()}”</span>}
              </p>
            )}
            {busy && <p className="row-empty">Matching…</p>}
            {!busy && failed && <p className="row-empty">{copy("error")}</p>}
            {!busy && !failed && items === null && <p className="row-empty">Looking…</p>}
            {!busy && !loading && items && !items.length && searched.q && <p className="row-empty">{copy("noMatches")}</p>}
            {!busy && items?.map((m, i) => <Candidate key={m.guid} m={m} focusKey={`match:${i}`} onPress={pick} />)}
          </div>
        </div>
      </div>
    </FocusContext.Provider>
  );
}
