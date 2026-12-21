import type { Api } from "./client";
import { markerAt } from "./types";
import { ApiError, dispatchEvent } from "./client";
import type {
  Sending, SendStatus,
  ArtKind, CopyQuality, Franchise, FranchiseFilm, GetResult, GroupAttr, Hub, LibraryView, MatchReport, MatchResults, MediaItem, ParkView, PersonPage, PlayerTracks, Playing, ReclinarrKindSettings, ReclinarrSettings, Section, Settings, TitleDetail, TitleState, Track, TvMonitor, TvPicture, VideoState, VoiceStatus, YouTubeStatus,
} from "./types";

// ?demo=1 renders the whole UI without a daemon or Plex, for layout work in any browser.
export const isDemo = new URLSearchParams(location.search).has("demo");

/** Placeholder artwork: a gradient with the title on it, as an SVG data URI. */
function art(title: string, w: number, h: number, label = true): string {
  let hash = 0;
  for (const c of title) hash = (hash * 31 + c.charCodeAt(0)) >>> 0;
  const hue = hash % 360;
  const esc = title.replace(/[&<>"]/g, "");
  const text = label
    ? `<text x="50%" y="58%" font-family="sans-serif" font-size="${Math.round(w / 9)}" font-weight="700" fill="rgba(255,255,255,.85)" text-anchor="middle">${esc}</text>`
    : "";
  const svg = `<svg xmlns="http://www.w3.org/2000/svg" width="${w}" height="${h}"><defs><linearGradient id="g" x1="0" y1="0" x2="1" y2="1"><stop offset="0" stop-color="hsl(${hue},55%,38%)"/><stop offset="1" stop-color="hsl(${(hue + 60) % 360},45%,12%)"/></linearGradient></defs><rect width="100%" height="100%" fill="url(#g)"/>${text}</svg>`;
  return `data:image/svg+xml;utf8,${encodeURIComponent(svg)}`;
}

const SUMMARY = "Demo item: no daemon running. In real use this is the Plex summary, clamped to three lines so it never shoves the rows off the screen.";

function movie(id: string, title: string, year: number, progress = 0, watched = false): MediaItem {
  return {
    source: "plex", id, type: "movie", title, subtitle: String(year), summary: SUMMARY, year,
    poster: art(title, 300, 450), still: null, backdrop: art(title, 1920, 1080, false), duration_ms: 7_200_000,
    view_offset_ms: progress * 7_200_000, progress, watched, content_rating: "PG-13",
  };
}

function show(id: string, title: string, year: number): MediaItem {
  return {
    source: "plex", id, type: "show", title, subtitle: String(year), summary: SUMMARY, year,
    poster: art(title, 300, 450), still: null, backdrop: art(title, 1920, 1080, false), duration_ms: 0,
    view_offset_ms: 0, progress: 0, watched: false, child_count: 2, leaf_count: 16, viewed_leaf_count: 3,
  };
}

function episode(showId: string, showTitle: string, season: number, n: number, progress = 0): MediaItem {
  const t = ["Pilot", "The Barn", "Frost", "Fences", "The Well", "Harvest", "Smoke", "Thaw"][(n - 1) % 8];
  return {
    source: "plex", id: `${showId}-s${season}e${n}`, type: "episode", title: showTitle,
    subtitle: `S${season} · E${n}  ${t}`, episode_title: t, summary: SUMMARY, year: 2024,
    poster: art(showTitle, 300, 450), still: art(`${t}`, 480, 270), backdrop: art(showTitle, 1920, 1080, false),
    duration_ms: 3_000_000, view_offset_ms: progress * 3_000_000, progress, watched: n < 3 && season === 1,
    index: n, parent_index: season, parent_id: `${showId}-s${season}`, grandparent_id: showId,
  };
}

function season(showId: string, showTitle: string, n: number): MediaItem {
  return {
    source: "plex", id: `${showId}-s${n}`, type: "season", title: `Season ${n}`, subtitle: showTitle,
    summary: "", poster: art(`${showTitle} S${n}`, 300, 450), still: null, backdrop: art(showTitle, 1920, 1080, false),
    duration_ms: 0, view_offset_ms: 0, progress: 0, watched: false, index: n, parent_id: showId,
    leaf_count: 8, viewed_leaf_count: n === 1 ? 2 : 0,
  };
}

const GT = movie("d1", "Gran Turismo", 2023, 0.32);
const HOMESTEAD = show("s1", "Homestead", 2024);
// Demo titles spread over the alphabet, so the A-Z jump bar has something to jump between.
const WORDS = ["Alpha", "Bravo", "Cobalt", "Delta", "Echo", "Foxtrot", "Harbor", "Indigo", "Juniper", "Kilo", "Lima",
  "Meridian", "Nova", "Oscar", "Papa", "Quartz", "Romeo", "Sierra", "Tango", "Umber", "Victor", "Whiskey", "Yankee", "Zulu"];
const MOVIES = [GT, movie("d3", "Arrival", 2016, 0.1), ...Array.from({ length: 58 }, (_, i) =>
  movie(`m${i}`, `${WORDS[(i * 7) % WORDS.length]} ${String(i + 1).padStart(2, "0")}`, 1990 + (i % 34), 0, i % 5 === 0))];
const GENRES = ["Action", "Comedy", "Drama", "Sci-Fi"];
const demoGenre = (it: MediaItem) => GENRES[[...it.id].reduce((a, c) => a + c.charCodeAt(0), 0) % GENRES.length];
const demoGroupOf = (attr: GroupAttr, it: MediaItem): string =>
  attr === "genre" ? demoGenre(it) : attr === "decade" ? `${Math.floor((it.year ?? 2000) / 10) * 10}` : "";

function demoLibrary(id: string, view?: Omit<LibraryView, "group">, group?: { attr: GroupAttr; value: string }): MediaItem[] {
  const all = id === "1" ? MOVIES : SHOWS;
  let items = all.map((it, i) => ({ it, i }));
  if (view?.unwatched) items = items.filter(({ it }) => !it.watched);
  if (group) items = items.filter(({ it }) => demoGroupOf(group.attr, it) === group.value);
  const sort = view?.sort ?? "titleSort";
  const by = (a: { it: MediaItem; i: number }, b: { it: MediaItem; i: number }) =>
    sort === "titleSort" ? a.it.title.localeCompare(b.it.title)
      : sort === "originallyAvailableAt" ? (a.it.year ?? 0) - (b.it.year ?? 0)
        : a.i - b.i; // addedAt and the rest: list order stands in
  items.sort(by);
  if (view?.desc) items.reverse();
  return items.map(({ it }) => it);
}
// Reclinarr in demo: three things Plex doesn't have, in three states
const remote = (key: string, title: string, year: number, kind: "movie" | "show", state: TitleState["state"],
  extra: Partial<TitleState> = {}): TitleState => ({
  key, state, id: null, ...extra,
  meta: {
    title, year, summary: "Demo title from Radarr/Sonarr: Plex doesn't have it. In real use this is TMDB's overview.",
    poster: art(title, 300, 450), backdrop: art(title, 1920, 1080, false), genres: ["Science Fiction", "Drama"],
    runtime_min: kind === "movie" ? 155 : 50, content_rating: "PG-13", studio: kind === "movie" ? "Legendary" : "AMC",
    rating: 7.9, seasons: kind === "show" ? 5 : null, trailer: null, status: "released",
  },
});
const REMOTE: Record<string, TitleState> = {
  "movie:tmdb:841": remote("movie:tmdb:841", "Dune", 1984, "movie", "get"),
  "movie:tmdb:705861": remote("movie:tmdb:705861", "Hustle", 2022, "movie", "acquiring",
    { arr_id: 14, progress: 1, eta: null, stuck: "Hustle.and.Flow.2005.1080p.BluRay" }),
  "movie:tmdb:1170608": remote("movie:tmdb:1170608", "Dune: Part Three", 2026, "movie", "wanted",
    { arr_id: 12, release: { date: "2027-03-10", label: "Digital" } }),
  "show:tvdb:81189": remote("show:tvdb:81189", "Breaking Bad", 2008, "show", "get"),
};
const getResult = (t: TitleState): GetResult => ({
  key: t.key, kind: t.key.startsWith("show") ? "show" : "movie", title: t.meta!.title, year: t.meta!.year,
  poster: t.meta!.poster, in_arr: t.state !== "get",
});
let reclinarrSettings: ReclinarrSettings = {
  enabled: true, tv_monitor: "all",
  movie: { profile: 5, root: "/mnt/mormedia/Media/Movies", auto_profile: 4, auto_root: "/mnt/mormedia/Media/Movies",
    pinned_profile: true, pinned_root: false,
    profiles: [{ id: 1, name: "Any" }, { id: 4, name: "HD-1080p" }, { id: 5, name: "Ultra-HD" }],
    roots: [{ id: 3, path: "/mnt/media/Media/Movies", free_bytes: 1.3e12 }, { id: 4, path: "/mnt/mormedia/Media/Movies", free_bytes: 13.6e12 }] },
  show: { profile: 4, root: "/mnt/mormedia/Media/TV", auto_profile: 4, auto_root: "/mnt/mormedia/Media/TV",
    pinned_profile: false, pinned_root: false,
    profiles: [{ id: 1, name: "Any" }, { id: 4, name: "HD-1080p" }],
    roots: [{ id: 5, path: "/mnt/mormedia/Media/TV", free_bytes: 13.6e12 }] },
};

const SHOWS = [HOMESTEAD, ...Array.from({ length: 11 }, (_, i) => show(`t${i}`, `Show ${i + 1}`, 2010 + i))];

const hubs: Hub[] = [
  { id: "meh.continue", title: "Continue Watching", items: [GT, episode("s1", "Homestead", 1, 3, 0.6), MOVIES[1]] },
  { id: "meh.ondeck", title: "On Deck", items: [episode("s1", "Homestead", 1, 4), episode("t0", "Show 1", 2, 1)] },
  { id: "home.movies.recent", title: "Recently Added Movies", items: MOVIES.slice(2, 16), more: true },
  { id: "home.television.recent", title: "Recently Added TV", items: SHOWS.slice(0, 6), more: true },
];

const sections: Section[] = [
  { id: "1", title: "Movies", type: "movie" },
  { id: "2", title: "TV Shows", type: "show" },
];

const track = (id: number, kind: Track["kind"], label: string, selected = false, forced = false, external = false): Track =>
  ({ id, kind, label, language: "en", forced, external, selected });

const CAST = [
  { id: "p1", name: "David Harbour", role: "Jack Salter", photo: art("DH", 300, 300) },
  { id: "p2", name: "Archie Madekwe", role: "Jann Mardenborough", photo: art("AM", 300, 300) },
  { id: "p3", name: "Orlando Bloom", role: "Danny Moore", photo: null },
  { id: "p4", name: "Djimon Hounsou", role: "Steve Mardenborough", photo: art("DJ", 300, 300) },
  { id: "p5", name: "Geri Horner", role: "Lesley Mardenborough", photo: art("GH", 300, 300) },
];

const EXTRAS: MediaItem[] = [
  ["x1", "Trailer", "Official Trailer"], ["x2", "Behind the Scenes", "Building the Track"],
  ["x3", "Interview", "Cast Interviews"], ["x4", "Deleted Scene", "Pit Stop"], ["x5", "Featurette", "Sim to Real"],
].map(([id, kind, title]) => ({
  source: "plex", id, type: "clip", title, subtitle: kind, extra_kind: kind, summary: "", poster: art(title, 480, 270),
  still: art(title, 480, 270), backdrop: null, duration_ms: 240_000, view_offset_ms: 0, progress: 0, watched: false,
}));

// A film series (Radarr's TMDB collection): two films Plex has, two it doesn't (one Get It, one wanted)
const DUNE = [movie("dn1", "Dune", 2021, 0, true), movie("dn2", "Dune: Part Two", 2024)];
const DUNE_REF = { id: "726871", title: "Dune", count: 4 };
const ghost = (key: string): FranchiseFilm => {
  const t = REMOTE[key].meta!;
  return { source: "reclinarr", id: key, type: "movie", title: t.title, subtitle: String(t.year), summary: t.summary ?? "",
    year: t.year, poster: t.poster, still: null, backdrop: null, duration_ms: 0, view_offset_ms: 0, progress: 0,
    watched: false, missing: true };
};
function demoFranchise(): Franchise {
  const films: FranchiseFilm[] = [ghost("movie:tmdb:841"), ...DUNE.map((m) => ({ ...m, missing: false })), ghost("movie:tmdb:1170608")];
  return {
    id: DUNE_REF.id, title: "Dune", summary: "Demo franchise: in real use this is TMDB's overview of the series.",
    poster: art("Dune", 300, 450), backdrop: art("Dune Collection", 1920, 1080, false), years: [1984, 2026], films,
    in_library: 2, watched: DUNE.filter((m) => m.watched).length, next: 2, next_reason: "next",
    extras: DUNE.map((m) => ({ film_id: m.id, film: m.title, items: EXTRAS.map((x) => ({ ...x, id: `${m.id}-${x.id}` })) })),
  };
}

// Upgrade, in the demo: Arrival is a telesync, m1 an SD copy; Upgrade "downloads" a better one in 20 s
const LOW: Record<string, CopyQuality | null> = {
  d3: { kind: "cinema", label: "Telesync", upgrade: true, downloading: null },
  m1: { kind: "sd", label: "480p", upgrade: true, downloading: null },
};

function detail(item: MediaItem): TitleDetail {
  const base: TitleDetail = {
    ...item, tagline: item.type === "movie" ? "From gamer to racer." : null, studio: "Demo Pictures",
    originally_available: "2023-08-25", rating: 6.9, genres: ["Action", "Drama", "Sport"], directors: ["Neill Blomkamp"],
    cast: CAST, media: { resolution: "4K", video_codec: "HEVC", audio_codec: "EAC3", audio_channels: 6, hdr: "HDR" },
    audio_tracks: [track(2, "audio", "English (EAC3 5.1)", true), track(3, "audio", "Español (AC3 5.1)")],
    subtitle_tracks: [track(4, "subtitle", "English Forced (SRT)", false, true), track(5, "subtitle", "English (SRT)", true),
      track(6, "subtitle", "English SDH (SRT External)", false, false, true)],
    on_deck: null, extras: item.type === "movie" || item.type === "show" ? EXTRAS : [], poster_large: item.poster,
    franchise: item.id === "d1" || item.id.startsWith("dn") ? DUNE_REF : null,
    key: item.type === "movie" ? `movie:tmdb:${item.id}` : null, quality: LOW[item.id] ?? null,
  };
  if (item.type === "show") return { ...base, media: null, audio_tracks: [], subtitle_tracks: [], on_deck: episode(item.id, item.title, 1, 4) };
  if (item.type === "episode") return { ...base, cast: CAST.slice(0, 3) };
  return base;
}

function find(id: string): MediaItem | undefined {
  const m = /^(.+)-s(\d+)e(\d+)$/.exec(id);
  if (m) {
    const s = SHOWS.find((x) => x.id === m[1]);
    return s && episode(s.id, s.title, Number(m[2]), Number(m[3]));
  }
  return [...MOVIES, ...DUNE, ...SHOWS, ...EXTRAS].find((x) => x.id === id);
}

let settings: Settings = {
  taglines: true, menu: "top", subtitle_languages: ["en"], match_frame_rate: false, audio_passthrough: "off",
  audio_channels: "auto", sponsorblock: "button", screensaver: true, screensaver_minutes: 5, screensaver_opens: false, animations: true, held_pace: "steady",
  switch: { key: null, label: null, learning: false }, games: { enabled: true, installed: true, installing: null },
  pad: { enabled: true, connected: ["Xbox Wireless Controller"] }, tv_sleep_minutes: 60, night_dim: "00:00",
  spoken_replies: { enabled: false, available: true },
};

// ---- YouTube, demo-style: made-up videos, a sign-in that "works" after a few seconds ----------
function video(n: number, title: string, channel: string, mins: number): MediaItem {
  return {
    source: "youtube", id: `demo${String(n).padStart(7, "0")}`, type: "video", title, channel, channel_id: `UCdemo${n}`,
    subtitle: `${channel} · ${(n * 37) % 900 + 12}K views`, summary: "A demo YouTube video.",
    poster: null, still: art(title, 640, 360), backdrop: art(title, 1920, 1080, false), duration_ms: mins * 60_000,
    view_offset_ms: 0, progress: 0, watched: false,
    // posted anywhere from a day to six years ago
    timestamp: Math.floor(Date.now() / 1000) - [1, 9, 40, 200, 800, 2200][n % 6] * 86400,
  };
}
/** A hand-picked list (~/.config/meh/youtube-lists.json on the box): long fireplace videos. */
const COZY = [
  video(60, "Cozy Cabin in a Blizzard: Fireplace & Wind", "Cozy Winter Corner", 360),
  video(61, "Oceanfront Fireplace Retreat: Crackling Fire & Waves", "Your Cozy Corner", 232),
  video(62, "Rainy Reading Nook with Fireplace", "Your Cozy Corner", 715),
  video(63, "Mountain Fjord Cabin Fireplace", "Cozy Fireplace Ambience", 180),
  video(64, "Thunderstorm Haven: Fireplace & Rain", "Cozy Timez", 480),
].map((v) => ({ ...v, subtitle: v.channel ?? "" }));
const starred: string[] = []; // newest first, as mehd keeps them
const LISTS = () => [{ id: "yt.list.cozy", title: "Cozy fireplaces",
  items: COZY.map((v) => ({ ...v, starred: starred.includes(v.id) }))
    .sort((a, b) => (a.starred ? starred.indexOf(a.id) : 1e9) - (b.starred ? starred.indexOf(b.id) : 1e9)) }];

const VIDEOS = [
  video(1, "How a Film Score Gets Recorded", "Studio Notes", 18), video(2, "The Best Knife Steels, Ranked", "Edge Lab", 24),
  video(3, "Desert Lawns That Actually Work", "Yard Science", 12), video(4, "Building a Quiet Media PC", "Small Form Factor", 31),
  video(5, "Every Pixar Easter Egg Explained", "Frame by Frame", 27), video(6, "Why Old Movies Look Like That", "Lens Talk", 15),
  video(7, "Coffee Roasting at Home", "Bean There", 22), video(8, "The Making of a Practical Effect", "Studio Notes", 19),
];
const TRAILERS = [
  { v: video(20, "Gran Turismo | Official Trailer", "Sony Pictures", 2.5), match: { key: null, state: "play" as const, id: GT.id, title: "Gran Turismo", year: 2023 } },
  { v: video(21, "Dune (1984) Original Trailer", "Movieclips Classic", 3), match: { key: "movie:tmdb:841", state: "get" as const, id: null, title: "Dune", year: 1984 } },
  { v: video(22, "Nightwatch Lane | Teaser Trailer", "Indie Horror", 1.5), match: null },
  { v: video(23, "Dune: Part Three | Final Trailer", "Warner Bros.", 2.7), match: { key: "movie:tmdb:1170608", state: "wanted" as const, id: null, title: "Dune: Part Three", year: 2026 } },
];
const PARK_CHANNELS = [
  { id: "coming-soon", title: "Coming soon" }, { id: "horror", title: "Horror" }, { id: "sci-fi", title: "Sci-fi" },
  { id: "action", title: "Action" }, { id: "comedy", title: "Comedy" }, { id: "80s", title: "The 80s" }, { id: "90s", title: "The 90s" },
].map((c) => ({ ...c, thumb: art(`${c.title} trailer`, 1280, 720, false) }));
let yt: YouTubeStatus = { available: true, signed_in: false, can_sign_in: true, account: null, feeds: false, linking: false, sponsorblock: "button" };
let savedForLater: MediaItem[] = [];
let sends: SendStatus = { available: true, connected: false, to: "Dad", folder: "From MEH.", account: null, linking: false, items: [] };
let partWay: MediaItem[] = []; // videos left part-way, the latest first (mehd's youtube-resume.json)
const DEMO_PLAYLISTS = [{ id: "PLdemo00001", title: "Knife sharpening", count: 12 }, { id: "PLdemo00002", title: "Lawn stuff", count: 7 }];
let liked = new Set<string>();
let subscribed = new Set<string>();
let park: { channel: string; title: string; queue: typeof TRAILERS; match: ParkView["match"] } | null = null;
const parkView = (): ParkView | undefined =>
  park ? { channel: park.channel, channel_title: park.title, match: park.match, left: park.queue.length } : undefined;
let playing: Playing | null = null;
let ticker: ReturnType<typeof setInterval> | undefined;
let tracks: PlayerTracks = { audio: [], subtitle: [] };

const later = <T>(v: T, ms = 120): Promise<T> => new Promise((r) => setTimeout(() => r(v), ms));

function endPlayback(continuing = false) {
  if (!playing) return;
  if (!continuing && playing.item.source !== "youtube") park = null;
  clearInterval(ticker);
  const ended = { ...playing, ended: true, continuing };
  playing = null;
  dispatchEvent({ type: "playback", state: "stopping", ...ended });
  const it = find(ended.id); // like Plex: the stopped timeline becomes the resume point
  if (it) {
    it.view_offset_ms = ended.position_ms >= 0.9 * ended.duration_ms ? 0 : ended.position_ms;
    it.progress = it.view_offset_ms / ended.duration_ms;
  }
  const v = VIDEOS.find((x) => x.id === ended.id); // as mehd: not the trailers, not the ambience
  if (v) {
    const over = ended.position_ms < 10_000 || ended.duration_ms - ended.position_ms <= 60_000;
    v.view_offset_ms = over ? 0 : ended.position_ms;
    v.progress = v.view_offset_ms / ended.duration_ms;
    partWay = [...(over ? [] : [v]), ...partWay.filter((x) => x !== v)];
  }
  setTimeout(() => dispatchEvent({ type: "playback", state: "ended", ...ended }), 80);
}

// Demo stand-ins for the remote inside mpv's window (there is none in a browser): Back and Menu.
// slowNext / failNext: the next play takes 12 s to show a picture, or never opens.
const demoKnobs = { slowNext: false, failNext: false };
if (isDemo) {
  (window as unknown as { mehDemo: object }).mehDemo = {
    mpvBack: () => endPlayback(),
    mpvMenu: () => dispatchEvent({ type: "ui", show: "player" }),
    knobs: demoKnobs,
    // Plex got a new movie (mehd hears it on Plex's notification socket): first in Recently Added
    plexAdds: (title = "Spaceballs") => {
      const recent = hubs.find((h) => h.id === "home.movies.recent")!;
      const n = recent.items.filter((it) => it.id.startsWith("new")).length;
      recent.items = [{ ...MOVIES[20], id: `new${n}`, title, year: 1987, subtitle: "1987" }, ...recent.items];
      setTimeout(() => dispatchEvent({ type: "library" }), 50);
    },
  };
}

/** mehd's sequence for a new play: loading, started, then the first frame a moment later. */
function announce(p: Playing): void {
  const slow = demoKnobs.slowNext;
  const fail = demoKnobs.failNext;
  demoKnobs.slowNext = demoKnobs.failNext = false;
  const still = () => playing?.id === p.id && !playing.ended; // the ticker swaps the object every second
  setTimeout(() => still() && dispatchEvent({ type: "playback", state: "loading", ...playing!, loading: true }), 100); // after the last play's "ended" (80 ms), as mehd orders them
  setTimeout(() => still() && dispatchEvent({ type: "playback", state: "started", ...playing!, loading: true }), 120);
  if (fail) {
    setTimeout(() => {
      if (!still()) return;
      clearInterval(ticker);
      const ended = { ...playing!, ended: true, continuing: false, loading: false, error: "loading failed" };
      playing = null;
      dispatchEvent({ type: "playback", state: "stopping", ...ended });
      setTimeout(() => dispatchEvent({ type: "playback", state: "ended", ...ended }), 80);
    }, 2500);
    return;
  }
  setTimeout(() => still() && dispatchEvent({ type: "playback", state: "ready", ...playing!, loading: false }), slow ? 12_000 : 1600);
}

/** A seek: buffering until the picture moves again (a big jump takes a while, like a 4K remux). */
function demoSeek(from: number, to: number): void {
  const p = playing;
  if (!p) return;
  dispatchEvent({ type: "playback", state: "buffering", why: "seek", ...p });
  setTimeout(() => playing && dispatchEvent({ type: "playback", state: "ready", ...playing }), Math.abs(to - from) > 300_000 ? 1500 : 150);
}

let demoRow: MediaItem[] = []; // the row a video was played from: Next and Previous, as mehd's

function playDemoVideo(v: MediaItem, handOn = false): Playing {
  endPlayback(!!park || handOn);
  const dur = v.duration_ms;
  const markers = park ? [] : [{ type: "sponsor" as const, category: "sponsor", start_ms: 5000, end_ms: 45_000, final: false }];
  const at = demoRow.findIndex((x) => x.id === v.id);
  const next = park?.queue[0]?.v ?? (at >= 0 ? demoRow[at + 1] ?? null : null);
  const previous = !park && at > 0 ? demoRow[at - 1] : null;
  playing = { id: v.id, title: v.title, item: v, position_ms: v.view_offset_ms, duration_ms: dur, paused: false, ended: false, markers, next, previous,
    trailer_park: parkView() };
  tracks = { audio: [{ id: 1, label: "English (Opus)", language: "en", forced: false, external: false, selected: true }], subtitle: [] };
  clearInterval(ticker);
  ticker = setInterval(() => {
    if (!playing || playing.paused) return;
    playing = { ...playing, position_ms: Math.min(playing.position_ms + 1000, playing.duration_ms) };
    if (park && playing.position_ms >= playing.duration_ms) void nextDemoTrailer();
  }, 1000);
  const p = playing;
  announce(p);
  return p;
}

function nextDemoTrailer(): Promise<{ ok: boolean }> {
  if (!park) return later({ ok: false });
  const nxt = park.queue.shift();
  if (!nxt) {
    park = null;
    endPlayback();
    return later({ ok: true });
  }
  park.match = nxt.match;
  playDemoVideo(nxt.v);
  return later({ ok: true });
}

let matchReport: MatchReport = {
  ran_at: Math.floor(Date.now() / 1000) - 3 * 3600, checked: 1970, running: false, autofix: false,
  fixed: [{ id: "m9", title: "Grey", year: null, to: { title: "The Grey", year: 2012 } }],
  findings: [
    { id: "m1", title: "Welcome to Dopeland", year: 2011, guid: "plex://movie/a", poster: art("Welcome to Dopeland", 200, 300),
      folder: "Everything Must Go (2011)", file: "Everything Must Go (2011).mkv", name: "Everything Must Go", file_year: 2011,
      severity: "wrong", reason: "Radarr got this file for Everything Must Go (2011), but Plex matched it to Welcome to Dopeland (2011).",
      want: { search: "tmdb-50725", title: "Everything Must Go", year: 2011 } },
    { id: "m2", title: "Pearl: An X-traordinary Origin Story", year: 2022, guid: "plex://movie/b", poster: art("Pearl doc", 200, 300),
      folder: "Pearl (2022)", file: "Pearl (2022).mkv", name: "Pearl", file_year: 2022, severity: "wrong",
      reason: "Plex says Pearl: An X-traordinary Origin Story (2022), but the file is called \"Pearl\".",
      want: { search: "Pearl", title: "Pearl", year: 2022 }, llm: "The file is Ti West's 2022 horror film; Plex matched a making-of documentary." },
    { id: "m3", title: "Guardians", year: 2017, guid: "plex://movie/c", poster: null, folder: "Guardians (2017)", file: "Guardians (2017).mkv",
      name: "Guardians", file_year: 2017, severity: "doubtful", reason: "Plex and Radarr picked different movies called Guardians: Plex's is tmdb-354556, Radarr's tmdb-417859.",
      want: { search: "tmdb-417859", title: "Guardians", year: 2017 } },
  ],
};

let picture: TvPicture = {
  available: true, busy: false, values: { backlight: 50, brightness: 50 },
  presets: { night: { backlight: 0 }, day: { backlight: 50, brightness: 50 } },
};
let voice: VoiceStatus = { available: true, understands: true, busy: false, talk: { key: null, label: null, learning: false } };
let voiceRun = 0;

/** A pretend voice command: listening (with a moving level), what it heard, what it did. */
function demoListen(said = "search for dune") {
  const run = ++voiceRun;
  let n = 0;
  const t = setInterval(() => {
    if (run !== voiceRun) return clearInterval(t);
    n++;
    const lv = n < 4 ? 0.05 : n < 14 ? 0.3 + 0.5 * Math.abs(Math.sin(n * 1.3)) : 0.04;
    dispatchEvent({ type: "voice", state: "listening", level: lv });
    if (n >= 18) {
      clearInterval(t);
      dispatchEvent({ type: "voice", state: "thinking", heard: said });
      if (/happened/.test(said)) { // the whole story: a long answer, up as long as it takes to say
        setTimeout(() => run === voiceRun && dispatchEvent({ type: "voice", state: "thinking", heard: said, doing: "Reading the whole thing…" }), 600);
        setTimeout(() => {
          if (run !== voiceRun) return;
          dispatchEvent({ type: "voice", state: "done", heard: said, go: null, reply:
            "The Emperor hands House Atreides the desert planet Arrakis, and Paul keeps dreaming of the desert and of a girl " +
            "among its people. On Arrakis their doctor, Yueh, is forced to lower the shields, and the Harkonnens and the " +
            "Emperor's soldiers overrun them in one night: Duke Leto is killed and Duncan dies holding off the soldiers so " +
            "Paul and Jessica can get away. They ride out a storm into the deep desert, where the Fremen find them. A Fremen " +
            "named Jamis challenges Paul to a fight to the death, Paul wins, and Stilgar takes them in. Paul decides his road " +
            "leads into the desert, with the Fremen." });
        }, 5000);
        return;
      }
      if (/scene/.test(said)) { // a slow one: the steps it goes through, as the box shows them
        const steps = ["Finding the scene in Christmas Vacation…", "Reading Christmas Vacation (1989)…", "Getting its subtitles first…"];
        steps.forEach((doing, i) => setTimeout(() => {
          if (run === voiceRun) dispatchEvent({ type: "voice", state: "thinking", heard: said, doing });
        }, 800 + i * 1800));
        setTimeout(() => {
          if (run !== voiceRun) return;
          dispatchEvent({ type: "voice", state: "done", heard: said, go: null,
                          reply: "Christmas Vacation (1989) from 1:15:37: “If any of you are looking for any last-minute gift ideas for me, I have one.”" });
        }, 8000);
        return;
      }
      setTimeout(() => {
        if (run !== voiceRun) return;
        const q = said.replace(/^search for /, "");
        dispatchEvent({ type: "voice", state: "done", heard: said, reply: `Searching for “${q}”.`, go: { name: "search", query: q } });
      }, 700);
    }
  }, 100);
}

const game = (appid: string, title: string, subtitle: string, progress = 0): MediaItem => ({
  source: "steam", id: `steam:${appid}`, type: "game", title, subtitle, summary: "", year: null,
  poster: null, still: null, backdrop: null, duration_ms: 0, view_offset_ms: 0, progress, watched: false,
});
const DEMO_GAMES: MediaItem[] = [
  game("1245620", "ELDEN RING", "Played yesterday · 60 GB"),
  game("413150", "Stardew Valley", "Played 4 days ago · 1 GB"),
  game("1145360", "Hades", "Downloading · 25%", 0.25),
];
const streamed = (appid: string, title: string, host: string, online: boolean, played = ""): MediaItem => ({
  ...game(appid, title, online ? `Stream from ${host}${played ? ` · ${played}` : ""}` : `${host} is off`), host, online,
});
const DEMO_HOSTS = [
  { id: "1", hostname: "lostandfound", online: true, busy: false, items: [
    streamed("1778820", "TEKKEN 8", "lostandfound", true, "Played 2 days ago"),
    streamed("1252330", "DEATHLOOP", "lostandfound", true, "Played in December"),
  ] },
  { id: "2", hostname: "den", online: false, busy: false, items: [streamed("1364780", "Street Fighter™ 6", "den", false)] },
];

export const demoApi: Api = {
  health: () => later({
    ok: false, version: "0.1.0", build: "86fd778", uptime_s: 26000, memory_mb: 142, free_gb: 61.4,
    player: { connected: true, embedded: true, playing: false },
    checks: { plex: { ok: true, ms: 6 }, radarr: { ok: true, ms: 11 }, speech_to_text: { ok: true, ms: 40 },
      llm: { ok: true, ms: 38 }, tv: { ok: false, ms: 3000, error: "TimeoutError" } },
    problems: [{ t: Math.floor(Date.now() / 1000) - 600, level: "warning", where: "mehd.tv", what: "The TV didn't answer." }],
  }, 300),
  voice: () => later(voice, 50),
  screensaver: () => later({
    slides: [...MOVIES.slice(0, 12), ...SHOWS.slice(0, 4)].filter((x) => x.backdrop)
      .map((x) => ({ id: x.id, title: x.title, year: x.year ?? null, type: x.type, backdrop: x.backdrop! })),
  }, 50),
  tvPicture: () => later(picture, 50),
  changePicture: (c) => {
    if ("preset" in c) picture = { ...picture, values: { ...picture.values, ...picture.presets[c.preset] } };
    else if ("step" in c) picture = { ...picture, values: { ...picture.values, [c.step]: Math.max(0, Math.min(100, (picture.values[c.step] ?? 50) + c.delta)) } };
    else if ("save_as" in c) picture = { ...picture, presets: { ...picture.presets, [c.save_as]: { backlight: picture.values.backlight, brightness: picture.values.brightness } } };
    else picture = { ...picture, values: { ...picture.values, ...c } };
    return later(picture, 1500); // the TV's menu takes a few seconds
  },
  voiceListen: () => {
    demoListen();
    return later(voice, 10);
  },
  voiceStop: () => later(voice, 10),
  who: () => {
    dispatchEvent({ type: "voice", state: "thinking", heard: "Who's on screen?", doing: "Looking at the screen…" });
    setTimeout(() => dispatchEvent({ type: "voice", state: "done", heard: "Who's on screen?", go: null,
      reply: "That's Metamorpho, played by Anthony Carrigan, in the pocket universe prison." }), 2500);
    return later({ reply: "" }, 10);
  },
  voiceSay: (text) => {
    demoListen(text);
    return later({ reply: "" }, 10);
  },
  learnTalk: () => {
    voice = { ...voice, talk: { ...voice.talk, learning: true } };
    setTimeout(() => {
      voice = { ...voice, talk: { key: 217, label: "Search", learning: false } }; // the W3's mic button
      dispatchEvent({ type: "talk-learn", key: 217, label: "Search", error: null });
    }, 2000);
    return later(voice, 50);
  },
  cancelTalkLearn: () => {
    voice = { ...voice, talk: { ...voice.talk, learning: false } };
    return later(voice, 50);
  },
  clearTalkKey: () => {
    voice = { ...voice, talk: { key: null, label: null, learning: false } };
    return later(voice, 50);
  },
  matchReport: () => later(matchReport, 150),
  runMatchCheck: () => {
    matchReport = { ...matchReport, running: true };
    setTimeout(() => {
      matchReport = { ...matchReport, running: false, ran_at: Math.floor(Date.now() / 1000) };
      dispatchEvent({ type: "matchcheck", state: "done", checked: 1970, wrong: 2, doubtful: 1, fixed: 0 });
    }, 3000);
    return later({ running: true });
  },
  fixFinding: (id) => {
    matchReport = { ...matchReport, findings: matchReport.findings.filter((f) => f.id !== id) };
    return later({ ok: true }, 600);
  },
  dismissFinding: (id) => {
    matchReport = { ...matchReport, findings: matchReport.findings.filter((f) => f.id !== id) };
    return later({ ok: true }, 100);
  },
  setMatchAutofix: (autofix) => {
    matchReport = { ...matchReport, autofix };
    return later(matchReport, 100);
  },
  youtube: () => later(yt, 50),
  youtubeHome: () => later({
    ...yt,
    rows: [
      ...(partWay.length ? [{ id: "yt.continue", title: "Continue watching", items: partWay }] : []),
      { id: "yt.home", title: yt.feeds ? "Recommended" : "New trailers", items: yt.feeds ? VIDEOS : TRAILERS.map((t) => t.v) },
      ...LISTS(),
      ...(savedForLater.length ? [{ id: "yt.meh-later", title: "Saved for later", items: savedForLater }] : []),
      ...(yt.signed_in ? [
        { id: "yt.subs", title: "Subscriptions", items: [...VIDEOS].reverse() },
        // as mehd's: YouTube's up-next for what he watched, and what's popular by category
        { id: "yt.because.demo1", title: `Because you watched ${VIDEOS[0].title}`, items: VIDEOS.slice(3).concat(VIDEOS.slice(0, 2)) },
        { id: "yt.popular.28", title: "Popular in science & tech", items: [...VIDEOS].reverse().slice(1) },
        { id: "yt.because.demo2", title: `More like ${VIDEOS[1].title}`, items: VIDEOS.slice(1, 6) },
        { id: "yt.popular.20", title: "Popular in gaming", items: VIDEOS.slice(2, 8) },
        { id: "yt.ch.UCdemo1", title: "Studio Notes", items: VIDEOS.slice(2) },
        { id: "yt.ch.UCdemo2", title: "Edge Lab", items: VIDEOS.slice(0, 6) },
        { id: "yt.pl.PLdemo00001", title: "Knife sharpening", items: VIDEOS.slice(1, 7) },
        { id: "yt.pl.PLdemo00002", title: "Lawn stuff", items: VIDEOS.slice(3) },
      ] : []),
      ...(yt.feeds ? [{ id: "yt.trailers", title: "New trailers", items: TRAILERS.map((t) => t.v) }] : []),
    ],
    trailer_park: PARK_CHANNELS,
    channels: yt.signed_in ? [{ id: "UCdemo1", title: "Studio Notes", thumb: art("Studio Notes", 240, 240) },
      { id: "UCdemo2", title: "Edge Lab", thumb: art("Edge Lab", 240, 240) }, { id: "UCdemo3", title: "Yard Science", thumb: null }] : [],
    playlists: yt.signed_in ? DEMO_PLAYLISTS : [],
  }, 400),
  youtubePlaylists: () => later({ items: DEMO_PLAYLISTS }, 150),
  saveToPlaylist: () => later({ ok: true }, 150),
  youtubeSearch: (q, newest) => {
    const found = [...VIDEOS, ...COZY].filter((v) => v.title.toLowerCase().includes(q.toLowerCase().slice(0, 3))).concat(VIDEOS.slice(0, 3));
    return later({ items: newest ? [...found].reverse() : found }, 700);
  },
  youtubeLists: () => later({ rows: LISTS() }, 80),
  youtubeAbout: (title) => later({ items: [video(30, `${title} | Official Trailer`, "Studio", 2.5), video(31, `${title} | Teaser`, "Studio", 1.2),
    video(32, `${title} Review`, "Critics Corner", 14)] }, 600),
  youtubePerson: (name) => later({ items: [video(40, `${name} on the Late Show`, "Late Show", 8), video(41, `${name} Breaks Down Their Career`, "Vanity", 24)] }, 600),
  youtubeChannel: () => later({ items: VIDEOS }, 300),
  playVideo: (v, queue) => {
    park = null;
    demoRow = queue ?? [];
    return later({ ok: true, playing: playDemoVideo(v) });
  },
  videoState: (id): Promise<VideoState> => later({ saved: savedForLater.some((v) => v.id === id), signed_in: yt.signed_in,
    list: COZY.some((v) => v.id === id) ? "Cozy fireplaces" : null, starred: starred.includes(id),
    ...(yt.signed_in ? { rating: liked.has(id) ? "like" as const : "none" as const, subscribed: subscribed.has(playing?.item.channel_id ?? "") } : {}) }, 80),
  saveForLater: (v, on) => {
    savedForLater = on ? [v, ...savedForLater.filter((x) => x.id !== v.id)] : savedForLater.filter((x) => x.id !== v.id);
    return later({ saved: on }, 100);
  },
  starVideo: (id, on) => {
    const i = starred.indexOf(id);
    if (i >= 0) starred.splice(i, 1);
    if (on) starred.unshift(id);
    return later({ starred: on, list: "Cozy fireplaces" }, 120);
  },
  rateVideo: (id, rating) => {
    if (rating === "like") liked.add(id); else liked.delete(id);
    return later({ rating }, 150);
  },
  subscribe: (channelId, on) => {
    if (on) subscribed.add(channelId); else subscribed.delete(channelId);
    return later({ subscribed: on }, 150);
  },
  youtubeLink: () => {
    yt = { ...yt, linking: true };
    setTimeout(() => {
      yt = { ...yt, linking: false, signed_in: true, account: { name: "James" } };
      dispatchEvent({ type: "youtube-link", state: "linked", ...yt });
    }, 5000);
    return later({ code: "MEHD-EMO1", url: "https://www.google.com/device", expires_in: 1800 }, 300);
  },
  youtubeUnlink: () => {
    yt = { ...yt, signed_in: false, account: null };
    return later(yt, 100);
  },
  sends: () => later(sends, 50),
  send: (id) => {
    if (!sends.connected) return Promise.reject(new ApiError(403, "Forbidden", "Connect Google Drive in Settings first."));
    const m = find(id)!;
    const others = sends.items.filter((x) => x.id !== id);
    const it: Sending = { id, title: m.title, state: "sending", size: 21.4e9, progress: 0, left_s: 9000, error: null };
    sends = { ...sends, items: [...others, it] };
    const tick = setInterval(() => {
      const have = sends.items.find((x) => x.id === id);
      if (!have) return clearInterval(tick);
      const progress = Math.min(1, have.progress + 0.05);
      const done = progress >= 1;
      if (done) clearInterval(tick);
      const next: Sending = { ...have, progress, state: done ? "sent" : "sending", left_s: done ? null : Math.round((1 - progress) * 9000) };
      sends = { ...sends, items: sends.items.map((x) => (x.id === id ? next : x)) };
      dispatchEvent({ type: "send", done: done ? { title: m.title, state: "sent", error: null } : null, ...sends });
    }, 1000);
    return later(sends, 400);
  },
  sendCancel: (id) => {
    sends = { ...sends, items: sends.items.filter((x) => x.id !== id) };
    dispatchEvent({ type: "send", done: null, ...sends });
    return later(sends, 100);
  },
  sendLink: () => {
    setTimeout(() => {
      sends = { ...sends, connected: true, account: "sam@example.com" };
      dispatchEvent({ type: "send-link", state: "linked", ...sends });
    }, 5000);
    return later({ code: "MEHD-EMO2", url: "https://www.google.com/device", expires_in: 1800 }, 300);
  },
  sendUnlink: () => {
    sends = { ...sends, connected: false, account: null };
    return later(sends, 100);
  },
  trailerPark: (channel) => {
    const c = PARK_CHANNELS.find((x) => x.id === channel)!;
    park = { channel, title: c.title, queue: [...TRAILERS], match: null };
    const first = park.queue.shift()!;
    park.match = first.match;
    return later({ ok: true, playing: playDemoVideo(first.v) }, 500);
  },
  nextTrailer: () => nextDemoTrailer(),
  linkStatus: () => later({ state: "linked" as const, server: "Demo" }),
  startLink: () => later({ state: "linked" as const, server: "Demo" }),
  home: () => later({ hubs }),
  homeRow: (id, start, size = 40) => {
    const all = id === "home.movies.recent" ? MOVIES.slice(2) : id === "home.television.recent" ? SHOWS : [];
    return later({ items: all.slice(start, start + size), more: start + size < all.length }, 300);
  },
  sections: () => later({ sections }),
  titleState: (key: string) => {
    const t = REMOTE[key];
    return t ? later(t, 200) : Promise.reject(new Error("unknown title"));
  },
  getIt: (key: string, _monitor?: TvMonitor) => {
    const t = REMOTE[key];
    if (!t) return Promise.reject(new Error("unknown title"));
    // acquiring, a bit more each look; "It's here." after about 20 s
    const started = Date.now();
    REMOTE[key] = { ...t, state: "acquiring", arr_id: 99, progress: 0, stuck: null };
    const tick = setInterval(() => {
      const p = Math.min(1, (Date.now() - started) / 20_000);
      if (REMOTE[key].state !== "acquiring") return clearInterval(tick);
      REMOTE[key] = { ...REMOTE[key], progress: Math.round(p * 1000) / 1000, eta: null };
      if (p >= 1) {
        clearInterval(tick);
        REMOTE[key] = { ...REMOTE[key], state: "play", id: GT.id };
        dispatchEvent({ type: "arrival", key, id: GT.id, title: t.meta!.title });
      }
    }, 1000);
    return later({ ...REMOTE[key], undo: 99 }, 300);
  },
  retryGet: (key: string) => demoApi.getIt(key),
  upgrade: (key: string) => {
    const id = key.split(":")[2];
    const q = LOW[id];
    if (!q) return Promise.reject(new Error("nothing to upgrade"));
    const started = Date.now();
    const tick = setInterval(() => {
      const p = Math.min(1, (Date.now() - started) / 20_000);
      LOW[id] = p >= 1 ? null : { ...q, downloading: Math.round(p * 100) / 100 };
      if (p >= 1) clearInterval(tick);
    }, 1000);
    return later({ profile: "4K (≤10GB) + 1080p fallback", changed: true }, 300);
  },
  undoGet: (key: string) => {
    const t = REMOTE[key];
    if (t) REMOTE[key] = { ...t, state: "get", arr_id: undefined, progress: undefined };
    return later({ ok: true }, 200);
  },
  reclinarr: () => later(reclinarrSettings, 100),
  patchReclinarr: (patch) => {
    const r = reclinarrSettings;
    // like mehd: only what's sent changes; null is automatic
    const kind = (k: ReclinarrKindSettings | undefined, profile: number | null | undefined, root: string | null | undefined) => {
      if (!k) return k;
      const pinnedProfile = profile === undefined ? !!k.pinned_profile : profile !== null;
      const pinnedRoot = root === undefined ? !!k.pinned_root : root !== null;
      return {
        ...k,
        profile: profile === undefined ? k.profile : profile ?? k.auto_profile ?? null,
        root: root === undefined ? k.root : root ?? k.auto_root ?? null,
        pinned_profile: pinnedProfile,
        pinned_root: pinnedRoot,
      };
    };
    reclinarrSettings = {
      ...r,
      tv_monitor: patch.tv_monitor ?? r.tv_monitor,
      movie: kind(r.movie, patch.movie_profile, patch.movie_root),
      show: kind(r.show, patch.show_profile, patch.show_root),
    };
    return later(reclinarrSettings, 100);
  },
  sectionItems: (id, start, size, view, group) => {
    const all = demoLibrary(id, view, group);
    return later({ total: all.length, items: all.slice(start, start + size) });
  },
  search: (typed, section) => {
    const find = (q: string) => {
      const has = (s: string) => s.toLowerCase().includes(q.toLowerCase());
      const hubs = [
        { id: "movie", title: "Movies", items: MOVIES.filter((m) => has(m.title)).slice(0, 12) },
        { id: "show", title: "Shows", items: SHOWS.filter((m) => has(m.title)).slice(0, 12) },
      ].filter((h) => h.items.length && (!section || h.id === section.type));
      const get = Object.values(REMOTE).filter((t) => has(t.meta!.title)).map(getResult)
        .filter((g) => !section || g.kind === section.type);
      return { hubs, people: CAST.filter((p) => has(p.name)).map(({ role: _r, ...p }) => p), get };
    };
    let found = find(typed);
    let corrected: string | null = null;
    if (!found.hubs.length && typed.replace(/\s/g, "").length >= 4) {
      // mehd's typo fallback, roughly: the known title sharing the most letter pairs
      const pairs = (s: string) => new Set([...s.toLowerCase().replace(/[^a-z0-9]/g, "")].map((c, i, a) => c + (a[i + 1] ?? "")));
      const q = pairs(typed);
      const score = (t: string) => {
        const p = pairs(t.slice(0, typed.length + 1));
        return (2 * [...q].filter((x) => p.has(x)).length) / (q.size + p.size);
      };
      const best = [...MOVIES, ...SHOWS].map((m) => m.title).concat(Object.values(REMOTE).map((t) => t.meta!.title))
        .map((t) => [score(t), t] as const).sort((a, b) => b[0] - a[0])[0];
      if (best && best[0] >= 0.6) {
        corrected = best[1];
        found = find(corrected);
      }
    }
    return later({ ...found, corrected });
  },
  sectionSorts: () => later({ sorts: [
    { key: "titleSort", title: "Title" }, { key: "addedAt", title: "Date Added" },
    { key: "originallyAvailableAt", title: "Release Date" }] }),
  sectionLetters: (id, unwatched) => {
    const counts = new Map<string, number>();
    for (const it of demoLibrary(id, { sort: "titleSort", desc: false, unwatched })) {
      const c = /^[a-z]/i.test(it.title) ? it.title[0].toUpperCase() : "#";
      counts.set(c, (counts.get(c) ?? 0) + 1);
    }
    return later({ letters: [...counts].map(([key, count]) => ({ key, title: key, count })) });
  },
  sectionGroups: (id, attr) => {
    const values = [...new Set((id === "1" ? MOVIES : SHOWS).map((it) => demoGroupOf(attr, it)).filter(Boolean))].sort();
    return later({ groups: values.map((v) => ({ id: v, title: attr === "decade" ? `${v}s` : v })) });
  },
  item: (id) => {
    const it = find(id);
    return it ? later(detail(it)) : Promise.reject(new Error("not found"));
  },
  children: (id) => {
    const s = SHOWS.find((x) => x.id === id);
    if (s) return later({ items: [season(s.id, s.title, 1), season(s.id, s.title, 2)] });
    const m = /^(.+)-s(\d+)$/.exec(id);
    const sh = m && SHOWS.find((x) => x.id === m[1]);
    return later({ items: sh ? Array.from({ length: 8 }, (_, i) => episode(sh.id, sh.title, Number(m![2]), i + 1, i === 2 ? 0.6 : 0)) : [] });
  },
  related: () => later({ hubs: [{ id: "movie.similar", title: "More Like This", items: MOVIES.slice(4, 14) }] }),
  franchise: (id) => (id === DUNE_REF.id ? later(demoFranchise()) : Promise.reject(new Error("not found"))),
  franchises: () => later({ items: [{ ...movie("726871", "Dune", 1984), source: "reclinarr" as const, type: "franchise",
    subtitle: "4 films · 1984–2026", backdrop: art("Dune Collection", 1920, 1080, false), child_count: 4, leaf_count: 3 },
  ...["Alien", "Mad Max", "Star Wars", "The Matrix", "TRON"].map((t, i) => ({ ...movie(`fr${i}`, t, 1979 + i * 5), source: "reclinarr" as const,
    type: "franchise", subtitle: `${3 + i} films · ${1979 + i * 5}–2024`, child_count: 3 + i, leaf_count: 3 + i - (i % 2) }))] }),
  person: (id, name): Promise<PersonPage> => later({
    id, name, photo: CAST.find((c) => c.id === id)?.photo ?? null,
    bio: id === "p1" ? "Demo bio. Real ones come from Plex's own people pages." : null,
    born: id === "p1" ? "1975-04-10" : null, birthplace: id === "p1" ? "White Plains, New York, USA" : null,
    items: id === "p3" ? [] : [GT, MOVIES[7], HOMESTEAD],
  }),
  setWatched: () => later({ ok: true }),
  artwork: (id: string, kind: ArtKind) => {
    const t = find(id)?.title ?? "Demo";
    const providers = ["gracenote", "tmdb", "fanarttv", "tvdb"];
    return later({
      items: Array.from({ length: kind === "poster" ? 23 : 9 }, (_, i) => ({
        id: `${kind}-${i}`, selected: i === 0, provider: providers[i % providers.length],
        image: kind === "poster" ? art(`${t} ${i + 1}`, 300, 450) : art(`${t} ${i + 1}`, 480, 270),
      })),
    });
  },
  setArtwork: () => later({ ok: true }),
  matches: (id: string, title: string, year: number | null): Promise<MatchResults> => {
    const it = find(id);
    const t = title || it?.title || "Demo";
    const y = year ?? it?.year ?? null;
    const current = `plex://movie/${id}`;
    return later({
      current,
      items: [
        { guid: current, title: it?.title ?? t, year: it?.year ?? null, summary: SUMMARY, image: it?.poster ?? null, current: true },
        { guid: `plex://movie/${id}-b`, title: t, year: y ? y - 1 : null, summary: "A different film with the same name.", image: art(`${t} (other)`, 300, 450), current: false },
        { guid: `plex://movie/${id}-c`, title: `${t} Pounds`, year: y, summary: "Close, but no.", image: art(`${t} Pounds`, 300, 450), current: false },
        { guid: `plex://movie/${id}-r`, title: `RiffTrax: ${t}`, year: y, summary: "Three men talk over the movie.", image: null, current: false },
      ],
    }, 400);
  },
  fixMatch: () => later({ ok: true, refreshed: true }, 700),
  play: (id, resume = true) => {
    const it = find(id);
    if (!it) return Promise.reject(new Error("not found"));
    park = null;
    endPlayback();
    const dur = it.duration_ms || 3_000_000;
    const from = resume ? it.view_offset_ms : 0;
    // an intro just ahead of wherever it starts, and credits at the end, so Skip shows up in demo
    const markers = [
      { type: "intro" as const, start_ms: from + 3000, end_ms: from + 60_000, final: false },
      { type: "credits" as const, start_ms: dur - 240_000, end_ms: dur, final: true },
    ];
    const ep = /^(.+)-s(\d+)e(\d+)$/.exec(id);
    const next = ep && Number(ep[3]) < 8 ? find(`${ep[1]}-s${ep[2]}e${Number(ep[3]) + 1}`) ?? null : null;
    playing = { id, title: it.title, item: it, position_ms: from, duration_ms: dur, paused: false, ended: false, markers, next };
    tracks = {
      audio: [{ id: 1, label: "English (EAC3 5.1)", language: "en", forced: false, external: false, selected: true },
        { id: 2, label: "Español (AC3 5.1)", language: "es", forced: false, external: false, selected: false }],
      subtitle: [{ id: 1, label: "English Forced (SRT)", language: "en", forced: true, external: false, selected: false },
        { id: 2, label: "English (SRT)", language: "en", forced: false, external: false, selected: true },
        { id: 3, label: "English SDH (SRT External)", language: "en", forced: false, external: true, selected: false }],
    };
    ticker = setInterval(() => {
      if (playing && !playing.paused) playing = { ...playing, position_ms: Math.min(playing.position_ms + 1000, playing.duration_ms) };
    }, 1000);
    const p = playing;
    announce(p);
    return later({ ok: true, playing: p });
  },
  playing: () => later({ playing }, 10),
  player: (action) => {
    if (playing && (action === "next" || action === "previous")) {
      const to = action === "next" ? playing.next : playing.previous;
      if (!to) return later({ ok: false }, 10);
      if (playing.item.source === "youtube") playDemoVideo(to, true);
      else {
        endPlayback(true);
        void demoApi.play(to.id, true);
      }
      return later({ ok: true }, 10);
    }
    if (playing && action === "skip") {
      const m = markerAt(playing);
      if (m?.final && playing.next) {
        const nextId = playing.next.id; // auto-play, as mehd does at the end of an episode
        endPlayback(true);
        void demoApi.play(nextId, true);
      } else if (m?.final) endPlayback();
      else if (m) playing = { ...playing, position_ms: m.end_ms };
      return later({ ok: !!m }, 10);
    }
    if (playing && action === "pause") {
      playing = { ...playing, paused: !playing.paused };
      dispatchEvent({ type: "playback", state: playing.paused ? "paused" : "playing", ...playing });
    } else if (playing && action !== "front" && action !== "stop") {
      const step = Number(action.slice(-2)) * 1000;
      const from = playing.position_ms;
      playing = { ...playing, position_ms: Math.max(0, playing.position_ms + (action.startsWith("fwd") ? step : -step)) };
      demoSeek(from, playing.position_ms);
    } else if (action === "stop") {
      endPlayback();
    }
    return later({ ok: action !== "front" }, 10);
  },
  seekTo: (ms) => {
    if (playing) {
      const from = playing.position_ms;
      playing = { ...playing, position_ms: Math.max(0, Math.min(ms, playing.duration_ms)) };
      demoSeek(from, playing.position_ms);
    }
    return later({ ok: !!playing }, 10);
  },
  tracks: () => later(tracks, 10),
  setTrack: (kind, id) => {
    tracks = { ...tracks, [kind]: tracks[kind].map((t) => ({ ...t, selected: t.id === id })) };
    return later(tracks, 10);
  },
  settings: () => later(settings, 10),
  patchSettings: (patch) => {
    settings = {
      ...settings,
      ...(patch.taglines !== undefined ? { taglines: patch.taglines } : {}),
      ...(patch.games !== undefined ? { games: { enabled: patch.games, installed: true, installing: null } } : {}),
      ...(patch.pad_remote !== undefined ? { pad: { enabled: patch.pad_remote, connected: ["Xbox Wireless Controller"] } } : {}),
      ...(patch.spoken_replies !== undefined ? { spoken_replies: { enabled: patch.spoken_replies, available: true } } : {}),
      ...(patch.menu !== undefined ? { menu: patch.menu } : {}),
      ...(patch.tv_sleep_minutes !== undefined ? { tv_sleep_minutes: patch.tv_sleep_minutes } : {}),
      ...(patch.night_dim !== undefined ? { night_dim: patch.night_dim } : {}),
      ...(patch.match_frame_rate !== undefined ? { match_frame_rate: patch.match_frame_rate } : {}),
      ...(patch.audio_passthrough !== undefined ? { audio_passthrough: patch.audio_passthrough } : {}),
      ...(patch.audio_channels !== undefined ? { audio_channels: patch.audio_channels } : {}),
      ...(patch.sponsorblock !== undefined ? { sponsorblock: patch.sponsorblock } : {}),
      ...(patch.youtube_autoplay !== undefined ? { youtube_autoplay: patch.youtube_autoplay } : {}),
      ...(patch.screensaver !== undefined ? { screensaver: patch.screensaver } : {}),
      ...(patch.screensaver_minutes !== undefined ? { screensaver_minutes: patch.screensaver_minutes } : {}),
      ...(patch.screensaver_opens !== undefined ? { screensaver_opens: patch.screensaver_opens } : {}),
      ...(patch.animations !== undefined ? { animations: patch.animations } : {}),
      ...(patch.held_pace !== undefined ? { held_pace: patch.held_pace } : {}),
      ...(patch.switch_key !== undefined ? { switch: { key: patch.switch_key, label: patch.switch_key ? "Home page" : null, learning: false } } : {}),
    };
    return later(settings, 10);
  },
  switchStatus: () => later({ available: false, front: null, running: [], key: settings.switch.key, label: settings.switch.label }),
  flip: () => later({ front: null }),
  reboot: () => later({ ok: true }),
  installSteam: () => later({ state: "installed" as const }),
  steamGames: () => later({ signed_in: true, items: DEMO_GAMES, hosts: DEMO_HOSTS }),
  playGame: (_appid: string) => later({ launched: "launching" as const }),
  openSteam: () => later({ opened: "starting" as const }),
  learnSwitch: () => {
    settings = { ...settings, switch: { ...settings.switch, learning: true } };
    // In the demo, "pressing" the remote button: learn Home page after 2 s.
    setTimeout(() => {
      if (!settings.switch.learning) return;
      settings = { ...settings, switch: { key: 172, label: "Home page", learning: false } };
      dispatchEvent({ type: "switch-learn", key: 172, label: "Home page", error: null });
    }, 2000);
    return later(settings, 10);
  },
  cancelLearn: () => {
    settings = { ...settings, switch: { ...settings.switch, learning: false } };
    return later(settings, 10);
  },
};
