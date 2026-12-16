import type { Hub, MediaItem } from "./types";

// ?demo=1 renders the UI without a daemon or Plex, for layout work in any browser.
const item = (id: string, title: string, subtitle: string, progress = 0): MediaItem => ({
  source: "plex", id, type: "movie", title, subtitle, summary: "Demo item: no daemon running.",
  poster: null, still: null, backdrop: null, duration_ms: 7_200_000,
  view_offset_ms: progress * 7_200_000, progress, watched: false,
});

export const demoHubs: Hub[] = [
  { id: "home.continue", title: "Continue Watching", items: [
    item("d1", "Gran Turismo", "2023", 0.32), item("d2", "Homestead", "S1 · E3  Pilot", 0.6),
    item("d3", "Arrival", "2016", 0.1),
  ] },
  { id: "home.movies.recent", title: "Recently Added Movies", items: Array.from({ length: 14 }, (_, i) =>
    item(`m${i}`, `Movie ${i + 1}`, `${2010 + i}`)) },
  { id: "home.television.recent", title: "Recently Added TV", items: Array.from({ length: 10 }, (_, i) =>
    item(`t${i}`, `Show ${i + 1}`, `S${i + 1} · E1`)) },
];

export const isDemo = new URLSearchParams(location.search).has("demo");
