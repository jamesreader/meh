import { FocusContext, useFocusable, type FocusableComponent } from "@noriginmedia/norigin-spatial-navigation";
import { useCallback } from "react";
import type { MediaItem } from "../api/types";
import { ROW_ATTR } from "../nav/browse";
import { pressIn } from "../nav/queue";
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
 * A focus container for a grid of `n` cells keyed `${gridKey}:${i}`. Navigation is index
 * arithmetic (nextFocusResolver), not geometry, so a thousand-title library costs nothing per key
 * press: Up/Down keep the column.
 */
export function useIndexGrid(gridKey: string, n: number, columns: number) {
  const resolver = useCallback(
    (direction: string, focusKey: string, siblings: FocusableComponent[]) => {
      const i = Number(focusKey.slice(gridKey.length + 1));
      let j: number;
      if (direction === "left") j = i % columns === 0 ? -1 : i - 1;
      else if (direction === "right") j = i % columns === columns - 1 || i + 1 >= n ? -1 : i + 1;
      else if (direction === "up") j = i - columns;
      else j = i + columns < n ? i + columns : Math.floor(i / columns) < Math.floor((n - 1) / columns) ? n - 1 : -1;
      if (j < 0) return null; // off the edge: let the parent (the tab bar above) take it
      const key = gridCardKey(gridKey, j);
      return siblings.find((s) => s.focusKey === key) ?? null;
    },
    [gridKey, n, columns],
  );
  return useFocusable<HTMLDivElement>({
    focusKey: `grid:${gridKey}`,
    trackChildren: true,
    saveLastFocusedChild: true,
    nextFocusResolver: resolver,
    measureChildrenLayout: false,
  });
}

/** A poster grid for whole libraries. */
export function Grid({ gridKey, items, columns, onPress, onFocusIndex }: Props) {
  const { ref, focusKey } = useIndexGrid(gridKey, items.length, columns);

  return (
    <FocusContext.Provider value={focusKey}>
      <div ref={ref} className="grid" {...ROW_ATTR} style={{ gridTemplateColumns: `repeat(${columns}, minmax(0, 1fr))` }}>
        {items.map((item, i) => (
          <Card key={item.id} item={item} focusKey={gridCardKey(gridKey, i)} onPress={pressIn(items, onPress)} block="nearest"
            onFocusItem={() => onFocusIndex?.(i)} mark={{ caption: true }} />
        ))}
      </div>
    </FocusContext.Provider>
  );
}
