import { FocusContext, useFocusable } from "@noriginmedia/norigin-spatial-navigation";
import { useLayoutEffect, useRef, type ReactNode } from "react";
import type { MediaItem } from "../api/types";
import { ROW_ATTR } from "../nav/browse";
import { nudgeSlide, slideOffset, slideTo } from "../nav/slide";
import { Card, type CardVariant } from "./Card";
import { pressIn } from "../nav/queue";
import { Slide } from "./Slide";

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

/**
 * Cards added in front of (or taken from before) the one in view would slide it sideways under
 * him: keep the focused card, else the first one in view, where it was on screen. A whole new
 * list (another season) shares no card with the last: it shows from card `startAt` (the first,
 * or the one the screen is about), not from wherever the last list was slid to.
 */
export function useScrollAnchor(track: React.RefObject<HTMLDivElement | null>, items: MediaItem[], startAt = 0): void {
  const was = useRef<{ ids: string[]; lefts: number[] } | null>(null);
  useLayoutEffect(() => {
    const el = track.current;
    const content = el?.firstElementChild;
    if (!el || !content) return;
    const cards = Array.from(content.children) as HTMLElement[];
    const ids = items.map((it) => it.id);
    const prev = was.current;
    if (prev && cards.length === ids.length) {
      const focused = cards.findIndex((c) => c.querySelector(".focused"));
      // which card to hold still: the focused one, else the first one that was in view
      let id = focused >= 0 ? ids[focused] : undefined;
      if (id === undefined || !prev.ids.includes(id)) {
        const i = prev.lefts.findIndex((l) => l + 1 >= slideOffset(el)); // slid as before: old positions
        id = i >= 0 ? prev.ids[i] : undefined;
      }
      const before = id === undefined ? -1 : prev.ids.indexOf(id);
      const now = id === undefined ? -1 : ids.indexOf(id);
      if (before >= 0 && now >= 0) {
        const shift = cards[now].offsetLeft - prev.lefts[before];
        if (shift) nudgeSlide(el, shift);
      } else if (ids.length && !ids.some((i) => prev.ids.includes(i))) {
        const card = cards[Math.min(startAt, cards.length - 1)];
        const at = card.getBoundingClientRect().left - content.getBoundingClientRect().left;
        slideTo(el, at - (el.clientWidth - card.offsetWidth) / 2, false); // clamped: the first stays first
      }
    }
    was.current = { ids, lefts: cards.map((c) => c.offsetLeft) };
  }, [items]); // eslint-disable-line react-hooks/exhaustive-deps
}

/** A titled, horizontally scrolling row of cards. Remembers its last focused card. */
export function Row({ rowKey, title, items, onPress, onFocusItem, variant, empty, children }: Props) {
  const { ref, focusKey } = useFocusable<HTMLElement>({
    focusKey: `row:${rowKey}`,
    trackChildren: true,
    saveLastFocusedChild: true,
  });
  const track = useRef<HTMLDivElement>(null);
  useScrollAnchor(track, children ? [] : items);
  if (!items.length && !children && !empty) return null;

  return (
    <FocusContext.Provider value={focusKey}>
      <section ref={ref} className="row" {...ROW_ATTR}>
        <h2>{title}</h2>
        <Slide ref={track} className={`row-track row-${variant ?? "poster"}`} axis="x">
          {children ??
            (items.length ? (
              items.map((item) => (
                <Card key={item.id} item={item} focusKey={cardKey(rowKey, item)} onPress={pressIn(items, onPress ?? (() => undefined))}
                  onFocusItem={onFocusItem} variant={variant} />
              ))
            ) : (
              <p className="row-empty">{empty}</p>
            ))}
        </Slide>
      </section>
    </FocusContext.Provider>
  );
}
