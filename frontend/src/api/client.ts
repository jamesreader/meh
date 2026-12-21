import { useEffect, useRef, useSyncExternalStore } from "react";
import { demoApi, isDemo } from "./demo";
import { report } from "../nav/idle";
import type {
  ArtKind, Artwork, DaemonEvent, Franchise, GroupAttr, GroupValue, Health, Hub, Letter, LibraryView, LinkState, MatchReport, MatchResults, MediaItem, PersonPage, PictureChange, PlayerTracks, Playing, ReclinarrSettings, SearchResults, Section, SectionPage, SendStatus, Settings, SettingsPatch, Slide, SortOption, SteamGames, SwitchStatus, TitleDetail, TitleState, TvMonitor, TvPicture, VideoState, VoiceStatus, YouTubeHome, YouTubePlaylist, YouTubeRow, YouTubeStatus,
} from "./types";

export class ApiError extends Error {
  /** `detail`: mehd's own words for what went wrong (FastAPI's {"detail": "..."}), when it said */
  constructor(public status: number, message: string, public detail?: string) {
    super(message);
  }
}

const sleep = (ms: number) => new Promise((r) => setTimeout(r, ms));
const RETRY_FOR_MS = 20_000; // a mehd restart (a deploy) takes a few seconds

/**
 * One request to mehd. A read that can't reach mehd (it's restarting) tries again quietly for a
 * while instead of failing on screen, and one that gets a 502 (mehd's own upstream call cut short
 * by the restart, say) tries once more: a restart alone never moves the UI. Writes aren't retried:
 * mehd may have done them.
 */
async function call<T>(path: string, init?: RequestInit): Promise<T> {
  const method = init?.method ?? "GET";
  const until = Date.now() + RETRY_FOR_MS;
  let wait = 300;
  let again502 = method === "GET";
  for (;;) {
    let r: Response;
    try {
      r = await fetch(path, init);
    } catch (e) {
      if (method !== "GET" || Date.now() > until) throw e;
      await sleep(wait);
      wait = Math.min(wait * 2, 3000);
      continue;
    }
    if (r.status === 502 && again502) {
      again502 = false;
      await sleep(1500);
      continue;
    }
    if (!r.ok) {
      const detail = await r.json().then((j) => j?.detail, () => undefined);
      throw new ApiError(r.status, `${method} ${path}: ${r.status}`, typeof detail === "string" ? detail : undefined);
    }
    return r.json() as Promise<T>;
  }
}

const json = (method: string, body: unknown): RequestInit => ({
  method,
  headers: { "Content-Type": "application/json" },
  body: JSON.stringify(body),
});

// Library reads are cached for a minute so Back is instant; anything that changes watch state clears it.
const cache = new Map<string, { at: number; value: Promise<unknown> }>();
const TTL_MS = 60_000;

function cached<T>(path: string, fresh = false): Promise<T> {
  const hit = cache.get(path);
  if (!fresh && hit && Date.now() - hit.at < TTL_MS) return hit.value as Promise<T>;
  const value = call<T>(path);
  cache.set(path, { at: Date.now(), value });
  value.catch(() => cache.delete(path));
  return value;
}

// Bumped whenever cached data goes stale; screens that show watch state reload when it changes.
let dataVersion = 0;
const versionListeners = new Set<() => void>();

let lastChange: "watch" | "library" = "watch";

/** Cached data is stale. "library": Plex got (or lost) something, nothing he did: screens reload
 *  quietly, adding what's new without reshuffling what's on screen. */
export function invalidate(kind: "watch" | "library" = "watch"): void {
  lastChange = kind;
  cache.clear();
  dataVersion++;
  versionListeners.forEach((l) => l());
}

/** Changes after anything that changes watch state (playback ended, marked watched): reload on it. */
/** What the last invalidate() was for. */
export const lastDataChange = (): "watch" | "library" => lastChange;

export function useDataVersion(): number {
  return useSyncExternalStore(
    (l) => (versionListeners.add(l), () => versionListeners.delete(l)),
    () => dataVersion,
  );
}

const enc = encodeURIComponent;

export const liveApi = {
  linkStatus: () => call<LinkState>("/api/plex/link"),
  startLink: () => call<LinkState>("/api/plex/link", { method: "POST" }),
  home: () => cached<{ hubs: Hub[] }>("/api/plex/home"),
  homeRow: (id: string, start: number, size = 40) =>
    call<{ items: MediaItem[]; more: boolean }>(`/api/plex/home/${enc(id)}?start=${start}&size=${size}`),
  sections: () => cached<{ sections: Section[] }>("/api/plex/sections"),
  sectionItems: (id: string, start: number, size: number, view?: Omit<LibraryView, "group">, group?: { attr: GroupAttr; value: string }) => {
    const q = new URLSearchParams({ start: `${start}`, size: `${size}` });
    if (view) {
      q.set("sort", view.sort);
      if (view.desc) q.set("desc", "true");
      if (view.unwatched) q.set("unwatched", "true");
    }
    if (group) {
      q.set("group", group.attr);
      q.set("value", group.value);
    }
    return cached<SectionPage>(`/api/plex/sections/${enc(id)}/items?${q}`);
  },
  search: (q: string, section?: { id: string; type: "movie" | "show" }) => cached<SearchResults>(
    `/api/search?q=${enc(q)}${section ? `&section=${enc(section.id)}&kind=${section.type}` : ""}`),
  titleState: (key: string) => call<TitleState>(`/api/titles/${enc(key)}`),
  getIt: async (key: string, monitor?: TvMonitor) => {
    const r = await call<TitleState>(`/api/titles/${enc(key)}/get`, json("POST", monitor ? { monitor } : {}));
    invalidate();
    return r;
  },
  /** the copy that came is stuck: drop it and look for another */
  retryGet: (key: string) => call<TitleState>(`/api/titles/${enc(key)}/retry`, { method: "POST" }),
  /** Upgrade on the title page: Radarr looks for a better copy (`profile`: the quality profile it uses) */
  upgrade: async (key: string) => {
    const r = await call<{ profile: string; changed: boolean }>(`/api/titles/${enc(key)}/upgrade`, json("POST", {}));
    invalidate();
    return r;
  },
  undoGet: async (key: string) => {
    const r = await call<{ ok: boolean }>(`/api/titles/${enc(key)}/get`, { method: "DELETE" });
    invalidate();
    return r;
  },
  reclinarr: () => call<ReclinarrSettings>("/api/reclinarr"),
  /** null on a profile or folder: back to automatic */
  patchReclinarr: (patch: Partial<{ movie_profile: number | null; movie_root: string | null; show_profile: number | null; show_root: string | null; tv_monitor: TvMonitor }>) =>
    call<ReclinarrSettings>("/api/reclinarr", json("PATCH", patch)),
  sectionSorts: (id: string) => cached<{ sorts: SortOption[] }>(`/api/plex/sections/${enc(id)}/sorts`),
  sectionLetters: (id: string, unwatched: boolean) =>
    cached<{ letters: Letter[] }>(`/api/plex/sections/${enc(id)}/letters${unwatched ? "?unwatched=true" : ""}`),
  sectionGroups: (id: string, attr: GroupAttr) => cached<{ groups: GroupValue[] }>(`/api/plex/sections/${enc(id)}/groups/${attr}`),
  /** fresh: skip the cache (the title page watching an upgrade download) */
  item: (id: string, fresh = false) => cached<TitleDetail>(`/api/plex/items/${enc(id)}`, fresh),
  children: (id: string) => cached<{ items: MediaItem[] }>(`/api/plex/items/${enc(id)}/children`),
  related: (id: string) => cached<{ hubs: Hub[] }>(`/api/plex/items/${enc(id)}/related`),
  franchise: (id: string) => cached<Franchise>(`/api/franchises/${enc(id)}`),
  franchises: () => cached<{ items: MediaItem[] }>("/api/franchises"),
  person: (id: string, name: string) => cached<PersonPage>(`/api/plex/people/${enc(id)}?name=${enc(name)}`),
  setWatched: async (id: string, watched: boolean) => {
    const r = await call<{ ok: boolean }>(`/api/plex/items/${enc(id)}/watched`, { method: watched ? "POST" : "DELETE" });
    invalidate();
    return r;
  },
  artwork: (id: string, kind: ArtKind) => call<{ items: Artwork[] }>(`/api/plex/items/${enc(id)}/artwork?kind=${kind}`),
  setArtwork: async (id: string, kind: ArtKind, artId: string) => {
    const r = await call<{ ok: boolean }>(`/api/plex/items/${enc(id)}/artwork`, json("PUT", { kind, id: artId }));
    invalidate();
    return r;
  },
  matches: (id: string, title: string, year: number | null) => {
    const q = new URLSearchParams({ title });
    if (year) q.set("year", `${year}`);
    return call<MatchResults>(`/api/plex/items/${enc(id)}/matches?${q}`);
  },
  fixMatch: async (id: string, guid: string, title: string, year: number | null) => {
    const r = await call<{ ok: boolean; refreshed: boolean }>(`/api/plex/items/${enc(id)}/match`, json("PUT", { guid, title, year }));
    invalidate();
    return r;
  },
  play: (id: string, resume = true) => call<{ ok: boolean; playing: Playing }>("/api/play", json("POST", { source: "plex", id, resume })),
  playing: () => call<{ playing: Playing | null }>("/api/player"),
  youtube: () => call<YouTubeStatus>("/api/youtube"),
  youtubeHome: () => cached<YouTubeHome>("/api/youtube/home"),
  youtubeSearch: (q: string, newest = false) => cached<{ items: MediaItem[] }>(`/api/youtube/search?q=${enc(q)}${newest ? "&newest=true" : ""}`),
  youtubeLists: (place: "home" | "youtube" = "home") => cached<{ rows: YouTubeRow[] }>(`/api/youtube/lists?place=${place}`),
  youtubeAbout: (title: string, year: number | null | undefined, kind: "movie" | "show") =>
    cached<{ items: MediaItem[] }>(`/api/youtube/about?title=${enc(title)}&kind=${kind}${year ? `&year=${year}` : ""}`),
  youtubePerson: (name: string) => cached<{ items: MediaItem[] }>(`/api/youtube/person?name=${enc(name)}`),
  youtubeChannel: (id: string) => cached<{ items: MediaItem[] }>(
    id.startsWith("UC") ? `/api/youtube/channel/${enc(id)}` : `/api/youtube/playlist/${enc(id)}`),
  youtubePlaylists: () => call<{ items: YouTubePlaylist[] }>("/api/youtube/playlists"),
  saveToPlaylist: (playlistId: string, video: MediaItem) =>
    call<{ ok: boolean }>(`/api/youtube/playlists/${enc(playlistId)}`, json("POST", { id: video.id })),
  // `queue`: the row it was picked from, for the player's Next and Previous and autoplay
  playVideo: (video: MediaItem, queue?: MediaItem[]) =>
    call<{ ok: boolean; playing: Playing }>("/api/youtube/play", json("POST", { id: video.id, video, queue })),
  videoState: (id: string) => call<VideoState>(`/api/youtube/video/${enc(id)}`),
  saveForLater: async (video: MediaItem, on: boolean) => {
    const r = on ? await call<{ saved: boolean }>("/api/youtube/later", json("POST", { id: video.id, video }))
      : await call<{ saved: boolean }>(`/api/youtube/later/${enc(video.id)}`, { method: "DELETE" });
    invalidate();
    return r;
  },
  /** a hand-picked row's video: starred ones lead the row */
  starVideo: async (id: string, on: boolean) => {
    const r = await call<{ starred: boolean; list: string }>(`/api/youtube/video/${enc(id)}/star`, json("POST", { on }));
    invalidate();
    return r;
  },
  rateVideo: (id: string, rating: "like" | "none") => call<{ rating: string }>(`/api/youtube/video/${enc(id)}/rate`, json("POST", { rating })),
  subscribe: (channelId: string, on: boolean) =>
    call<{ subscribed: boolean }>(`/api/youtube/channel/${enc(channelId)}/subscribe`, json("POST", { on })),
  youtubeLink: () => call<{ code: string; url: string; expires_in: number }>("/api/youtube/link", { method: "POST" }),
  youtubeUnlink: () => call<YouTubeStatus>("/api/youtube/link", { method: "DELETE" }),
  sends: () => call<SendStatus>("/api/send"),
  send: (id: string) => call<SendStatus>(`/api/send/${enc(id)}`, { method: "POST" }),
  sendCancel: (id: string) => call<SendStatus>(`/api/send/${enc(id)}`, { method: "DELETE" }),
  sendLink: () => call<{ code: string; url: string; expires_in: number }>("/api/send/link", { method: "POST" }),
  sendUnlink: () => call<SendStatus>("/api/send/link", { method: "DELETE" }),
  health: () => call<Health>("/api/health/full"),
  voice: () => call<VoiceStatus>("/api/voice"),
  screensaver: () => call<{ slides: Slide[] }>("/api/screensaver"),
  tvPicture: () => call<TvPicture>("/api/tv/picture"),
  changePicture: (c: PictureChange) => call<TvPicture>("/api/tv/picture", json("POST", c)),
  voiceListen: () => call<VoiceStatus>("/api/voice/listen", { method: "POST" }),
  voiceStop: () => call<VoiceStatus>("/api/voice/stop", { method: "POST" }),
  voiceSay: (text: string) => call<{ reply: string }>("/api/voice/say", json("POST", { text })),
  /** Who's on screen: the answer comes as a voice answer (bubble, and said out loud when that's on) */
  who: () => call<{ reply: string }>("/api/player/who", json("POST", {})),
  learnTalk: () => call<VoiceStatus>("/api/voice/learn", { method: "POST" }),
  cancelTalkLearn: () => call<VoiceStatus>("/api/voice/learn", { method: "DELETE" }),
  clearTalkKey: () => call<VoiceStatus>("/api/voice/key", { method: "DELETE" }),
  matchReport: () => call<MatchReport>("/api/matchcheck"),
  runMatchCheck: (full = false) => call<{ running: boolean }>(`/api/matchcheck/run${full ? "?full=true" : ""}`, { method: "POST" }),
  fixFinding: async (id: string) => {
    const r = await call<{ ok: boolean }>(`/api/matchcheck/${enc(id)}/fix`, { method: "POST" });
    invalidate();
    return r;
  },
  dismissFinding: (id: string) => call<{ ok: boolean }>(`/api/matchcheck/${enc(id)}/dismiss`, { method: "POST" }),
  setMatchAutofix: (autofix: boolean) => call<MatchReport>("/api/matchcheck", json("PATCH", { autofix })),
  trailerPark: (channel: string) => call<{ ok: boolean; playing: Playing }>("/api/trailerpark", json("POST", { channel })),
  nextTrailer: () => call<{ ok: boolean }>("/api/trailerpark/skip", { method: "POST" }),
  player: (action: "pause" | "stop" | "back30" | "fwd30" | "back10" | "fwd10" | "front" | "skip" | "next" | "previous") =>
    call<{ ok: boolean }>(`/api/player/${action}`, { method: "POST" }),
  seekTo: (positionMs: number) => call<{ ok: boolean }>("/api/player/seek", json("POST", { position_ms: Math.round(positionMs) })),
  tracks: () => call<PlayerTracks>("/api/player/tracks"),
  setTrack: (kind: "audio" | "subtitle", id: number | null) => call<PlayerTracks>("/api/player/tracks", json("POST", { kind, id })),
  settings: () => call<Settings>("/api/settings"),
  patchSettings: (patch: SettingsPatch) =>
    call<Settings>("/api/settings", json("PATCH", patch)),
  switchStatus: () => call<SwitchStatus>("/api/switch"),
  flip: () => call<{ front: string | null }>("/api/switch", { method: "POST" }),
  reboot: () => call<{ ok: boolean }>("/api/system/reboot", { method: "POST" }),
  installSteam: () => call<{ state: "installing" | "installed" }>("/api/steam/install", { method: "POST" }),
  steamGames: () => call<SteamGames>("/api/steam/games"),
  playGame: (appid: string) => call<{ launched: "launching" | "starting" }>(`/api/steam/games/${appid}`, { method: "POST" }),
  openSteam: () => call<{ opened: "shown" | "opening" | "starting" }>("/api/steam", { method: "POST" }),
  learnSwitch: () => call<Settings>("/api/switch/learn", { method: "POST" }),
  cancelLearn: () => call<Settings>("/api/switch/learn", { method: "DELETE" }),
};

export type Api = typeof liveApi;
export const api: Api = isDemo ? demoApi : liveApi;

type Listener = (e: DaemonEvent) => void;
const listeners = new Set<Listener>();

/** Lets the demo fake daemon events (playback start/end) through the same path as the WebSocket. */
export function dispatchEvent(e: DaemonEvent): void {
  listeners.forEach((l) => l(e));
}

/** Daemon events over one shared WebSocket, reconnecting with backoff. */
export function useDaemonEvents(onEvent: Listener): void {
  const ref = useRef(onEvent);
  ref.current = onEvent;
  useEffect(() => {
    const l: Listener = (e) => ref.current(e);
    listeners.add(l);
    return () => {
      listeners.delete(l);
    };
  }, []);
}

/** The UI bundle this page loaded; null on the Vite dev server. */
const loadedBundle =
  document.querySelector<HTMLScriptElement>('script[src*="/assets/index-"]')?.getAttribute("src") ?? null;

/** A deploy restarts mehd, so the socket reconnects. If mehd now serves a different UI bundle,
 *  reload the page once nobody is using it (mehd's /api/idle: nothing playing, and no press for 5
 *  minutes, the screensaver up, or the TV off). The page comes back where it was (nav/router.tsx
 *  keeps the screens, focus and search text across a reload). A deploy that only changed the
 *  daemon serves the same bundle and doesn't reload anything. */
async function reloadIfNewUi(): Promise<void> {
  if (!loadedBundle) return;
  const html = await fetch("/", { cache: "no-store" })
    .then((r) => r.text())
    .catch(() => "");
  const served = /\/assets\/index-[^"']+\.js/.exec(html)?.[0];
  if (!served || served === loadedBundle) return;
  const whenIdle = async () => {
    await report(true); // first, so mehd knows how long since the last press
    const i = await fetch("/api/idle", { cache: "no-store" })
      .then((r) => r.json() as Promise<{ idle: boolean }>)
      .catch(() => null);
    if (i?.idle) location.reload();
    else setTimeout(() => void whenIdle(), 30_000);
  };
  await sleep(1000);
  await whenIdle();
}

let socketStarted = false;
export function startEventSocket(): void {
  if (socketStarted || isDemo) return;
  socketStarted = true;
  let delay = 500;
  let opened = false;
  const connect = () => {
    const proto = location.protocol === "https:" ? "wss" : "ws";
    const ws = new WebSocket(`${proto}://${location.host}/api/events`);
    ws.onopen = () => {
      delay = 500;
      void report(true); // a restarted mehd starts out assuming someone just pressed something
      if (opened) void reloadIfNewUi();
      opened = true;
    };
    ws.onmessage = (m) => dispatchEvent(JSON.parse(m.data) as DaemonEvent);
    ws.onclose = () => setTimeout(connect, (delay = Math.min(delay * 2, 10_000)));
  };
  connect();
}
