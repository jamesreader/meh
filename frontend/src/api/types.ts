export interface MediaItem {
  source: "plex" | "youtube" | "reclinarr" | "steam";
  id: string;
  type: string; // movie, show, season, episode, clip (an extra), video (YouTube)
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
  /** A game on another PC (Steam Remote Play): its hostname, and whether it's up right now. */
  host?: string;
  online?: boolean;
  starred?: boolean; // a hand-picked YouTube row's video someone starred: it leads the row
  leaf_count?: number | null; // a show's episodes; a franchise's films in the library
  viewed_leaf_count?: number | null;
  child_count?: number | null; // a show's seasons; a franchise's films in all
  index?: number | null;
  parent_index?: number | null;
  episode_title?: string | null;
  parent_id?: string | null;
  grandparent_id?: string | null;
  content_rating?: string | null;
  extra_kind?: string;
  aired?: string | null; // YYYY-MM-DD
  channel?: string; // YouTube: who posted it
  timestamp?: number | null; // YouTube: when it was posted (Unix seconds); the card shows how long ago
  channel_id?: string | null;
}

export interface Track {
  id: number;
  kind: "audio" | "subtitle";
  label: string;
  language: string | null;
  forced: boolean;
  external: boolean;
  selected: boolean;
}

export interface Person {
  id: string | null;
  name: string;
  role?: string | null;
  photo: string | null;
}

export interface MediaFacts {
  resolution: string | null;
  video_codec: string | null;
  audio_codec: string | null;
  audio_channels: number | null;
  hdr: string | null;
  container?: string | null;
  bitrate_kbps?: number | null;
  size_bytes?: number | null;
}

export interface TitleDetail extends MediaItem {
  tagline: string | null;
  studio: string | null;
  originally_available: string | null;
  rating: number | null;
  genres: string[];
  directors: string[];
  cast: Person[];
  media: MediaFacts | null;
  audio_tracks: Track[];
  subtitle_tracks: Track[];
  on_deck: MediaItem | null;
  extras: MediaItem[];
  poster_large: string | null;
  /** The title's external-id key ("movie:tmdb:603"), when Plex knows one. */
  key?: string | null;
  /** Plex's id for what it matched the file to (plex://movie/…), for Fix match. */
  guid?: string | null;
  /** The film series a movie is part of (Radarr's TMDB collection), for the franchise page. */
  franchise?: FranchiseRef | null;
  /** Only when the copy is worth replacing. */
  quality?: CopyQuality | null;
}

/** What's wrong with the copy Plex has (mehd/quality.py): filmed in a cinema, or SD. */
export interface CopyQuality {
  kind: "cinema" | "sd";
  label: string; // "Cam", "Telesync", "Telecine", "Workprint", "Screener"; or "480p", "576p", "SD"
  upgrade: boolean; // Radarr has the movie: Upgrade can replace it
  downloading: number | null; // a better copy is downloading, 0-1
}

export interface FranchiseRef {
  id: string;
  title: string;
  count: number;
}

/** A film of a series: Plex's item, or (missing) one Plex doesn't have, keyed by its title key. */
export interface FranchiseFilm extends MediaItem {
  missing: boolean;
}

/** Every film of a series in release order, where he is in it, and all their extras. */
export interface Franchise {
  id: string;
  title: string;
  summary: string;
  poster: string | null;
  backdrop: string | null;
  years: [number, number] | null;
  films: FranchiseFilm[];
  in_library: number;
  watched: number;
  /** The film the playlist starts on: the one part-watched, else the one after the last watched. */
  next: number | null;
  next_reason: "resume" | "next" | "start" | "again" | "none";
  extras: { film_id: string; film: string; items: MediaItem[] }[];
}

export type ArtKind = "poster" | "art";

/** One poster or background Plex's agents offer for a title. */
export interface Artwork {
  id: string;
  image: string;
  selected: boolean;
  provider: string | null;
}

/** One of the things Plex thinks a file might be (Fix match). */
export interface MatchCandidate {
  guid: string;
  title: string;
  year: number | null;
  summary: string;
  image: string | null;
  current: boolean;
}

export interface MatchResults {
  current: string | null;
  items: MatchCandidate[];
}

export interface PersonPage {
  id: string;
  name: string;
  photo: string | null;
  bio: string | null;
  born?: string | null;
  birthplace?: string | null;
  died?: string | null;
  items: MediaItem[];
}

export interface Hub {
  id: string;
  title: string;
  items: MediaItem[];
  more?: boolean; // Plex has more of this row (Home pages it in as focus nears the end)
}

export interface Section {
  id: string;
  title: string;
  type: "movie" | "show";
}

export interface SectionPage {
  total: number;
  items: MediaItem[];
}

/** What a library can be grouped by (a Plex filter with a list of values). */
export type GroupAttr = "genre" | "decade" | "year" | "contentRating" | "resolution" | "network" | "studio" | "collection" | "country"
  | "franchise"; // MEH.'s own (Radarr's film series), not a Plex filter: a poster grid of the series

/** How one library is shown: Plex's sort, the Unwatched filter, and optional grouping into rows. */
export interface LibraryView {
  sort: string; // Plex sort key: titleSort, addedAt, originallyAvailableAt...
  desc: boolean;
  unwatched: boolean;
  group: GroupAttr | null;
}

/** What a screen's own Search looks in (2026-12-19): one library, YouTube, or his games. */
export type SearchScope =
  | { kind: "section"; id: string; title: string; type: "movie" | "show" }
  | { kind: "youtube" }
  | { kind: "games" };

export interface SearchResults {
  hubs: Hub[]; // Movies, Shows, Episodes
  people: Person[];
  get?: GetResult[]; // what Radarr/Sonarr could get (not in Plex)
  corrected?: string | null; // nothing for what was typed: these are for this title instead (a typo)
}

/** A movie or show Plex doesn't have, as Radarr or Sonarr found it. */
export interface GetResult {
  key: string; // movie:tmdb:438631
  kind: "movie" | "show";
  title: string;
  year: number | null;
  poster: string | null;
  in_arr: boolean; // already wanted or downloading
}

export type TitleStateName = "play" | "get" | "wanted" | "acquiring" | "almost" | "unavailable";

/** Where a title stands across Plex and Reclinarr: what the primary button should be. */
export interface TitleState {
  key: string;
  state: TitleStateName;
  id: string | null; // Plex rating key, once Plex has it
  arr_id?: number;
  progress?: number;
  eta?: string | null;
  stuck?: string | null; // acquiring, but Radarr/Sonarr won't file what came: that release's name
  release?: { date: string; label: string } | null;
  undo?: number;
  meta?: {
    title: string;
    year: number | null;
    summary: string;
    poster: string | null;
    backdrop: string | null;
    genres: string[];
    runtime_min: number | null;
    content_rating: string | null;
    studio: string | null;
    rating: number | null;
    seasons: number | null;
    trailer: string | null; // a YouTube video id
    status: string | null;
  };
}

export type TvMonitor = "all" | "latest" | "future";

export interface ReclinarrKindSettings {
  profile: number | null; // what Get It uses: pinned in Settings, else automatic
  root: string | null;
  auto_profile?: number | null; // what automatic picks (the library's most used; MorMedia)
  auto_root?: string | null;
  pinned_profile?: boolean;
  pinned_root?: boolean;
  profiles: { id: number; name: string }[];
  roots: { id: number; path: string; free_bytes: number | null }[];
}

export interface ReclinarrSettings {
  enabled: boolean;
  tv_monitor: TvMonitor;
  movie?: ReclinarrKindSettings;
  show?: ReclinarrKindSettings;
}

export interface SortOption { key: string; title: string }
export interface Letter { key: string; title: string; count: number }
export interface GroupValue { id: string; title: string }

export type LinkState =
  | { state: "linked"; server: string | null }
  | { state: "pending"; code: string; url: string }
  | { state: "unlinked" };

export interface PlayerTrack {
  id: number;
  label: string;
  language: string | null;
  forced: boolean;
  external: boolean;
  selected: boolean;
}

export interface PlayerTracks {
  audio: PlayerTrack[];
  subtitle: PlayerTrack[];
}

export interface Playing {
  id: string;
  title: string;
  item: MediaItem;
  position_ms: number;
  duration_ms: number;
  paused: boolean;
  ended: boolean;
  thumbs?: boolean; // Plex has preview thumbnails for this file
  markers?: Marker[]; // intro and credits (Plex Pass detection), for Skip
  next?: MediaItem | null; // the episode after this one
  previous?: MediaItem | null; // the episode before, or the video before in its row: the player's Previous
  continuing?: boolean; // ending, and the next episode starts right after
  transcoding?: boolean; // direct play failed: Plex is converting it
  trailer_park?: ParkView; // Trailer Park is on
  loading?: boolean; // no picture yet: the loading screen is up
  error?: string | null; // why mpv gave up on the file
}

/** What the trailer playing now is for, and what the one button does. */
export interface ParkMatch {
  key: string | null;
  state: TitleStateName;
  id: string | null;
  title: string;
  year: number | null;
}
export interface ParkView {
  channel: string;
  channel_title: string;
  match: ParkMatch | null;
  left: number;
}
export interface TrailerChannel {
  id: string;
  title: string;
  thumb?: string | null; // a trailer from the channel's own search (mehd redirects to it)
}

export interface YouTubeStatus {
  available: boolean;
  signed_in: boolean; // Google sign-in: like, subscribe, playlists
  can_sign_in: boolean; // MEH_GOOGLE_CLIENT_ID is set on the box
  account: { name: string | null } | null;
  feeds: boolean; // his own feeds (cookies file)
  linking: boolean;
  sponsorblock: SponsorBlock;
}
/** A movie on its way to the Google Drive folder. */
export interface Sending {
  id: string;
  title: string;
  state: "waiting" | "sending" | "sent" | "failed";
  size: number;
  progress: number;
  left_s: number | null;
  error: string | null;
}
export interface SendStatus {
  available: boolean; // MEH_SEND_TO is set on the box
  connected: boolean;
  to: string | null; // "Dad"
  folder: string | null;
  account: string | null;
  linking: boolean;
  items: Sending[];
}
export interface YouTubeRow {
  id: string;
  title: string;
  items: MediaItem[];
}
export interface YouTubeChannel {
  id: string;
  title: string;
  thumb: string | null;
}
export interface YouTubePlaylist {
  id: string;
  title: string;
  count: number;
}
export interface YouTubeHome extends YouTubeStatus {
  rows: YouTubeRow[];
  trailer_park: TrailerChannel[];
  channels: YouTubeChannel[]; // his subscriptions (Google sign-in)
  playlists: YouTubePlaylist[];
}
export interface VideoState {
  saved: boolean;
  signed_in: boolean;
  rating?: "like" | "dislike" | "none";
  subscribed?: boolean;
  list?: string | null; // the hand-picked row it's in: the player offers Star
  starred?: boolean;
}
export type SponsorBlock = "off" | "button" | "auto";

/** /api/health/full: each part of MEH. and what it depends on. */
/** The TV's picture, set through its own menu (mehd/tv/picture.py). values: what MEH. last set. */
export interface TvPicture {
  available: boolean;
  values: { backlight?: number; brightness?: number; screen?: "darkest" | "brightest" };
  presets: Record<string, { backlight?: number; brightness?: number }>;
  busy: boolean;
}

export type PictureChange =
  | { backlight?: number; brightness?: number; screen?: "darkest" | "brightest" }
  | { preset: string }
  | { step: "backlight" | "brightness"; delta: number }
  | { save_as: string };

export interface Health {
  ok: boolean;
  version: string;
  build: string | null; // the commit deployed
  uptime_s: number;
  memory_mb: number;
  free_gb: number;
  player: { connected: boolean; embedded: boolean; playing: boolean };
  checks: Record<string, { ok: boolean; ms: number; error?: string; [k: string]: unknown }>;
  problems: { t: number; level: string; where: string; what: string }[];
}

/** Voice: is it set up, and the voice remote's talk button. */
export interface VoiceStatus {
  available: boolean; // a speech-to-text server is configured
  understands: boolean; // the local LLM is there for anything past the everyday commands
  busy: boolean;
  talk: { key: number | null; label: string | null; learning: boolean };
}
/** Where a voice command sends the UI. */
export type VoiceGo =
  | { name: "home" }
  | { name: "back" }
  | { name: "youtube" }
  | { name: "title"; id: string }
  | { name: "search"; query: string }
  | { name: "screensaver" };

/** One picture in the screensaver: a title's background art. */
export interface Slide {
  id: string;
  title: string;
  year: number | null;
  type: string;
  backdrop: string;
}

/** One movie Match check thinks Plex has matched wrong (or can't tell). */
export interface MatchFinding {
  id: string;
  title: string;
  year: number | null;
  guid: string | null;
  poster: string | null;
  folder: string;
  file: string;
  name: string; // what the file says it is
  file_year: number | null;
  severity: "wrong" | "doubtful";
  reason: string;
  want: { search: string; title: string | null; year: number | null } | null; // what Fix sets it to
  llm?: string | null; // the local LLM's one-line take
}
export interface MatchReport {
  ran_at: number | null;
  checked: number;
  findings: MatchFinding[];
  fixed: { id: string; title: string; year: number | null; to: { title: string | null; year: number | null } }[];
  running: boolean;
  autofix: boolean;
}

/** Where Plex found an intro or the credits. `final`: the credits run to the end of the file. */
export interface Marker {
  type: "intro" | "credits" | "sponsor"; // sponsor: SponsorBlock, on YouTube videos
  category?: string;
  start_ms: number;
  end_ms: number;
  final: boolean;
}

/** Skip shows a second early, and not for the last second (mehd's SKIP_LEAD_MS). */
export function markerAt(p: { position_ms: number; markers?: Marker[] }): Marker | null {
  return p.markers?.find((m) => m.start_ms - 1000 <= p.position_ms && p.position_ms < m.end_ms - 1000) ?? null;
}

export interface Settings {
  taglines: boolean;
  menu: "side" | "top";
  subtitle_languages: string[];
  match_frame_rate: boolean;
  audio_passthrough: Passthrough;
  audio_channels: Channels;
  sponsorblock: SponsorBlock;
  youtube_autoplay?: boolean; // the next video in the row starts when one ends
  screensaver: boolean;
  screensaver_minutes: number;
  screensaver_opens?: boolean; // OK on the screensaver opens the title it shows (else it only wakes it)
  animations: boolean;
  held_pace: HeldPace;
  switch: { key: number | null; label: string | null; learning: boolean };
  /** Games in the menu (Steam's Big Picture): shown when Steam is installed and he's turned it on. */
  games?: { enabled: boolean; installed: boolean; installing: string | null };
  /** A game controller as the remote in MEH. (and turning one on wakes the TV). */
  pad?: { enabled: boolean; connected: string[] };
  /** The voice reply said out loud too (needs a speech server, MEH_TTS_URL). */
  spoken_replies?: { enabled: boolean; available: boolean };
  /** The TV off after this long with nothing playing (0: never). */
  tv_sleep_minutes?: number;
  /** The TV's Night picture from this time while something plays. */
  night_dim?: NightDim;
}
/** One of his other PCs, with the games Steam can stream from it. */
export interface GameHost {
  id: string;
  hostname: string;
  online: boolean;
  busy: boolean;
  items: MediaItem[];
}
export interface SteamGames {
  items: MediaItem[];
  hosts?: GameHost[];
  signed_in: boolean;
}
export type NightDim = "off" | "22:00" | "23:00" | "00:00" | "01:00";
export type Passthrough = "off" | "dd" | "ddp";
export type HeldPace = "slow" | "steady" | "quick" | "speedup";
export type Channels = "auto" | "stereo" | "5.1" | "7.1";
export type SettingsPatch = Partial<Pick<Settings, "taglines" | "menu" | "match_frame_rate" | "audio_passthrough" | "audio_channels" | "sponsorblock" | "youtube_autoplay" | "screensaver" | "screensaver_minutes" | "screensaver_opens" | "animations" | "held_pace">> & {
  switch_key?: number | null;
  games?: boolean;
  pad_remote?: boolean;
  spoken_replies?: boolean;
  tv_sleep_minutes?: number;
  night_dim?: NightDim;
};

export interface SwitchStatus {
  available: boolean;
  front: "plex" | "meh" | "mpv" | null;
  running: string[];
  key: number | null;
  label: string | null;
}

export interface PlaybackEvent extends Playing {
  type: "playback";
  // loading: mehd has the item, mpv doesn't have the file yet. ready: the first real frame, or the
  // picture moving again after a seek or a stall (buffering).
  // upgraded: a better copy landed mid-movie and it carries on in that one (note: "Now in 4K.")
  state: "loading" | "started" | "ready" | "buffering" | "playing" | "paused" | "stopping" | "ended" | "transcoding" | "upgraded";
  why?: "seek" | "cache" | "upgrade";
  note?: string;
}

export type DaemonEvent =
  | PlaybackEvent
  | ({ type: "tracks"; id: string } & PlayerTracks)
  | { type: "link"; state: "linked" | "pending" | "expired" | "error"; server?: string; code?: string; error?: string }
  | ({ type: "settings" } & Settings)
  | { type: "switch"; front: string | null }
  | { type: "rebooting" }
  | { type: "pad"; state: "connected"; name: string }
  | { type: "tv-sleep"; in_s: number }
  | { type: "steam-install"; state: "installing" | "done" | "failed"; step?: string; error?: string }
  | { type: "switch-learn"; key: number | null; label: string | null; error: string | null }
  | { type: "ui"; show: "player" | "video" }
  | { type: "arrival"; key: string; id: string; title: string }
  | { type: "library" } // Plex's library changed (new, finished or removed items, a scan done)
  | { type: "voice"; state: "listening"; level: number }
  | { type: "voice"; state: "thinking"; heard: string | null; doing?: string }
  | { type: "voice"; state: "done"; heard: string; reply: string; go: VoiceGo | null }
  | { type: "voice"; state: "error"; reply: string; heard?: string | null }
  | { type: "talk-learn"; key: number | null; label: string | null; error: string | null }
  | { type: "matchcheck"; state: "done"; checked: number; wrong: number; doubtful: number; fixed: number }
  | ({ type: "youtube-link"; state: "linked" | "expired" | "denied" } & YouTubeStatus)
  | ({ type: "send"; done: { title: string; state: "sent" | "failed"; error: string | null } | null } & SendStatus)
  | ({ type: "send-link"; state: "linked" | "expired" | "denied" } & SendStatus);
