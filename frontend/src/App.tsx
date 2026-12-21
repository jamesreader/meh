import { useRef, useCallback, useEffect, useState } from "react";
import { ApiError, api, invalidate, startEventSocket, useDaemonEvents } from "./api/client";
import type { DaemonEvent, MediaItem, Section, Settings as SettingsT, TrailerChannel } from "./api/types";
import { GamesContext, MenuContext } from "./components/MainNav";
import { touch } from "./nav/idle";
import { COPY, PLAIN_TAGLINE, TaglinesContext, pickTagline } from "./copy";
import { doesFocusableExist, getCurrentFocusKey, setFocus } from "@noriginmedia/norigin-spatial-navigation";
import { isMenuKey, itemUnderFocus, pagePlay } from "./nav/focus";
import { useBack, useMediaKeys } from "./nav/keys";
import { NavProvider, restored, useNav, videoPlayer } from "./nav/router";
import { useSearchKey } from "./nav/searchKey";
import { Home } from "./screens/Home";
import { Library } from "./screens/Library";
import { Link } from "./screens/Link";
import { Person } from "./screens/Person";
import { Player } from "./screens/Player";
import { Season } from "./screens/Season";
import { Search } from "./screens/Search";
import { Settings } from "./screens/Settings";
import { RemoteTitle } from "./screens/RemoteTitle";
import { MatchReview } from "./screens/MatchReview";
import { VoiceBubble } from "./components/VoiceBubble";
import { Screensaver } from "./components/Screensaver";
import { LoadingOverlay } from "./components/LoadingOverlay";
import { beginLoading, failLoading, lookOf, startKicker, wasCancelled } from "./player/loading";
import { Title } from "./screens/Title";
import { Games } from "./screens/Games";
import { Franchise } from "./screens/Franchise";
import { Channel, YouTube } from "./screens/YouTube";
import { ArtworkPicker } from "./screens/ArtworkPicker";
import { FixMatch } from "./screens/FixMatch";
import { rowOf } from "./nav/queue";
import { setAnimations, setHeldPace } from "./nav/slide";

type Boot = "splash" | "link" | "ready" | "down";

const DEFAULT_SETTINGS: SettingsT = {
  taglines: true, menu: "top", subtitle_languages: ["en"], match_frame_rate: false, audio_passthrough: "off", sponsorblock: "button",
  audio_channels: "auto", screensaver: true, screensaver_minutes: 5, animations: true, held_pace: "steady", switch: { key: null, label: null, learning: false },
};
const SPLASH_MIN_MS = 900;

export function App() {
  return (
    <NavProvider>
      <Shell />
    </NavProvider>
  );
}

function Shell() {
  const nav = useNav();
  const [boot, setBoot] = useState<Boot>("splash");
  const [settings, setSettings] = useState<SettingsT>(DEFAULT_SETTINGS);
  const [sections, setSections] = useState<Section[]>([]);
  const [server, setServer] = useState<string | null>(null);
  const [toast, setToast] = useState<string | null>(null);
  const [tagline] = useState(() => pickTagline());
  const taglines = settings.taglines;
  const plain = (k: keyof typeof COPY) => COPY[k][taglines ? 0 : 1];
  const taglinesRef = useRef(taglines); // for event handlers that outlive a render
  taglinesRef.current = taglines;
  useEffect(() => setAnimations(settings.animations !== false), [settings.animations]);
  useEffect(() => setHeldPace(settings.held_pace ?? "steady"), [settings.held_pace]);
  // which screen is up, for the frame probe's report (nav/frames.ts)
  const screenName = nav.top.route.name;
  useEffect(() => { document.documentElement.dataset.screen = screenName; }, [screenName]);
  useSearchKey(); // a controller's Y: this screen's Search

  const load = useCallback(async () => {
    const started = Date.now();
    try {
      const s = await api.settings().catch(() => DEFAULT_SETTINGS);
      setSettings(s);
      const link = await api.linkStatus();
      if (link.state !== "linked") {
        setBoot("link");
        return;
      }
      setServer(link.server);
      const [{ sections }] = await Promise.all([api.sections(), api.home()]); // home warms the cache
      setSections(sections);
      // a reload picking up where it was (nav/router.tsx) goes straight back, no splash to sit through
      if (!restored) await new Promise((r) => setTimeout(r, Math.max(0, SPLASH_MIN_MS - (Date.now() - started))));
      setBoot("ready");
    } catch (e) {
      setBoot(e instanceof ApiError && e.status === 409 ? "link" : "down");
    }
  }, []);

  useEffect(() => {
    startEventSocket();
    load();
  }, [load]);

  // Back after a reload with focus on the menu: screens leave the menu's focus to MainNav, which
  // only sets it when a tab is picked, so put it back here.
  const menuFocus = useRef(restored ? nav.top.focus : undefined);
  useEffect(() => {
    const f = menuFocus.current;
    if (boot !== "ready" || !f || !isMenuKey(f)) return;
    menuFocus.current = undefined;
    const t = setTimeout(() => doesFocusableExist(f) && setFocus(f), 50);
    return () => clearTimeout(t);
  }, [boot]);

  // Daemon down: keep retrying quietly.
  useEffect(() => {
    if (boot !== "down") return;
    const t = setTimeout(load, 3000);
    return () => clearTimeout(t);
  }, [boot, load]);

  useEffect(() => {
    if (!toast) return;
    const t = setTimeout(() => setToast(null), 3500);
    return () => clearTimeout(t);
  }, [toast]);

  // Steam has the TV (Games): no screensaver in here meanwhile; back in MEH., the wait starts over
  const [away, setAway] = useState(false);
  const openGames = useCallback(() => {
    api.openSteam().then((r) => setToast(r.opened === "starting" ? "Starting Steam…" : "Opening Steam…"),
      () => setToast("Steam didn't open."));
  }, []);

  const onEvent = useCallback((e: DaemonEvent) => {
    if (e.type === "rebooting") setToast("Rebooting. Back in about a minute.");
    if (e.type === "pad") setToast(`${e.name} connected.`);
    if (e.type === "tv-sleep" && e.in_s > 0) setToast("TV off in a minute. Press any button to keep it on.");
    if (e.type === "switch") {
      const out = e.front !== null && e.front !== "meh" && e.front !== "mpv";
      setAway(out);
      if (!out) touch();
    }
    if (e.type === "playback" && e.state === "started" && nav.topName() !== "player") nav.push({ name: "player" });
    // Playback over (Back, Stop or the end): straight back to the screen it started from. "stopping"
    // arrives before mpv's window closes, so that screen is already there when the video goes.
    // Auto-play: the next episode starts right after, so the player stays up.
    if (e.type === "playback" && (e.state === "stopping" || e.state === "ended") && !e.continuing) nav.popIf("player");
    if (e.type === "playback" && e.state === "ended") invalidate(); // Resume points, Continue Watching, progress bars
    if (e.type === "ui" && e.show === "player" && nav.topName() !== "player") nav.push({ name: "player" });
    if (e.type === "settings") {
      const { type: _type, ...s } = e;
      setSettings(s as SettingsT);
    }
    if (e.type === "send" && e.done) {
      setToast(e.done.state === "sent" ? `${e.done.title} is in ${e.to}'s folder.` : `${e.done.title} didn't get to ${e.to}. ${e.done.error ?? ""}`);
    }
    if (e.type === "library") invalidate("library"); // new on Plex: Home, rows and search pick it up quietly
    if (e.type === "arrival") {
      invalidate(); // it's in the library now: rows, search and its title page
      setToast(taglinesRef.current ? `It's here: ${e.title}. You seemed interested at the time.` : `It's here: ${e.title}.`);
    }
    if (e.type === "playback" && e.state === "transcoding") setToast("This file won't play directly. Plex is converting it.");
    if (e.type === "playback" && e.state === "upgraded" && e.note) setToast(e.note);
    if (e.type === "link" && e.state === "linked") load();
  }, [nav, load]);
  useDaemonEvents(onEvent);

  // Play/Pause: in the player it pauses and resumes; browsing, on a card, it plays that card's
  // title at once (a show: its next episode; a season: its first unwatched), as Plex's remote does.
  useMediaKeys({
    onPlayPause: () => {
      const item = itemUnderFocus();
      if (nav.topName() === "player") api.player("pause").catch(() => undefined);
      else if (item) void playNow(item);
      else if (pagePlay.current) pagePlay.current();
      else api.player("pause").catch(() => undefined);
    },
  });
  // Back on a pushed screen goes back; on a tab it goes Home; on Home it does nothing.
  useBack(() => {
    if (nav.pop()) return;
    if (nav.top.route.name === "home") return;
    // On the menu, the highlight goes to Home too: the tab left highlighted would open itself again
    // (a tab opens when it's highlighted), and Back would seem to do nothing.
    const at = getCurrentFocusKey();
    const home = isMenuKey(at) ? (at.startsWith("side:") ? "side:home" : "tab:home") : undefined;
    if (home && doesFocusableExist(home)) setFocus(home);
    nav.root({ name: "home" }, home);
  });

  // Every play puts the loading screen up on the press itself (player/loading.ts), before mehd
  // answers; mehd's "ready" (the first real frame) takes it down. Back on it cancels.
  const playError = (e: unknown, fallback: string = plain("playFailed")) =>
    e instanceof ApiError && e.status === 503 ? plain("playerMissing")
      : e instanceof ApiError && e.status === 404 ? "Plex doesn't have a file it can play for this." : fallback;
  const started = async (n: number, request: Promise<unknown>, fallback?: string) => {
    try {
      await request;
      if (wasCancelled(n)) {
        api.player("stop").catch(() => undefined); // Back got there before mehd did
        return;
      }
      if (nav.topName() !== "player") nav.push({ name: "player" });
    } catch (e) {
      if (!wasCancelled(n)) failLoading(n, playError(e, fallback));
    }
  };

  const onPlay = useCallback(async (item: MediaItem, resume: boolean) => {
    const n = beginLoading(lookOf(item, startKicker(item, resume)), item.id);
    await started(n, api.play(item.id, resume));
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [nav, taglines]);

  const playVideo = useCallback(async (video: MediaItem) => {
    const n = beginLoading(lookOf(video, startKicker(video, true)), video.id);
    await started(n, api.playVideo(video, rowOf(video.id)), "YouTube isn't answering right now.");
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [nav, taglines]);
  videoPlayer.current = (v) => void playVideo(v);
  const startPark = useCallback(async (c: TrailerChannel) => {
    // which trailer comes first is mehd's pick: its art and name arrive with mehd's "loading"
    const n = beginLoading({ kicker: `Trailer Park · ${c.title}`, title: "Rolling…" });
    await started(n, api.trailerPark(c.id), "YouTube isn't answering right now.");
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [nav, taglines]);

  const playNow = async (item: MediaItem) => {
    if (item.source === "youtube") return playVideo(item);
    if (item.type === "movie" || item.type === "episode") return onPlay(item, true);
    if (item.type === "clip") return onPlay(item, false);
    if (item.type !== "show" && item.type !== "season") return;
    const n = beginLoading(lookOf(item, "Starting")); // up while we find the episode
    try {
      let ep: MediaItem | null | undefined;
      if (item.type === "show") ep = (await api.item(item.id)).on_deck;
      else {
        const eps = (await api.children(item.id)).items;
        ep = eps.find((e) => !e.watched) ?? eps[0];
      }
      if (wasCancelled(n)) return;
      if (ep) return onPlay(ep, true);
      failLoading(n, "Nothing in it to play yet.");
    } catch {
      failLoading(n, plain("playFailed"));
    }
  };

  let screen: React.ReactNode = null;
  if (boot === "splash") {
    screen = (
      <div className="splash">
        <div className="logo logo-huge">MEH.</div>
        <p>{taglines ? tagline : PLAIN_TAGLINE}</p>
      </div>
    );
  } else if (boot === "link") {
    screen = <Link onLinked={load} />;
  } else if (boot === "down") {
    screen = <div className="center-screen"><p>{plain("daemonDown")}</p></div>;
  } else {
    const r = nav.top.route;
    const key = `${nav.stack.length}:${JSON.stringify(r)}`;
    if (r.name === "home") screen = <Home key={key} sections={sections} />;
    else if (r.name === "library") screen = <Library key={key} sectionId={r.sectionId} title={r.title} sections={sections} />;
    else if (r.name === "search") screen = <Search key={key} sections={sections} toast={setToast} />;
    else if (r.name === "settings") screen = <Settings key={key} sections={sections} settings={settings} onChange={setSettings} server={server} toast={setToast} />;
    else if (r.name === "title" && r.id.includes(":")) screen = <RemoteTitle key={key} id={r.id} onPlay={onPlay} toast={setToast} />;
    else if (r.name === "title") screen = <Title key={key} id={r.id} onPlay={onPlay} toast={setToast} />;
    else if (r.name === "franchise") screen = <Franchise key={key} id={r.id} title={r.title} onPlay={onPlay} />;
    else if (r.name === "season") screen = <Season key={key} id={r.id} showId={r.showId} showTitle={r.showTitle} onPlay={onPlay} />;
    else if (r.name === "person") screen = <Person key={key} id={r.id} name={r.personName} photo={r.photo} />;
    else if (r.name === "artwork") screen = <ArtworkPicker key={key} id={r.id} kind={r.kind} title={r.title} toast={setToast} />;
    else if (r.name === "match") screen = <FixMatch key={key} id={r.id} title={r.title} year={r.year} toast={setToast} />;
    else if (r.name === "youtube") screen = <YouTube key={key} sections={sections} startPark={startPark} />;
    else if (r.name === "games") screen = <Games key={key} sections={sections} openSteam={openGames} toast={setToast} />;
    else if (r.name === "matchcheck") screen = <MatchReview key={key} toast={setToast} />;
    else if (r.name === "channel") screen = <Channel key={key} id={r.id} title={r.title} />;
    else if (r.name === "player") screen = <Player key={key} toast={setToast} />;
  }

  return (
    <TaglinesContext.Provider value={taglines}>
      <MenuContext.Provider value={settings.menu}>
       <GamesContext.Provider value={!!(settings.games?.enabled && settings.games.installed)}>
        <div className={`app menu-${settings.menu}`}>
          {screen}
          {toast && <div className="toast">{toast}</div>}
          <LoadingOverlay taglines={taglines} />
          <VoiceBubble />
          <Screensaver enabled={settings.screensaver && !away} minutes={settings.screensaver_minutes} ready={boot === "ready"} opens={settings.screensaver_opens === true} />
        </div>
       </GamesContext.Provider>
      </MenuContext.Provider>
    </TaglinesContext.Provider>
  );
}

