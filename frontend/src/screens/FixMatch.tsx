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

const DEBOUNCE_MS = 400;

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
 * Fix match: what Plex's agent thinks the file could be, best guesses first. OK rematches; the
 * keyboard on the left changes the title it searches for, and the year can be dropped.
 */
export function FixMatch({ id, title, year, toast }: { id: string; title: string; year: number | null; toast: (msg: string) => void }) {
  const nav = useNav();
  const copy = useCopy();
  const [query, setQuery] = useState(title.toLowerCase());
  const [useYear, setUseYear] = useState(year != null);
  const [items, setItems] = useState<MatchCandidate[] | null>(null);
  const [failed, setFailed] = useState(false);
  const [busy, setBusy] = useState(false);
  const latest = useRef("");
  const first = useRef(true);
  const { ref, focusKey } = useFocusable<HTMLDivElement>({ focusKey: "match", trackChildren: true });
  useTyping(query, setQuery);

  useEffect(() => {
    const q = query.trim();
    const key = `${q}|${useYear}`;
    latest.current = key;
    if (!q) {
      setItems([]);
      return;
    }
    // the old list stays up until the new one lands: no flicker, and focus on it isn't dropped
    setFailed(false);
    const t = setTimeout(() => {
      api.matches(id, q, useYear ? year : null).then((r) => latest.current === key && setItems(r.items),
        () => latest.current === key && setFailed(true));
    }, first.current ? 0 : DEBOUNCE_MS);
    first.current = false;
    return () => clearTimeout(t);
  }, [id, query, useYear, year]);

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
              onDelete={() => setQuery(query.slice(0, -1))} onClear={() => setQuery("")} />
            {year != null && (
              <div className="match-year">
                <Button focusKey="match:year" icon={useYear ? "check" : "unwatched"}
                  onPress={() => {
                    setUseYear(!useYear);
                    setFocus("match:year");
                  }}>
                  Year
                </Button>
                <span className="muted">{useYear ? `${year} only` : "Any year"}</span>
              </div>
            )}
          </div>
          <div className="search-results match-results">
            {busy && <p className="row-empty">Matching…</p>}
            {!busy && failed && <p className="row-empty">{copy("error")}</p>}
            {!busy && !failed && items === null && <p className="row-empty">Looking…</p>}
            {!busy && items && !items.length && query.trim() && <p className="row-empty">{copy("noMatches")}</p>}
            {!busy && items?.map((m, i) => <Candidate key={m.guid} m={m} focusKey={`match:${i}`} onPress={pick} />)}
          </div>
        </div>
      </div>
    </FocusContext.Provider>
  );
}
