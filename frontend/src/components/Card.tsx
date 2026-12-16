import { useFocusable } from "@noriginmedia/norigin-spatial-navigation";
import type { MediaItem } from "../api/types";
import { holdFocusedItem, scrollToFocus } from "../nav/focus";
import { clock } from "../util";

export type CardVariant = "poster" | "landscape";

interface Props {
  item: MediaItem;
  focusKey: string;
  onPress: (item: MediaItem) => void;
  onFocusItem?: (item: MediaItem) => void;
  variant?: CardVariant;
  /** Scroll so the focused card sits in the middle (rows) or just into view (grids). */
  block?: ScrollLogicalPosition;
}

export function Card({ item, focusKey, onPress, onFocusItem, variant = "poster", block = "center" }: Props) {
  const { ref, focused } = useFocusable<HTMLDivElement>({
    focusKey,
    onEnterPress: () => onPress(item),
    onFocus: (layout) => {
      holdFocusedItem(item, focusKey);
      scrollToFocus(layout.node, block);
      onFocusItem?.(item);
    },
  });
  const img = variant === "landscape" ? item.still ?? item.poster : item.poster;
  const unwatched = item.leaf_count && item.viewed_leaf_count != null ? item.leaf_count - item.viewed_leaf_count : 0;

  return (
    <div className={`card-wrap card-${variant}`} onClick={() => onPress(item)}>
      <div ref={ref} className={`card${focused ? " focused" : ""}`} aria-label={item.title}>
        {img ? (
          <img src={img} alt="" loading="lazy" decoding="async" />
        ) : (
          <div className="card-placeholder">{item.title}</div>
        )}
        {item.progress > 0 && (
          <div className="card-progress">
            <div style={{ width: `${Math.round(item.progress * 100)}%` }} />
          </div>
        )}
        {item.watched && <div className="card-badge" aria-label="watched">✓</div>}
        {item.type === "video" && item.duration_ms > 0 && <div className="card-duration">{clock(item.duration_ms)}</div>}
        {!item.watched && unwatched > 0 && (item.type === "show" || item.type === "season") && (
          <div className="card-badge card-count" aria-label={`${unwatched} unwatched`}>{unwatched}</div>
        )}
      </div>
      {variant === "landscape" && (
        <div className="card-caption">
          <div className="card-caption-title">{item.title}</div>
          <div className="card-caption-sub">{item.type === "clip" ? item.extra_kind : item.subtitle.replace("  ", " · ")}</div>
        </div>
      )}
    </div>
  );
}
