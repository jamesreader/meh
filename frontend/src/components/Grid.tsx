import { FocusContext, useFocusable, type FocusableComponent } from "@noriginmedia/norigin-spatial-navigation";
import { useCallback } from "react";
import type { MediaItem } from "../api/types";
import { Card } from "./Card";

interface Props {
  gridKey: string;
  items: MediaItem[];
  columns: number;
  onPress: (item: MediaItem) => void;
  onFocusIndex?: (index: number) => void;
}

export const gridCardKey = (gridKey: string, i: number) => `${gridKey}:${i}`;

/**
 * A poster grid for whole libraries. Navigation is index arithmetic (nextFocusResolver), not
 * geometry, so a thousand-title library costs nothing per key press: Up/Down keep the column.
 */
export function Grid({ gridKey, items, columns, onPress, onFocusIndex }: Props) {
  const resolver = useCallback(
    (direction: string, focusKey: string, siblings: FocusableComponent[]) => {
      const i = Number(focusKey.slice(gridKey.length + 1));
      const n = items.length;
      let j: number;
      if (direction === "left") j = i % columns === 0 ? -1 : i - 1;
      else if (direction === "right") j = i % columns === columns - 1 || i + 1 >= n ? -1 : i + 1;
      else if (direction === "up") j = i - columns;
      else j = i + columns < n ? i + columns : Math.floor(i / columns) < Math.floor((n - 1) / columns) ? n - 1 : -1;
      if (j < 0) return null; // off the edge: let the parent (the tab bar above) take it
      const key = gridCardKey(gridKey, j);
      return siblings.find((s) => s.focusKey === key) ?? null;
    },
    [gridKey, items.length, columns],
  );
  const { ref, focusKey } = useFocusable<HTMLDivElement>({
    focusKey: `grid:${gridKey}`,
    trackChildren: true,
    saveLastFocusedChild: true,
    nextFocusResolver: resolver,
    measureChildrenLayout: false,
  });

  return (
    <FocusContext.Provider value={focusKey}>
      <div ref={ref} className="grid" style={{ gridTemplateColumns: `repeat(${columns}, 1fr)` }}>
        {items.map((item, i) => (
          <Card key={item.id} item={item} focusKey={gridCardKey(gridKey, i)} onPress={onPress} block="nearest"
            onFocusItem={() => onFocusIndex?.(i)} />
        ))}
      </div>
    </FocusContext.Provider>
  );
}
