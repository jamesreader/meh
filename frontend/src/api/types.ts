export interface MediaItem {
  source: "plex" | "youtube";
  id: string;
  type: string;
  title: string;
  subtitle: string;
  summary: string;
  year?: number | null;
  poster: string | null;
  still: string | null;
  backdrop: string | null;
  duration_ms: number;
  view_offset_ms: number;
  progress: number;
  watched: boolean;
}

export interface Hub {
  id: string;
  title: string;
  items: MediaItem[];
}

export type LinkState =
  | { state: "linked"; server: string | null }
  | { state: "pending"; code: string; url: string }
  | { state: "unlinked" };

export interface PlaybackEvent {
  type: "playback";
  state: "started" | "playing" | "paused" | "ended";
  id: string;
  title: string;
  position_ms: number;
  duration_ms: number;
  paused: boolean;
}

export type DaemonEvent =
  | PlaybackEvent
  | { type: "link"; state: "linked" | "expired" | "error"; server?: string; error?: string };
