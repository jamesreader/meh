import { FocusContext, useFocusable } from "@noriginmedia/norigin-spatial-navigation";
import type { Hub, MediaItem } from "../api/types";
import { Card } from "./Card";

interface Props {
  hub: Hub;
  onPress: (item: MediaItem) => void;
  onFocusItem: (item: MediaItem) => void;
}

export function cardKey(hub: Hub, item: MediaItem): string {
  return `${hub.id}:${item.id}`;
}

export function Row({ hub, onPress, onFocusItem }: Props) {
  // Remember the last focused card so Up/Down returns to the same column of each row.
  const { ref, focusKey } = useFocusable<HTMLElement>({
    focusKey: `row:${hub.id}`,
    trackChildren: true,
    saveLastFocusedChild: true,
  });

  return (
    <FocusContext.Provider value={focusKey}>
      <section ref={ref} className="row">
        <h2>{hub.title}</h2>
        <div className="row-track">
          {hub.items.map((item) => (
            <Card
              key={item.id}
              item={item}
              focusKey={cardKey(hub, item)}
              onPress={onPress}
              onFocusItem={onFocusItem}
            />
          ))}
        </div>
      </section>
    </FocusContext.Provider>
  );
}
