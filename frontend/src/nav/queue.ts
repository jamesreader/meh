import type { MediaItem } from "../api/types";

/**
 * The row each YouTube video was last picked from (James, 2026-12-19: next and previous in the
 * player, and autoplay "like YouTube on the web"): Play sends it along, and mehd plays the videos
 * either side of this one in it. Rows and grids note it when a card is pressed (see `pressIn`).
 */
const rows = new Map<string, MediaItem[]>();

export function noteRow(items: MediaItem[], item: MediaItem): void {
  if (item.source !== "youtube") return;
  const videos = items.filter((it) => it.source === "youtube" && it.type === "video");
  if (videos.length > 1) rows.set(item.id, videos);
}

export function rowOf(id: string): MediaItem[] | undefined {
  return rows.get(id);
}

/** A row's or grid's onPress, noting the row first. */
export function pressIn(items: MediaItem[], onPress: (item: MediaItem) => void): (item: MediaItem) => void {
  return (item) => {
    noteRow(items, item);
    onPress(item);
  };
}
