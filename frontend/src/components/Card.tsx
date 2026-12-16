import { useFocusable } from "@noriginmedia/norigin-spatial-navigation";
import type { MediaItem } from "../api/types";

interface Props {
  item: MediaItem;
  focusKey: string;
  onPress: (item: MediaItem) => void;
  onFocusItem: (item: MediaItem) => void;
}

export function Card({ item, focusKey, onPress, onFocusItem }: Props) {
  const { ref, focused } = useFocusable<HTMLDivElement>({
    focusKey,
    onEnterPress: () => onPress(item),
    onFocus: (layout) => {
      layout.node.scrollIntoView({ behavior: "smooth", block: "center", inline: "nearest" });
      onFocusItem(item);
    },
  });

  return (
    <div ref={ref} className={`card${focused ? " focused" : ""}`} aria-label={item.title}>
      {item.poster ? (
        <img src={item.poster} alt="" loading="lazy" decoding="async" />
      ) : (
        <div className="card-placeholder">{item.title}</div>
      )}
      {item.progress > 0 && (
        <div className="card-progress">
          <div style={{ width: `${Math.round(item.progress * 100)}%` }} />
        </div>
      )}
      {item.watched && <div className="card-watched" aria-label="watched">✓</div>}
    </div>
  );
}
