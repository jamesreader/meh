import { useState } from "react";
import type { MediaItem } from "../api/types";
import { useTile } from "../nav/browse";
import { ago, clock } from "../util";
import { isYouTubePlaceholder, youTubeFallback } from "./ytpic";

export type CardVariant = "poster" | "landscape";

interface Props {
  item: MediaItem;
  focusKey: string;
  onPress: (item: MediaItem) => void;
  /** Besides showing it at the top of the screen (useTile): a row loading more as focus nears its end. */
  onFocusItem?: (item: MediaItem) => void;
  onArrowPress?: (direction: string) => boolean;
  variant?: CardVariant;
  /** Scroll so the focused card sits in the middle (rows) or just into view (grids). */
  block?: ScrollLogicalPosition;
  /** A playlist's marks: its place in the order, watched ones dimmed, a flag ("Up next"), one Plex
   *  doesn't have drawn as a ghost; with a caption (title, year) under a poster. */
  mark?: { n?: number; dim?: boolean; flag?: string | null; ghost?: boolean; caption?: boolean };
  /** The lines under it, when not the usual ones (an episode: "3. Title", time left). */
  caption?: { title: string; sub: string };
}

export function Card({ item, focusKey, onPress, onFocusItem, onArrowPress, variant = "poster", block = "center", mark, caption }: Props) {
  const { ref, focused } = useTile({
    focusKey, onPress: () => onPress(item), hero: item, play: item, block, onArrowPress,
    onFocus: () => onFocusItem?.(item),
  });
  const pic = variant === "landscape" ? item.still ?? item.poster : item.poster;
  // pictures that didn't load: YouTube's next size, then the title instead
  const [broken, setBroken] = useState<string[]>([]);
  let img: string | null = pic ?? null;
  while (img && broken.includes(img)) img = youTubeFallback(img);
  const fail = (u: string) => setBroken((b) => (b.includes(u) ? b : [...b, u]));
  const unwatched = item.leaf_count && item.viewed_leaf_count != null ? item.leaf_count - item.viewed_leaf_count : 0;
  // a franchise: how many films, "3/4" when one isn't in the library
  const films = item.type === "franchise" && item.child_count ? { have: item.leaf_count ?? item.child_count, all: item.child_count } : null;

  return (
    <div className={`card-wrap card-${variant}${mark?.dim ? " card-dim" : ""}${mark?.ghost ? " card-ghost" : ""}`}
      onClick={() => onPress(item)}>
      <div ref={ref} className={`card${focused ? " focused" : ""}`} aria-label={item.title}>
        {img ? (
          <img src={img} alt="" loading="lazy" decoding="async" onError={() => fail(img)}
            onLoad={(e) => isYouTubePlaceholder(e.currentTarget) && fail(img)} />
        ) : (
          <div className="card-placeholder">{caption?.title ?? item.title}</div>
        )}
        {item.progress > 0 && (
          <div className="card-progress">
            <div style={{ width: `${Math.round(item.progress * 100)}%` }} />
          </div>
        )}
        {item.watched && !(item.progress > 0) && <div className="card-badge" aria-label="watched">✓</div>}
        {item.starred && <div className="card-star" aria-label="starred">★</div>}
        {mark?.n != null && <div className="card-order">{mark.n}</div>}
        {mark?.flag && <div className="card-flag">{mark.flag}</div>}
        {mark?.ghost && <div className="card-ghost-note">Not in your library</div>}
        {item.type === "video" && item.duration_ms > 0 && <div className="card-duration">{clock(item.duration_ms)}</div>}
        {item.type === "video" && item.timestamp ? <div className="card-posted">{ago(item.timestamp)}</div> : null}
        {films && (
          <div className="card-badge card-films" aria-label={`${films.have} of ${films.all} films in your library`}>
            {films.have === films.all ? films.all : `${films.have}/${films.all}`}
          </div>
        )}
        {!item.watched && unwatched > 0 && (item.type === "show" || item.type === "season") && (
          <div className="card-badge card-count" aria-label={`${unwatched} unwatched`}>{unwatched}</div>
        )}
      </div>
      {(caption || variant === "landscape" || mark?.caption) && (
        <div className="card-caption">
          <div className="card-caption-title">{caption?.title ?? item.title}</div>
          <div className="card-caption-sub">
            {caption?.sub ?? (variant === "poster" ? item.year ?? "" : item.type === "clip" ? item.extra_kind : item.subtitle.replace("  ", " · "))}
          </div>
        </div>
      )}
    </div>
  );
}
