import { FocusContext, setFocus, useFocusable } from "@noriginmedia/norigin-spatial-navigation";
import { useCallback, useEffect, useRef, useState } from "react";
import { api, useDataVersion } from "../api/client";
import type { MediaItem } from "../api/types";
import { Backdrop } from "../components/Backdrop";
import { useCopy } from "../copy";
import { holdFocusedItem, useInitialFocus, useKeepFocus, scrollToFocus } from "../nav/focus";
import { useNav } from "../nav/router";
import { duration } from "../util";
import { Slide } from "../components/Slide";

const SWITCH_MS = 250; // moving along the tabs doesn't load every season on the way

function EpisodeRow({ ep, focusKey, onPlay, onUp }: {
  ep: MediaItem;
  focusKey: string;
  onPlay: (e: MediaItem) => void;
  onUp?: () => void;
}) {
  const { ref, focused } = useFocusable<HTMLDivElement>({
    focusKey,
    onEnterPress: () => onPlay(ep),
    onFocus: (l) => {
      holdFocusedItem(ep, focusKey);
      scrollToFocus(l.node, "center");
    },
    onArrowPress: (d) => {
      if (d === "up" && onUp) {
        onUp();
        return false;
      }
      return d === "up" || d === "down";
    },
  });
  return (
    <div ref={ref} className={`episode${focused ? " focused" : ""}${ep.watched && !(ep.progress > 0) ? " watched" : ""}`}
      onClick={() => onPlay(ep)}>
      <div className="episode-still">
        {ep.still ? <img src={ep.still} alt="" loading="lazy" /> : <div className="card-placeholder">{ep.index}</div>}
        {ep.progress > 0 && <div className="card-progress"><div style={{ width: `${Math.round(ep.progress * 100)}%` }} /></div>}
        {ep.watched && <div className="card-badge">✓</div>}
      </div>
      <div className="episode-text">
        <h3><span className="muted">{ep.index}.</span> {ep.episode_title}</h3>
        <div className="episode-meta">
          {ep.duration_ms > 0 && <span>{ep.progress > 0 ? `${duration(ep.duration_ms - ep.view_offset_ms)} left` : duration(ep.duration_ms)}</span>}
        </div>
        <p>{ep.summary}</p>
      </div>
    </div>
  );
}

/** One season in a row of tabs. Up goes to `upTo` (the show page's buttons), or nowhere. */
export function SeasonTab({ season, active, onFocus, onDown, onPress, upTo }: {
  season: MediaItem;
  active: boolean;
  onFocus: () => void;
  onDown: () => void;
  onPress: () => void;
  upTo?: string;
}) {
  const { ref, focused } = useFocusable<HTMLButtonElement>({
    focusKey: `stab:${season.id}`,
    onFocus: (l) => {
      scrollToFocus(l.node);
      onFocus();
    },
    onEnterPress: onPress,
    onArrowPress: (d) => {
      if (d === "down") {
        onDown();
        return false;
      }
      if (d === "up" && upTo) {
        setFocus(upTo);
        return false;
      }
      return d !== "up"; // the main menu isn't on this screen
    },
  });
  const unwatched = season.leaf_count != null && season.viewed_leaf_count != null ? season.leaf_count - season.viewed_leaf_count : 0;
  return (
    <button ref={ref} type="button" tabIndex={-1} onClick={onPress}
      className={`season-tab${active ? " active" : ""}${focused ? " focused" : ""}`}>
      {season.title}
      {unwatched > 0 && <span className="season-tab-count">{unwatched}</span>}
    </button>
  );
}

export const firstUp = (eps: MediaItem[]) => Math.max(0, eps.findIndex((e) => !e.watched));

/**
 * A show's episodes, a season at a time, like Plex: the seasons are tabs across the top, and
 * moving along them switches the list below. Down goes into the episodes (to the first one not
 * yet watched); Up from the first episode goes back to its season's tab. OK on an episode plays
 * it, resuming a half-watched one.
 */
export function Season({ id, showId, showTitle, onPlay }: {
  id: string;
  showId: string | null;
  showTitle: string;
  onPlay: (e: MediaItem, resume: boolean) => void;
}) {
  const nav = useNav();
  const copy = useCopy();
  const version = useDataVersion();
  const [show, setShow] = useState(showId);
  const [seasons, setSeasons] = useState<MediaItem[] | null>(null);
  // the season last shown here, so Back from an episode lands on the same one
  const [selected, setSelected] = useState(() => (nav.top.memo?.season as string | undefined) ?? id);
  const [eps, setEps] = useState<{ season: string; items: MediaItem[] } | null>(null);
  const { ref, focusKey } = useFocusable<HTMLDivElement>({ focusKey: "season-page", trackChildren: true });

  // A season card without its show (rare): ask the season for it.
  useEffect(() => {
    if (show) return;
    api.item(id).then((s) => setShow(s.parent_id ?? null), () => setSeasons([]));
  }, [id, show]);
  useEffect(() => {
    if (!show) return;
    api.children(show).then((r) => setSeasons(r.items.filter((s) => s.type === "season")), () => setSeasons([]));
  }, [show, version]);
  useEffect(() => {
    let live = true;
    api.children(selected).then((r) => live && setEps({ season: selected, items: r.items }),
      () => live && setEps({ season: selected, items: [] }));
    return () => {
      live = false;
    };
  }, [selected, version]); // reload after playback: progress bars and watched ticks

  const select = useCallback((sid: string) => {
    setSelected(sid);
    nav.remember({ season: sid });
  }, [nav]);

  const timer = useRef<number | undefined>(undefined);
  useEffect(() => () => window.clearTimeout(timer.current), []);
  const onTabFocus = (sid: string) => {
    window.clearTimeout(timer.current);
    if (sid !== selected) timer.current = window.setTimeout(() => select(sid), SWITCH_MS);
  };

  // Down from a tab: into that season's episodes, once they're here
  const [wantDown, setWantDown] = useState(false);
  const ready = eps !== null && eps.season === selected;
  const goDown = (sid: string) => {
    window.clearTimeout(timer.current);
    if (sid !== selected) select(sid);
    setWantDown(true);
  };
  useEffect(() => {
    if (!wantDown || !ready || !eps) return;
    setWantDown(false);
    if (eps.items.length) setFocus(`ep:${selected}:${firstUp(eps.items)}`);
  }, [wantDown, ready, eps, selected]);

  // first unwatched (or half-watched) episode gets focus, like a bookmark
  const fallback = () => (eps?.items.length ? `ep:${selected}:${firstUp(eps.items)}` : `stab:${selected}`);
  useInitialFocus(ready && seasons !== null, fallback);
  useKeepFocus(eps, fallback);

  const current = seasons?.find((s) => s.id === selected);
  return (
    <FocusContext.Provider value={focusKey}>
      <div ref={ref} className="season-page">
        <Backdrop url={current?.backdrop ?? eps?.items[0]?.backdrop} dim />
        <header className="season-head">
          <h1>{showTitle || current?.subtitle || " "}</h1>
          <Slide className="season-tabs" axis="x">
            {(seasons ?? []).map((s) => (
              <SeasonTab key={s.id} season={s} active={s.id === selected}
                onFocus={() => onTabFocus(s.id)} onDown={() => goDown(s.id)} onPress={() => goDown(s.id)} />
            ))}
          </Slide>
        </header>
        <Slide className="episodes" axis="y">
          {!ready && <p className="row-empty">{copy("loading")}</p>}
          {ready && eps.items.length === 0 && <p className="row-empty">{copy("emptyRow")}</p>}
          {ready && eps.items.map((ep, i) => (
            <EpisodeRow key={ep.id} ep={ep} focusKey={`ep:${selected}:${i}`} onPlay={(e) => onPlay(e, true)}
              onUp={i === 0 ? () => setFocus(`stab:${selected}`) : undefined} />
          ))}
        </Slide>
      </div>
    </FocusContext.Provider>
  );
}
