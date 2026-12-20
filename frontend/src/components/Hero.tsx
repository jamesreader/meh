import { useEffect, useState } from "react";
import { api } from "../api/client";
import type { MediaItem } from "../api/types";
import { ago, duration } from "../util";

/** The lead actors, text only (James). An episode gets its show's; fetched once focus settles. */
function useStarring(item: MediaItem | undefined): string[] {
  const id = item?.source === "plex" ? (item.type === "episode" && item.grandparent_id ? item.grandparent_id : item.id) : null;
  const [got, setGot] = useState<{ id: string; names: string[] } | null>(null);
  useEffect(() => {
    if (!id) return;
    let live = true;
    const t = window.setTimeout(() => {
      api.item(id).then((d) => live && setGot({ id, names: d.cast.slice(0, 4).map((p) => p.name) }), () => undefined);
    }, 250); // not for every card flown past
    return () => {
      live = false;
      window.clearTimeout(t);
    };
  }, [id]);
  return got?.id === id ? got.names : [];
}

/** The title block at the top of Home: follows whatever card has focus (its art is the Backdrop). */
export function Hero({ item }: { item: MediaItem | undefined }) {
  const starring = useStarring(item);
  if (!item) return <header className="hero" />;
  const left = item.duration_ms - item.view_offset_ms;
  return (
    <header className="hero">
      <div className="hero-text">
        <h1>{item.title}</h1>
        <div className="hero-meta">
          {item.subtitle && <span>{item.subtitle}</span>}
          {item.type === "video" && item.timestamp ? <span>{ago(item.timestamp)}</span> : null}
          {item.content_rating && <span className="pill">{item.content_rating}</span>}
          {item.duration_ms > 0 && (
            <span>{item.progress > 0 ? `${duration(left)} left` : duration(item.duration_ms)}</span>
          )}
        </div>
        <p>{item.summary}</p>
        {/* Always there, one line tall: the names arrive a moment after the focus moves, and the
            title and summary above must not jump when they do. They fade in rather than pop. */}
        <div className="hero-cast">
          {starring.length > 0 && <span key={starring.join()} className="hero-cast-names">{starring.join(", ")}</span>}
        </div>
      </div>
    </header>
  );
}
