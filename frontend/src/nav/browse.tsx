import { useFocusable } from "@noriginmedia/norigin-spatial-navigation";
import { createContext, useContext, useEffect, useState } from "react";
import type { MediaItem } from "../api/types";
import { holdFocusedItem, scrollToFocus, useBackToMenu } from "./focus";

/**
 * What every browse screen (Home, a library, YouTube, Games, Search) shares, in one place
 * (2026-12-19, James: "shouldn't all rows have the same logic applied if the back logic only
 * exists in one place?"): its tiles, where Back goes from one, and the title and picture at the
 * top that follow focus. Before this, each screen kept its own list of row starts and its own
 * hero, and the rows one of them forgot (Home's YouTube row, Games' Big Picture, Trailer Park)
 * went wrong.
 */

/** A MediaItem from the few fields something that isn't one (a tile, a Get It result) has. */
export function itemOf(f: Partial<MediaItem> & Pick<MediaItem, "source" | "id" | "title">): MediaItem {
  return {
    type: "clip", subtitle: "", summary: "", poster: null, still: null, backdrop: null,
    duration_ms: 0, view_offset_ms: 0, progress: 0, watched: false, ...f,
  };
}

/** The screen's hero setter, for its tiles: a tile shows itself there when it gets focus. */
const HeroContext = createContext<((item: MediaItem) => void) | null>(null);
export const HeroProvider = HeroContext.Provider;

/** A row of tiles (Row, Grid): Back from deep in one goes to its first tile. */
export const ROW_ATTR = { "data-row": "" } as const;

/**
 * Every tile on a browse screen: a card, a Trailer Park or Big Picture tile, a channel, a person.
 * It scrolls into view, shows `hero` at the top of the screen, and the Play key plays `play`.
 */
export function useTile<E extends HTMLElement = HTMLDivElement>({ focusKey, onPress, hero, play, block = "center", onFocus, onArrowPress }: {
  focusKey: string;
  onPress: () => void;
  hero?: MediaItem;
  play?: MediaItem;
  block?: ScrollLogicalPosition;
  onFocus?: () => void;
  onArrowPress?: (direction: string) => boolean;
}) {
  const setHero = useContext(HeroContext);
  const f = useFocusable<E>({
    focusKey,
    onEnterPress: onPress,
    onArrowPress,
    onFocus: (layout) => {
      if (play) holdFocusedItem(play, focusKey);
      if (hero) setHero?.(hero);
      scrollToFocus(layout.node, block);
      onFocus?.();
    },
  });
  // how Back finds the start of this tile's row: the first tile in it (rowStart in focus.ts)
  useEffect(() => f.ref.current?.setAttribute("data-tile", focusKey), [f.ref, focusKey]);
  return f;
}

/**
 * A browse screen's focus and hero. Back: from deep in a row, to its start; from there, to `top`
 * if the screen has one (Search's keyboard); then to the screen's menu item, where the screen slides
 * back to its top and the hero shows `first` again. The hero is whatever tile last had focus.
 */
export function useBrowse(menuKey: string, { first, top, toTop }: { first?: MediaItem; top?: string; toTop?: () => void } = {}) {
  const [hero, setHero] = useState<MediaItem | undefined>();
  useBackToMenu(menuKey, { top, toTop, onMenu: () => setHero(undefined) });
  return { hero: hero ?? first, setHero, resetHero: () => setHero(undefined) };
}
