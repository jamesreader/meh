import { doesFocusableExist, FocusContext, getCurrentFocusKey, setFocus, useFocusable } from "@noriginmedia/norigin-spatial-navigation";
import { useEffect, useRef, useState } from "react";
import { api, useDataVersion } from "../api/client";
import type { MediaItem } from "../api/types";
import { useCopy } from "../copy";
import { holdFocusedItem, scrollToFocus } from "../nav/focus";
import { useNav } from "../nav/router";
import { SeasonTab, firstUp } from "../screens/Season";
import { duration } from "../util";
import { Slide } from "./Slide";

const SWITCH_MS = 250; // moving along the tabs doesn't load every season on the way

const left = (e: MediaItem) => (e.progress > 0 ? `${duration(e.duration_ms - e.view_offset_ms)} left` : duration(e.duration_ms));

function EpisodeCard({ ep, focusKey, upNext, onPlay, onFocusEp, onUp }: {
  ep: MediaItem;
  focusKey: string;
  upNext: boolean;
  onPlay: (e: MediaItem) => void;
  onFocusEp: (e: MediaItem) => void;
  onUp: () => void;
}) {
  const { ref, focused } = useFocusable<HTMLDivElement>({
    focusKey,
    onEnterPress: () => onPlay(ep),
    onFocus: (l) => {
      holdFocusedItem(ep, focusKey);
      scrollToFocus(l.node, "center");
      onFocusEp(ep);
    },
    onArrowPress: (d) => {
      if (d === "up") {
        onUp();
        return false;
      }
      return true;
    },
  });
  return (
    // watched ones dimmed, like a franchise's films (James), unless it's the one up or half-rewatched
    <div className={`card-wrap card-landscape show-ep${ep.watched && !upNext && !(ep.progress > 0) ? " card-dim" : ""}`}
      onClick={() => onPlay(ep)}>
      <div ref={ref} className={`card${focused ? " focused" : ""}`} aria-label={ep.episode_title || ep.title}>
        {ep.still ? <img src={ep.still} alt="" loading="lazy" decoding="async" /> : <div className="card-placeholder">{ep.index}</div>}
        {upNext && <div className="show-ep-next">Up next</div>}
        {ep.progress > 0 && <div className="card-progress"><div style={{ width: `${Math.round(ep.progress * 100)}%` }} /></div>}
        {ep.watched && <div className="card-badge" aria-label="watched">✓</div>}
      </div>
      <div className="card-caption">
        <div className="card-caption-title">{ep.index}. {ep.episode_title}</div>
        <div className="card-caption-sub">{ep.duration_ms > 0 ? left(ep) : " "}</div>
      </div>
    </div>
  );
}

/**
 * A show's episodes on its own page, like Plex's: the seasons as tabs, that season's episodes in a
 * row, and the focused one told in full underneath. It opens on the season of the episode Play
 * would play. Down from a tab goes into its episodes (to that episode, else the first unwatched);
 * OK on an episode plays it, resuming a half-watched one; Up goes back to the tab, then the buttons.
 */
export function ShowEpisodes({ showId, upNext, upTo, onPlay }: {
  showId: string;
  upNext: MediaItem | null;
  upTo: string;
  onPlay: (e: MediaItem, resume: boolean) => void;
}) {
  const nav = useNav();
  const copy = useCopy();
  const version = useDataVersion();
  const [seasons, setSeasons] = useState<MediaItem[] | null>(null);
  const [selected, setSelected] = useState<string | null>(
    () => (nav.top.memo?.season as string | undefined) ?? upNext?.parent_id ?? null);
  const [eps, setEps] = useState<{ season: string; items: MediaItem[] } | null>(null);
  const [shown, setShown] = useState<MediaItem | null>(null); // the episode told in full below the row
  const { ref, focusKey } = useFocusable<HTMLDivElement>({ focusKey: `show-eps:${showId}`, trackChildren: true });

  useEffect(() => {
    api.children(showId).then((r) => {
      const ss = r.items.filter((s) => s.type === "season");
      setSeasons(ss);
      setSelected((cur) => (cur && ss.some((s) => s.id === cur) ? cur : ss[0]?.id ?? null));
    }, () => setSeasons([]));
  }, [showId, version]);
  useEffect(() => {
    if (!selected) return;
    let live = true;
    api.children(selected).then((r) => live && setEps({ season: selected, items: r.items }),
      () => live && setEps({ season: selected, items: [] }));
    return () => {
      live = false;
    };
  }, [selected, version]); // reload after playback: progress bars and watched ticks

  const select = (sid: string) => {
    setSelected(sid);
    nav.remember({ season: sid });
  };
  const timer = useRef<number | undefined>(undefined);
  useEffect(() => () => window.clearTimeout(timer.current), []);
  const onTabFocus = (sid: string) => {
    window.clearTimeout(timer.current);
    if (sid !== selected) timer.current = window.setTimeout(() => select(sid), SWITCH_MS);
  };

  const ready = eps !== null && eps.season === selected;
  const items = ready ? eps.items : [];
  const nextIdx = upNext ? items.findIndex((e) => e.id === upNext.id) : -1;
  const landing = nextIdx >= 0 ? nextIdx : firstUp(items);
  const [wantDown, setWantDown] = useState(false);
  const goDown = (sid: string) => {
    window.clearTimeout(timer.current);
    if (sid !== selected) select(sid);
    setWantDown(true);
  };
  useEffect(() => {
    if (!wantDown || !ready) return;
    setWantDown(false);
    if (items.length) setFocus(`sep:${selected}:${landing}`);
  }, [wantDown, ready, items, selected, landing]);
  useEffect(() => setShown(null), [selected]);

  // Back from playing an episode here: to that episode (the page's own first focus went to Play
  // before the episodes were in)
  const restored = useRef(false);
  useEffect(() => {
    if (!ready || restored.current) return;
    restored.current = true;
    const want = nav.top.focus;
    if (!want || !/^(sep|stab):/.test(want)) return;
    setTimeout(() => {
      if (doesFocusableExist(want) && getCurrentFocusKey() !== want) setFocus(want);
    }, 0);
  }, [ready, nav.top.focus]);

  if (seasons !== null && seasons.length === 0) return null;
  const about = shown ?? items[landing] ?? null;
  return (
    <FocusContext.Provider value={focusKey}>
      <section ref={ref} className="show-eps">
        <Slide className="season-tabs" axis="x">
          {(seasons ?? []).map((s) => (
            <SeasonTab key={s.id} season={s} active={s.id === selected} upTo={upTo}
              onFocus={() => onTabFocus(s.id)} onDown={() => goDown(s.id)} onPress={() => goDown(s.id)} />
          ))}
        </Slide>
        <Slide className="row-track row-landscape" axis="x">
          {!ready && <p className="row-empty">{copy("loading")}</p>}
          {ready && !items.length && <p className="row-empty">{copy("emptyRow")}</p>}
          {items.map((ep, i) => (
            <EpisodeCard key={ep.id} ep={ep} focusKey={`sep:${selected}:${i}`} upNext={i === nextIdx}
              onPlay={(e) => onPlay(e, true)} onFocusEp={setShown} onUp={() => setFocus(`stab:${selected}`)} />
          ))}
        </Slide>
        {about && (
          <div className="show-ep-about">
            <h3>
              <span className="muted">S{about.parent_index} · E{about.index}</span> {about.episode_title}
            </h3>
            <div className="episode-meta">
              {[about.aired && new Date(`${about.aired}T12:00`).toLocaleDateString([], { year: "numeric", month: "short", day: "numeric" }),
                about.duration_ms > 0 && left(about), about.watched && "Watched"].filter(Boolean).join(" · ")}
            </div>
            {about.summary && <p>{about.summary}</p>}
          </div>
        )}
      </section>
    </FocusContext.Provider>
  );
}
