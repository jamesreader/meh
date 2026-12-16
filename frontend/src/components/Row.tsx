import { FocusContext, useFocusable } from "@noriginmedia/norigin-spatial-navigation";
import type { ReactNode } from "react";
import type { MediaItem } from "../api/types";
import { Card, type CardVariant } from "./Card";

interface Props {
  rowKey: string;
  title: string;
  items: MediaItem[];
  onPress?: (item: MediaItem) => void;
  onFocusItem?: (item: MediaItem) => void;
  variant?: CardVariant;
  empty?: string;
  children?: ReactNode;
}

export function cardKey(rowKey: string, item: MediaItem): string {
  return `${rowKey}:${item.id}`;
}

/** A titled, horizontally scrolling row of cards. Remembers its last focused card. */
export function Row({ rowKey, title, items, onPress, onFocusItem, variant, empty, children }: Props) {
  const { ref, focusKey } = useFocusable<HTMLElement>({
    focusKey: `row:${rowKey}`,
    trackChildren: true,
    saveLastFocusedChild: true,
  });
  if (!items.length && !children && !empty) return null;

  return (
    <FocusContext.Provider value={focusKey}>
      <section ref={ref} className="row">
        <h2>{title}</h2>
        <div className={`row-track row-${variant ?? "poster"}`}>
          {children ??
            (items.length ? (
              items.map((item) => (
                <Card key={item.id} item={item} focusKey={cardKey(rowKey, item)} onPress={onPress ?? (() => undefined)}
                  onFocusItem={onFocusItem} variant={variant} />
              ))
            ) : (
              <p className="row-empty">{empty}</p>
            ))}
        </div>
      </section>
    </FocusContext.Provider>
  );
}
