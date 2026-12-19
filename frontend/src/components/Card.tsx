import { useFocusable } from "@noriginmedia/norigin-spatial-navigation";
import { useState } from "react";
import type { MediaItem } from "../api/types";
import { holdFocusedItem, scrollToFocus } from "../nav/focus";
import { clock } from "../util";
import { isYouTubePlaceholder, youTubeFallback } from "./ytpic";

export type CardVariant = "poster" | "landscape";

interface Props {
  item: MediaItem;
  focusKey: string;
  onPress: (item: MediaItem) => void;
  onFocusItem?: (item: MediaItem) => void;
  variant?: CardVariant;
  /** Scroll so the focused card sits in the middle (rows) or just into view (grids). */
  block?: ScrollLogicalPosition;
  /** A playlist's marks: its place in the order, watched ones dimmed, a flag ("Up next"), one Plex
   *  doesn't have drawn as a ghost; with a caption (title, year) under a poster. */
  mark?: { n?: number; dim?: boolean; flag?: string | null; ghost?: boolean; caption?: boolean };
}

export function Card({ item, focusKey, onPress, onFocusItem, variant = "poster", block = "center", mark }: Props) {
  const { ref, focused } = useFocusable<HTMLDivElement>({
    focusKey,
    onEnterPress: () => onPress(item),
    onFocus: (layout) => {
      holdFocusedItem(item, focusKey);
      scrollToFocus(layout.node, block);
      onFocusItem?.(item);
    },
  });
  const pic = variant === "landscape" ? item.still ?? item.poster : item.poster;
  // pictures that didn't load: YouTube's next size, then the title instead
  const [broken, setBroken] = useState<string[]>([]);
  let img: string | null = pic ?? null;
  while (img && broken.includes(img)) img = youTubeFallback(img);
  const fail = (u: string) => setBroken((b) => (b.includes(u) ? b : [...b, u]));
  const unwatched = item.leaf_count && item.viewed_leaf_count != null ? item.leaf_count - item.viewed_leaf_count : 0;

  return (
    <div className={`card-wrap card-${variant}${mark?.dim ? " card-dim" : ""}${mark?.ghost ? " card-ghost" : ""}`}
      onClick={() => onPress(item)}>
      <div ref={ref} className={`card${focused ? " focused" : ""}${mark?.flag ? " card-flagged" : ""}`} aria-label={item.title}>
        {img ? (
          <img src={img} alt="" loading="lazy" decoding="async" onError={() => fail(img)}
            onLoad={(e) => isYouTubePlaceholder(e.currentTarget) && fail(img)} />
        ) : (
          <div className="card-placeholder">{item.title}</div>
        )}
        {item.progress > 0 && (
          <div className="card-progress">
            <div style={{ width: `${Math.round(item.progress * 100)}%` }} />
          </div>
        )}
        {item.watched && <div className="card-badge" aria-label="watched">✓</div>}
        {mark?.n != null && <div className="card-order">{mark.n}</div>}
        {mark?.flag && <div className="card-flag">{mark.flag}</div>}
        {mark?.ghost && <div className="card-ghost-note">Not in your library</div>}
        {item.type === "video" && item.duration_ms > 0 && <div className="card-duration">{clock(item.duration_ms)}</div>}
        {!item.watched && unwatched > 0 && (item.type === "show" || item.type === "season") && (
          <div className="card-badge card-count" aria-label={`${unwatched} unwatched`}>{unwatched}</div>
        )}
      </div>
      {mark?.caption && variant === "poster" && (
        <div className="card-caption">
          <div className="card-caption-title">{item.title}</div>
          <div className="card-caption-sub">{item.year ?? ""}</div>
        </div>
      )}
      {variant === "landscape" && (
        <div className="card-caption">
          <div className="card-caption-title">{item.title}</div>
          <div className="card-caption-sub">{item.type === "clip" ? item.extra_kind : item.subtitle.replace("  ", " · ")}</div>
        </div>
      )}
    </div>
  );
}
