import { FocusContext, useFocusable } from "@noriginmedia/norigin-spatial-navigation";
import { useEffect, useState } from "react";
import { api, useDataVersion } from "../api/client";
import type { MediaItem } from "../api/types";
import { useCopy } from "../copy";
import { useInitialFocus, useKeepFocus, scrollToFocus } from "../nav/focus";
import { duration } from "../util";

function EpisodeRow({ ep, focusKey, onPlay }: { ep: MediaItem; focusKey: string; onPlay: (e: MediaItem) => void }) {
  const { ref, focused } = useFocusable<HTMLDivElement>({
    focusKey,
    onEnterPress: () => onPlay(ep),
    onFocus: (l) => scrollToFocus(l.node, "center"),
  });
  return (
    <div ref={ref} className={`episode${focused ? " focused" : ""}`} onClick={() => onPlay(ep)}>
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

/** One season's episodes. OK plays (resuming a half-watched one), like Plex's own Resume. */
export function Season({ id, showTitle, onPlay }: { id: string; showTitle: string; onPlay: (e: MediaItem, resume: boolean) => void }) {
  const copy = useCopy();
  const [eps, setEps] = useState<MediaItem[] | null>(null);
  const [season, setSeason] = useState<string>("");
  const { ref, focusKey } = useFocusable<HTMLDivElement>({ focusKey: `season:${id}`, trackChildren: true });

  const version = useDataVersion();
  useEffect(() => {
    api.children(id).then((r) => setEps(r.items), () => setEps([]));
    api.item(id).then((s) => setSeason(s.title), () => undefined);
  }, [id, version]); // reload after playback: progress bars and watched ticks

  // first unwatched (or half-watched) episode gets focus, like a bookmark
  const firstUp = eps ? Math.max(0, eps.findIndex((e) => !e.watched)) : 0;
  useInitialFocus(!!eps?.length, `ep:${id}:${firstUp}`);
  useKeepFocus(eps, `ep:${id}:${firstUp}`);

  return (
    <FocusContext.Provider value={focusKey}>
      <div className="season-page">
        <header className="season-head">
          <div className="title-kicker">{showTitle}</div>
          <h1>{season || " "}</h1>
        </header>
        <div ref={ref} className="episodes">
          {eps === null && <p className="row-empty">{copy("loading")}</p>}
          {eps?.length === 0 && <p className="row-empty">{copy("emptyRow")}</p>}
          {eps?.map((ep, i) => (
            <EpisodeRow key={ep.id} ep={ep} focusKey={`ep:${id}:${i}`} onPlay={(e) => onPlay(e, true)} />
          ))}
        </div>
      </div>
    </FocusContext.Provider>
  );
}
