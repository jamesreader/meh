import { FocusContext, doesFocusableExist, getCurrentFocusKey, setFocus, useFocusable } from "@noriginmedia/norigin-spatial-navigation";
import { useCallback, useEffect, useRef, useState } from "react";
import { ApiError, api, useDaemonEvents } from "../api/client";
import { markerAt, type Marker, type ParkMatch, type Person, type Playing, type PlayerTracks, type TitleDetail, type TitleStateName,
  type TvPicture, type VideoState, type YouTubePlaylist } from "../api/types";
import { Button } from "../components/Button";
import { Icon } from "../components/Icon";
import { Clock } from "../components/MainNav";
import { PersonCard } from "../components/PersonCard";
import { Picker, type PickerOption } from "../components/Picker";
import { Row } from "../components/Row";
import { SendButton } from "../components/Send";
import { UpgradeButton, copyNote } from "../components/Upgrade";
import { useInitialFocus } from "../nav/focus";
import { PLAY_PAUSE_KEYS, useBack } from "../nav/keys";
import { useNav } from "../nav/router";
import { SHELL } from "../shell";
import { clock } from "../util";
import { beginLoading, failLoading, loadState, wasCancelled } from "../player/loading";

const IDLE_MS = 5000;

/**
 * Skip intro / Skip credits, bottom right over the video while Plex's marker lasts (Plex's
 * behavior). With the controls away, OK skips; with them up, it's a button like the others.
 */
function SkipButton({ marker, next, hot, onSkip }: { marker: Marker; next: boolean; hot: boolean; onSkip: () => void }) {
  const { ref, focused } = useFocusable<HTMLButtonElement>({ focusKey: "pl:skip", onEnterPress: onSkip });
  return (
    <button ref={ref} type="button" tabIndex={-1} onClick={onSkip}
      className={`skip-pill${focused || hot ? " hot" : ""}`}>
      <Icon name="skip" className="btn-icon" />
      {marker.type === "intro" ? "Skip intro" : marker.type === "sponsor" ? (marker.category === "interaction" ? "Skip the plug" : "Skip sponsor")
        : marker.final && next ? "Next episode" : "Skip credits"}
    </button>
  );
}

/**
 * The scrub bar: Up from the controls, or Left/Right straight from the video in the shell.
 * Left/Right move a marker, 5 s a press and faster while held (15 s, 30 s, then a minute), with
 * Plex's preview picture of that spot when the file has them; it jumps there a moment after you
 * stop, or at once on OK.
 */
type Step = (d: "left" | "right") => void;

function Scrubber({ p, onSeek, onHide, control }: {
  p: Playing;
  onSeek: (ms: number) => void;
  onHide: () => void;
  control: { current: Step | null };
}) {
  const [target, setTarget] = useState<number | null>(null);
  const live = useRef({ p, target: null as number | null, at: 0, streak: 0, timer: 0 });
  live.current.p = p;
  const go = (ms: number) => {
    window.clearTimeout(live.current.timer);
    live.current.target = null;
    setTarget(null);
    onSeek(ms);
  };
  useEffect(() => () => window.clearTimeout(live.current.timer), []);
  const step: Step = (d) => {
    const s = live.current;
    const now = performance.now();
    if (now - s.at < 70) return; // a held key repeats ~25 times a second: take about 12
    s.streak = now - s.at < 450 ? s.streak + 1 : 0;
    s.at = now;
    const by = s.streak > 20 ? 60_000 : s.streak > 10 ? 30_000 : s.streak > 3 ? 15_000 : 5_000;
    const from = s.target ?? s.p.position_ms;
    const next = Math.max(0, Math.min(from + (d === "left" ? -by : by), s.p.duration_ms - 1000));
    s.target = next;
    setTarget(next);
    window.clearTimeout(s.timer);
    s.timer = window.setTimeout(() => go(next), 900);
  };
  control.current = step;
  const { ref, focused } = useFocusable<HTMLDivElement>({
    focusKey: "pl:scrub",
    onArrowPress: (d) => {
      if (d === "up") {
        // Trailer Park: its buttons are above the bar; otherwise nothing is, so Up puts the
        // controls away (James, 2026-12-16)
        const to = ["pk:act", "pk:later"].find((k) => doesFocusableExist(k));
        if (to) setFocus(to);
        else onHide();
        return false;
      }
      if (d === "down") {
        setFocus("pl:pause"); // straight back to Play/Pause, not whatever sits under the bar's left end
        return false;
      }
      step(d as "left" | "right");
      return false;
    },
    onEnterPress: () => {
      if (live.current.target !== null) go(live.current.target);
    },
  });
  const at = target ?? p.position_ms;
  const pct = p.duration_ms ? Math.min(100, (at / p.duration_ms) * 100) : 0;
  return (
    <div ref={ref} className={`progress${focused ? " focused" : ""}${target !== null ? " scrubbing" : ""}`}>
      {target !== null && p.thumbs && (
        <div className="progress-preview" style={{ left: `clamp(8rem, ${pct}%, calc(100% - 8rem))` }}>
          <img src={`/api/player/thumb?at=${Math.round(target / 2000) * 2000}`} alt="" />
          <span>{clock(target)}</span>
        </div>
      )}
      <div className="progress-bar"><div style={{ width: `${pct}%` }} /></div>
      {focused && <div className="progress-knob" style={{ left: `${pct}%` }} />}
      <div className="progress-times">
        <span>{clock(at)}</span>
        <span>-{clock(p.duration_ms - at)}</span>
      </div>
    </div>
  );
}

/** What the trailer is for, always on screen in Trailer Park (James: the title, and one button). */
function parkLine(m: ParkMatch | null, override?: TitleStateName): string {
  if (!m) return "Couldn't tell which movie this is.";
  const st = override ?? m.state;
  const what = `${m.title}${m.year ? ` (${m.year})` : ""}`;
  if (st === "play") return `${what} · in your library`;
  if (st === "get") return `${what} · not in your library`;
  if (st === "unavailable") return what;
  return `${what} · on its way`;
}

/** Trailer Park's buttons: the one that acts on the movie, Watch later, Next trailer. */
function ParkBar({ p, toast, onPlayMovie, got, setGot }: {
  p: Playing;
  toast: (m: string) => void;
  onPlayMovie: (id: string) => void;
  got: Record<string, TitleStateName>; // what Get It did this session (the daemon's match is from before)
  setGot: (f: (g: Record<string, TitleStateName>) => Record<string, TitleStateName>) => void;
}) {
  const park = p.trailer_park!;
  const m = park.match;
  const st = m?.key ? got[m.key] ?? m.state : m?.state;
  const get = async () => {
    if (!m?.key) return;
    try {
      await api.getIt(m.key);
      setGot((g) => ({ ...g, [m.key!]: "acquiring" }));
      toast(`Getting ${m.title}. The trailers keep rolling.`);
    } catch {
      toast("Radarr didn't take that one.");
    }
  };
  const later = async () => {
    await api.saveForLater(p.item, true).catch(() => undefined);
    toast("Saved for later: it's on YouTube's tab.");
  };
  return (
    <div className="park-bar">
      {st === "play" && m?.id && <Button focusKey="pk:act" primary icon="play" onPress={() => onPlayMovie(m.id!)}>Play the movie</Button>}
      {st === "get" && <Button focusKey="pk:act" primary icon="download" onPress={() => void get()}>Get It</Button>}
      {st && st !== "play" && st !== "get" && st !== "unavailable" && (
        <Button focusKey="pk:act" icon="clock" onPress={() => toast(`${m!.title} is on its way.`)}>On its way</Button>
      )}
      <Button focusKey="pk:later" icon="clock" onPress={() => void later()}>Watch later</Button>
      <Button focusKey="pk:next" icon="skip" onPress={() => api.nextTrailer().catch(() => undefined)}>Next trailer</Button>
    </div>
  );
}

/** A YouTube video's own buttons: Star (in a hand-picked row), Watch later, and with Google sign-in,
 * Like and Subscribe. */
function VideoButtons({ p, toast, onChannel }: { p: Playing; toast: (m: string) => void; onChannel: () => void }) {
  const v = p.item;
  const [st, setSt] = useState<VideoState | null>(null);
  useEffect(() => {
    api.videoState(v.id).then(setSt, () => undefined);
  }, [v.id]);
  const later = async () => {
    const on = !st?.saved;
    await api.saveForLater(v, on).catch(() => undefined);
    setSt((x) => x && { ...x, saved: on });
    toast(on ? "Saved for later." : "Off the list.");
  };
  const star = async () => {
    const on = !st?.starred;
    try {
      const r = await api.starVideo(v.id, on);
      setSt((x) => x && { ...x, starred: on });
      toast(on ? `Starred. It's first in ${r.list} now.` : `Unstarred.`);
    } catch {
      toast("That didn't take.");
    }
  };
  const like = async () => {
    const r = st?.rating === "like" ? "none" : "like";
    try {
      await api.rateVideo(v.id, r);
      setSt((x) => x && { ...x, rating: r });
    } catch {
      toast("YouTube didn't take that.");
    }
  };
  const [lists, setLists] = useState<YouTubePlaylist[] | null>(null);
  const openLists = async () => {
    try {
      const r = await api.youtubePlaylists();
      if (r.items.length) setLists(r.items);
      else toast("You don't have any playlists on YouTube yet.");
    } catch {
      toast("YouTube didn't answer.");
    }
  };
  const saveTo = async (l: YouTubePlaylist) => {
    setLists(null);
    setFocus("yt:save");
    try {
      await api.saveToPlaylist(l.id, v);
      toast(`Saved to ${l.title}.`);
    } catch {
      toast("YouTube didn't take that.");
    }
  };
  const sub = async () => {
    if (!v.channel_id) return;
    const on = !st?.subscribed;
    try {
      await api.subscribe(v.channel_id, on);
      setSt((x) => x && { ...x, subscribed: on });
      toast(on ? `Subscribed to ${v.channel}.` : `Unsubscribed from ${v.channel}.`);
    } catch {
      toast("YouTube didn't take that.");
    }
  };
  return (
    <>
      {st?.list && <Button focusKey="yt:star" icon={st.starred ? "starred" : "star"} onPress={() => void star()}>{st.starred ? "Starred" : "Star"}</Button>}
      <Button focusKey="yt:later" icon={st?.saved ? "check" : "clock"} onPress={() => void later()}>{st?.saved ? "Saved" : "Watch later"}</Button>
      {st?.signed_in && <Button focusKey="yt:like" icon={st.rating === "like" ? "check" : "like"} onPress={() => void like()}>{st.rating === "like" ? "Liked" : "Like"}</Button>}
      {st?.signed_in && v.channel_id && (
        <Button focusKey="yt:sub" icon={st.subscribed ? "check" : "youtube"} onPress={() => void sub()}>{st.subscribed ? "Subscribed" : "Subscribe"}</Button>
      )}
      {st?.signed_in && <Button focusKey="yt:save" icon="menu" onPress={() => void openLists()}>Save to playlist</Button>}
      {v.channel_id && <Button focusKey="yt:channel" icon="more" onPress={onChannel}>More from {v.channel}</Button>}
      {lists && (
        <Picker title="Save to playlist" options={lists.map((l, i) => ({ id: i, label: l.title, detail: `${l.count} videos`, selected: false }))}
          onPick={(o) => void saveTo(lists[o.id ?? 0])}
          onClose={() => {
            setLists(null);
            setFocus("yt:save");
          }} />
      )}
    </>
  );
}

/**
 * Now playing, laid out like Plex's player: transport in the middle, audio and subtitles on the
 * left, Back to video on the right (Back stops, so no Stop button: James), the cast one press Down. OK or an arrow in the video brings it up with
 * Play/Pause in focus; it goes back to the video after a few idle seconds, and stays while paused.
 * Back stops playback, here as in mpv, and returns to the screen it started from (Plex's behavior).
 * In the native shell the controls float over the video and fade away; the remote's OK and
 * arrows bring them back. In a plain browser they show instead of the video (mpv's own window).
 */
export function Player({ toast }: { toast: (m: string) => void }) {
  const nav = useNav();
  const [p, setP] = useState<Playing | null>(null);
  const [tracks, setTracks] = useState<PlayerTracks | null>(null);
  const [picker, setPicker] = useState<"audio" | "subtitle" | null>(null);
  const [canFront, setCanFront] = useState(false);
  const { ref, focusKey } = useFocusable<HTMLDivElement>({ focusKey: "player", trackChildren: true });

  // Nothing playing and nothing on its way (mehd restarted under it, say): don't sit here over
  // the last frame; back where it started, after a second look.
  const gone = useRef(0);
  const refresh = useCallback(() => {
    api.playing().then((r) => {
      setP(r.playing);
      gone.current = r.playing || loadState() ? 0 : gone.current + 1;
      if (gone.current >= 2) nav.popIf("player");
    }, () => undefined);
  }, [nav]);
  const loadTracks = useCallback(() => {
    api.tracks().then(setTracks, () => undefined);
  }, []);

  useEffect(() => {
    refresh();
    loadTracks();
    // Not "is mpv's window up yet": right after Play it often isn't, and then the controls never
    // went back to the video (James, 300). Asking for the video when there is none is harmless.
    api.switchStatus().then((s) => setCanFront(s.available), () => undefined);
    const t = setInterval(refresh, 1000);
    return () => clearInterval(t);
  }, [refresh, loadTracks]);

  // Back to the video after a few idle seconds, unless paused or a picker is open. In the shell
  // that means fading the controls out over the video; otherwise, mpv's window to the front.
  const [shown, setShown] = useState(!SHELL);
  const idle = useRef<number | undefined>(undefined);
  const paused = p?.paused ?? false;
  const arm = useCallback(() => {
    window.clearTimeout(idle.current);
    if (paused || picker || !(SHELL || canFront)) return;
    idle.current = window.setTimeout(() => {
      if (SHELL) setShown(false);
      else api.player("front").catch(() => undefined);
    }, IDLE_MS);
  }, [canFront, paused, picker]);
  // the marker we're in, for Skip (read from key handlers without rebinding them every second)
  const marker = p ? markerAt(p) : null;
  const markerRef = useRef<Marker | null>(null);
  markerRef.current = marker;
  const skip = useCallback(() => {
    api.player("skip").then(refresh, () => undefined);
  }, [refresh]);
  const parkRef = useRef(false);
  parkRef.current = !!p?.trailer_park;
  const hide = useCallback(() => {
    window.clearTimeout(idle.current);
    if (SHELL) setShown(false);
    else if (canFront) api.player("front").catch(() => undefined);
  }, [canFront]);
  const reveal = useCallback(() => {
    setShown(true);
    // Trailer Park: straight to the movie's button (Get It / Play); otherwise OK again skips, or pauses
    setFocus(parkRef.current ? "pk:act" : markerRef.current ? "pl:skip" : "pl:pause");
    if (parkRef.current) window.setTimeout(() => getCurrentFocusKey() !== "pk:act" && setFocus("pk:later"), 0);
  }, []);
  useEffect(() => {
    if (paused) setShown(true); // paused: the controls stay
  }, [paused]);

  const scrub = useRef<Step | null>(null);

  // Dim / Brighten: the TV's night and day picture presets, through the TV's own menu (a few seconds)
  const [pic, setPic] = useState<TvPicture | null>(null);
  const [picBusy, setPicBusy] = useState(false);
  useEffect(() => {
    api.tvPicture().then(setPic, () => undefined);
  }, []);
  const dimmed = !!pic && pic.values.backlight !== undefined && pic.values.backlight === pic.presets.night?.backlight;
  const toggleDim = async () => {
    if (!pic || picBusy) return;
    setPicBusy(true);
    try {
      setPic(await api.changePicture({ preset: dimmed ? "day" : "night" }));
    } catch (e) {
      toast(e instanceof ApiError && e.status === 409 ? "The TV isn't on MEH.'s input." : "The TV didn't take it.");
    } finally {
      setPicBusy(false);
    }
  };

  // Shell, controls away: the remote's keys act on the video. OK and Up/Down bring the controls
  // back, Left/Right scrub, Play/Pause keys just pause. Back falls through
  // to useBack, which stops (Plex).
  useEffect(() => {
    if (!SHELL || shown) return;
    const onKey = (e: KeyboardEvent) => {
      const k = e.key;
      if (k === "Enter" && markerRef.current && !parkRef.current) skip(); // the Skip button is up: OK skips (Plex)
      else if (k === "ArrowRight" && parkRef.current) api.nextTrailer().catch(() => undefined); // Trailer Park: on to the next
      else if (k === "Enter" || k === "ArrowUp" || k === "ArrowDown") reveal();
      else if (k === "ArrowLeft" || k === "ArrowRight") {
        // Scrub right away (James): up come the controls with the scrub bar in focus, already
        // moving; holding the key keeps it going from there.
        setShown(true);
        setFocus("pl:scrub");
        scrub.current?.(k === "ArrowLeft" ? "left" : "right");
      } else if (k === " " || PLAY_PAUSE_KEYS.has(k)) {
        api.player("pause").then(refresh, () => undefined);
      } else return;
      e.preventDefault();
      e.stopImmediatePropagation();
    };
    window.addEventListener("keydown", onKey, true);
    return () => window.removeEventListener("keydown", onKey, true);
  }, [shown, reveal, refresh, skip]);

  // The page itself goes see-through while something plays, so the video shows behind it (and
  // with nothing playing, mpv's last frame stays hidden).
  const hasVideo = p !== null;
  useEffect(() => {
    if (!SHELL || !hasVideo) return;
    document.documentElement.classList.add("meh-video");
    return () => document.documentElement.classList.remove("meh-video");
  }, [hasVideo]);
  useEffect(() => {
    arm();
    const onKey = () => arm();
    window.addEventListener("keydown", onKey, true);
    return () => {
      window.clearTimeout(idle.current);
      window.removeEventListener("keydown", onKey, true);
    };
  }, [arm]);

  useDaemonEvents((e) => {
    if (e.type === "tracks") setTracks({ audio: e.audio, subtitle: e.subtitle });
    if (e.type === "playback" && e.state !== "ended") setP(e);
    if (e.type === "ui" && e.show === "player") {
      reveal(); // up again from the video: OK now pauses
      arm();
    }
    if (e.type === "ui" && e.show === "video" && SHELL) setShown(false);
  });

  // Trailer Park moved on: the buttons were for the last trailer; keep focus on this one's
  const playingId = p?.item.id;
  useEffect(() => {
    if (!playingId) return;
    const t = window.setTimeout(() => {
      const k = getCurrentFocusKey();
      if (k && doesFocusableExist(k)) return;
      setFocus(["pk:act", "pk:later", "pl:pause"].find((x) => doesFocusableExist(x)) ?? "pl:pause");
    }, 0);
    return () => window.clearTimeout(t);
  }, [playingId]);
  useInitialFocus(p !== null, () => (p?.trailer_park ? (doesFocusableExist("pk:act") ? "pk:act" : "pk:later") : "pl:pause"));

  // Who's in it, a press below the controls (James: see the cast while watching). An episode
  // without its own credits falls back to the show's.
  const [cast, setCast] = useState<Person[]>([]);
  const [detail, setDetail] = useState<TitleDetail | null>(null); // a movie's copy: the note and Upgrade
  const itemId = p?.item.source === "plex" ? p.item.id : undefined; // a YouTube video has no cast
  const showId = p?.item.grandparent_id;
  useEffect(() => {
    if (!itemId) return;
    let live = true;
    api.item(itemId).then(async (d) => {
      if (live) setDetail(d);
      let people = d.cast;
      if (!people.length && showId) people = (await api.item(showId)).cast;
      if (live) setCast(people);
    }).catch(() => undefined);
    return () => { live = false; };
  }, [itemId, showId]);
  // The cast row only exists after Down from the controls (it would cover the movie otherwise);
  // Up or Back from it puts it away again.
  const [castOpen, setCastOpen] = useState(false);
  const [parkGot, setParkGot] = useState<Record<string, TitleStateName>>({});
  useEffect(() => {
    if (!shown) return;
    const onKey = (e: KeyboardEvent) => {
      const at = getCurrentFocusKey() ?? "";
      if (e.key === "ArrowDown" && !castOpen && cast.length && /^pl:(subs|audio|back30|pause|fwd30|video|who|dim)$/.test(at)) {
        setCastOpen(true);
        window.setTimeout(() => setFocus("pl-cast:0"), 0);
      } else if (e.key === "ArrowUp" && at.startsWith("pl-cast:")) {
        setCastOpen(false);
        setFocus("pl:pause");
      } else return;
      e.preventDefault();
      e.stopImmediatePropagation();
    };
    window.addEventListener("keydown", onKey, true);
    return () => window.removeEventListener("keydown", onKey, true);
  }, [shown, castOpen, cast.length]);
  const openPerson = (person: Person) =>
    person.id && nav.push({ name: "person", id: person.id, personName: person.name, photo: person.photo });

  const backToVideo = () => api.player("front").catch(() => undefined);
  const stop = () => {
    nav.popIf("player"); // back where playback started, before the daemon's "stopping" arrives
    api.player("stop").catch(() => undefined); // mehd reports the position to Plex, then closes mpv
  };
  useBack(() => {
    if (picker) return false; // the picker closes first
    if (getCurrentFocusKey()?.startsWith("pl-cast:")) {
      setCastOpen(false);
      setFocus("pl:pause"); // out of the cast row first; Back again stops
      return;
    }
    stop();
  });

  const closePicker = (kind: "audio" | "subtitle") => {
    setPicker(null);
    setTimeout(() => setFocus(kind === "audio" ? "pl:audio" : "pl:subs"), 0);
  };

  const pick = async (kind: "audio" | "subtitle", o: PickerOption) => {
    closePicker(kind);
    try {
      setTracks(await api.setTrack(kind, o.id));
    } catch (e) {
      toast(e instanceof ApiError ? "That track didn't take." : "Something went wrong.");
    }
  };

  if (!p) return <div className="center-screen" />;
  const park = p.trailer_park;
  const item = p.item;
  const isVideo = item.source === "youtube";
  const parkState = park?.match?.key ? parkGot[park.match.key] : undefined;
  const toChannel = () => {
    if (!item.channel_id) return;
    const ch = { name: "channel" as const, id: item.channel_id, title: item.channel ?? "Channel" };
    stop();
    window.setTimeout(() => nav.push(ch), 0);
  };
  const playMovie = (id: string) => {
    const m = park?.match;
    const n = beginLoading({ kicker: "Starting", title: m?.title ?? "The movie", sub: m?.year ? String(m.year) : undefined }, id);
    api.play(id, true).catch(() => !wasCancelled(n) && failLoading(n, "That didn't play."));
  };
  const audio = tracks?.audio.find((t) => t.selected);
  const sub = tracks?.subtitle.find((t) => t.selected);

  return (
    <FocusContext.Provider value={focusKey}>
      <div className={`player${SHELL ? " player-shell" : ""}${shown ? "" : " player-away"}`}>
        {!SHELL && item.backdrop && <div className="title-backdrop dim" style={{ backgroundImage: `url("${item.backdrop}")` }} />}
        <div ref={ref} className="player-panel">
          <div className="title-kicker">{park ? `Trailer Park · ${park.channel_title}` : p.paused ? "Paused" : isVideo ? "YouTube" : "Now playing"}</div>
          <h1>{item.type === "episode" ? item.episode_title : item.title}</h1>
          {item.type === "episode" && <div className="player-sub">{item.title} · {item.subtitle.split("  ")[0]}</div>}
          {isVideo && !park && <div className="player-sub">{item.subtitle}</div>}
          {!isVideo && detail?.id === item.id && detail.quality && <div className="player-sub title-lowq">{copyNote(detail.quality)}</div>}
          {park && <div className="player-sub">{parkLine(park.match, parkState)}</div>}
          {park && <ParkBar key={item.id} p={p} toast={toast} onPlayMovie={playMovie} got={parkGot} setGot={setParkGot} />}
          <Scrubber p={p} control={scrub} onHide={hide} onSeek={(ms) => api.seekTo(ms).then(refresh, () => undefined)} />
          <div className="player-bar">
            <div className="player-side">
              {!park && <Button focusKey="pl:subs" icon="subtitles" onPress={() => tracks && setPicker("subtitle")}>
                Subtitles: {sub?.label ?? "Off"}
              </Button>}
              {!isVideo && <Button focusKey="pl:audio" icon="audio" onPress={() => tracks?.audio.length && setPicker("audio")}>
                Audio: {audio?.label ?? "—"}
              </Button>}
              {isVideo && !park && <VideoButtons key={item.id} p={p} toast={toast} onChannel={toChannel} />}
              {!isVideo && detail?.id === item.id && <UpgradeButton key={item.id} id={item.id} detail={detail} focusKey="pl:upgrade" toast={toast} />}
              {item.type === "movie" && <SendButton key={`send:${item.id}`} id={item.id} focusKey="pl:send" toast={toast} />}
            </div>
            <div className="player-transport">
              {p.previous && <Button focusKey="pl:previous" icon="previous" iconOnly onPress={() => void api.player("previous")}>
                {isVideo ? "Previous video" : "Previous episode"}
              </Button>}
              <Button focusKey="pl:back30" icon="back30" onPress={() => api.player("back30").then(refresh)}>Back 30 s</Button>
              <Button focusKey="pl:pause" primary iconOnly icon={p.paused ? "play" : "pause"} onPress={() => api.player("pause").then(refresh)}>
                {p.paused ? "Play" : "Pause"}
              </Button>
              <Button focusKey="pl:fwd30" icon="fwd30" onPress={() => api.player("fwd30").then(refresh)}>Forward 30 s</Button>
              {p.next && <Button focusKey="pl:next" icon="next" iconOnly onPress={() => void api.player("next")}>
                {park ? "Next trailer" : isVideo ? "Next video" : "Next episode"}
              </Button>}
            </div>
            <div className="player-side player-side-end">
              {!isVideo && !park && <Button focusKey="pl:who" icon="who" onPress={() => void api.who().catch(() => toast("Who's on screen needs the LLM."))}>
                Who's on screen
              </Button>}
              {pic?.available && (
                <Button focusKey="pl:dim" icon="dim" onPress={() => void toggleDim()}>
                  {picBusy ? (dimmed ? "Brightening…" : "Dimming…") : dimmed ? "Brighten" : "Dim"}
                </Button>
              )}
              {canFront && !SHELL && <Button focusKey="pl:video" icon="video" onPress={backToVideo}>Back to video</Button>}
            </div>
          </div>
          {castOpen && cast.length > 0 && (
            <div className="player-cast">
              <Row rowKey="pl-cast" title="Cast" items={[]}>
                {cast.map((person, i) => (
                  <PersonCard key={`${person.id}-${i}`} person={person} focusKey={`pl-cast:${i}`} onPress={openPerson} />
                ))}
              </Row>
            </div>
          )}
        </div>
        {/* What time it is, top right, fading with the controls (James, 2026-12-21). */}
        <Clock className="clock clock-corner player-clock" />
        {park && SHELL && !shown && (
          <div className="park-now">
            <div className="park-now-kicker">Trailer Park · {park.channel_title}</div>
            <div className="park-now-title">{parkLine(park.match, parkState)}</div>
            <div className="park-now-hint">OK for {park.match?.state === "get" ? "Get It" : park.match?.state === "play" ? "Play" : "options"} · ▸ next trailer</div>
          </div>
        )}
        {marker && !park && !castOpen && !picker && <SkipButton key={`${marker.type}:${marker.start_ms}`} marker={marker} next={!!p.next} hot={SHELL && !shown} onSkip={skip} />}
        {picker === "audio" && tracks && (
          <Picker title="Audio" onClose={() => closePicker("audio")} onPick={(o) => pick("audio", o)}
            options={tracks.audio.map((t) => ({ id: t.id, label: t.label, selected: t.selected }))} />
        )}
        {picker === "subtitle" && tracks && (
          <Picker title="Subtitles" onClose={() => closePicker("subtitle")} onPick={(o) => pick("subtitle", o)}
            options={[
              ...tracks.subtitle.map((t) => ({ id: t.id, label: t.label, selected: t.selected,
                detail: [t.forced && "Forced", t.external && "External file"].filter(Boolean).join(" · ") })),
              { id: null, label: "Off", selected: !sub },
            ]} />
        )}
      </div>
    </FocusContext.Provider>
  );
}
