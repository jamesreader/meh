import { FocusContext, getCurrentFocusKey, setFocus, useFocusable } from "@noriginmedia/norigin-spatial-navigation";
import { useCallback, useEffect, useRef, useState } from "react";
import { ApiError, api, useDaemonEvents } from "../api/client";
import type { Person, Playing, PlayerTracks } from "../api/types";
import { Button } from "../components/Button";
import { PersonCard } from "../components/PersonCard";
import { Picker, type PickerOption } from "../components/Picker";
import { Row } from "../components/Row";
import { useInitialFocus } from "../nav/focus";
import { useBack } from "../nav/keys";
import { useNav } from "../nav/router";
import { SHELL } from "../shell";
import { clock } from "../util";

const IDLE_MS = 5000;

/**
 * The scrub bar: Up from the controls. Left/Right move a marker, 10 s a press, faster while held
 * (30 s, then 1 min); it jumps there a moment after you stop, or at once on OK.
 */
function Scrubber({ p, onSeek }: { p: Playing; onSeek: (ms: number) => void }) {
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
  const { ref, focused } = useFocusable<HTMLDivElement>({
    focusKey: "pl:scrub",
    onArrowPress: (d) => {
      if (d === "up") return false; // nothing above it
      if (d === "down") {
        setFocus("pl:pause"); // straight back to Play/Pause, not whatever sits under the bar's left end
        return false;
      }
      const s = live.current;
      const now = performance.now();
      s.streak = now - s.at < 450 ? s.streak + 1 : 0;
      s.at = now;
      const step = s.streak > 12 ? 60_000 : s.streak > 4 ? 30_000 : 10_000;
      const from = s.target ?? s.p.position_ms;
      const next = Math.max(0, Math.min(from + (d === "left" ? -step : step), s.p.duration_ms - 1000));
      s.target = next;
      setTarget(next);
      window.clearTimeout(s.timer);
      s.timer = window.setTimeout(() => go(next), 900);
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
      <div className="progress-bar"><div style={{ width: `${pct}%` }} /></div>
      {focused && <div className="progress-knob" style={{ left: `${pct}%` }} />}
      <div className="progress-times">
        <span>{clock(at)}</span>
        <span>-{clock(p.duration_ms - at)}</span>
      </div>
    </div>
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

  const refresh = useCallback(() => {
    api.playing().then((r) => setP(r.playing), () => undefined);
  }, []);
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
  const reveal = useCallback(() => {
    setShown(true);
    setFocus("pl:pause"); // OK again pauses
  }, []);
  useEffect(() => {
    if (paused) setShown(true); // paused: the controls stay
  }, [paused]);

  // Shell, controls away: the remote's keys act on the video. OK and Up/Down bring the controls
  // back, Left/Right skip 10 s and bring them back, Play/Pause keys just pause. Back falls through
  // to useBack, which stops (Plex).
  useEffect(() => {
    if (!SHELL || shown) return;
    const onKey = (e: KeyboardEvent) => {
      const k = e.key;
      if (k === "Enter" || k === "ArrowUp" || k === "ArrowDown") reveal();
      else if (k === "ArrowLeft" || k === "ArrowRight") {
        api.player(k === "ArrowLeft" ? "back10" : "fwd10").then(refresh, () => undefined);
        reveal();
      } else if (k === " " || k === "MediaPlayPause" || k === "MediaPlay" || k === "MediaPause") {
        api.player("pause").then(refresh, () => undefined);
      } else return;
      e.preventDefault();
      e.stopImmediatePropagation();
    };
    window.addEventListener("keydown", onKey, true);
    return () => window.removeEventListener("keydown", onKey, true);
  }, [shown, reveal, refresh]);

  // The page itself goes see-through while this screen is up, so the video shows behind it.
  useEffect(() => {
    if (!SHELL) return;
    document.documentElement.classList.add("meh-video");
    return () => document.documentElement.classList.remove("meh-video");
  }, []);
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

  useInitialFocus(p !== null, "pl:pause");

  // Who's in it, a press below the controls (James: see the cast while watching). An episode
  // without its own credits falls back to the show's.
  const [cast, setCast] = useState<Person[]>([]);
  const itemId = p?.item.id;
  const showId = p?.item.grandparent_id;
  useEffect(() => {
    if (!itemId) return;
    let live = true;
    api.item(itemId).then(async (d) => {
      let people = d.cast;
      if (!people.length && showId) people = (await api.item(showId)).cast;
      if (live) setCast(people);
    }).catch(() => undefined);
    return () => { live = false; };
  }, [itemId, showId]);
  // The cast row only exists after Down from the controls (it would cover the movie otherwise);
  // Up or Back from it puts it away again.
  const [castOpen, setCastOpen] = useState(false);
  useEffect(() => {
    if (!shown) return;
    const onKey = (e: KeyboardEvent) => {
      const at = getCurrentFocusKey() ?? "";
      if (e.key === "ArrowDown" && !castOpen && cast.length && /^pl:(subs|audio|back30|pause|fwd30|video)$/.test(at)) {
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
  const item = p.item;
  const audio = tracks?.audio.find((t) => t.selected);
  const sub = tracks?.subtitle.find((t) => t.selected);

  return (
    <FocusContext.Provider value={focusKey}>
      <div className={`player${SHELL ? " player-shell" : ""}${shown ? "" : " player-away"}`}>
        {!SHELL && item.backdrop && <div className="title-backdrop dim" style={{ backgroundImage: `url("${item.backdrop}")` }} />}
        <div ref={ref} className="player-panel">
          <div className="title-kicker">{p.paused ? "Paused" : "Now playing"}</div>
          <h1>{item.type === "episode" ? item.episode_title : item.title}</h1>
          {item.type === "episode" && <div className="player-sub">{item.title} · {item.subtitle.split("  ")[0]}</div>}
          <Scrubber p={p} onSeek={(ms) => api.seekTo(ms).then(refresh, () => undefined)} />
          <div className="player-bar">
            <div className="player-side">
              <Button focusKey="pl:subs" icon="subtitles" onPress={() => tracks && setPicker("subtitle")}>
                Subtitles: {sub?.label ?? "Off"}
              </Button>
              <Button focusKey="pl:audio" icon="audio" onPress={() => tracks?.audio.length && setPicker("audio")}>
                Audio: {audio?.label ?? "—"}
              </Button>
            </div>
            <div className="player-transport">
              <Button focusKey="pl:back30" icon="back30" onPress={() => api.player("back30").then(refresh)}>Back 30 s</Button>
              <Button focusKey="pl:pause" primary icon={p.paused ? "play" : "pause"} onPress={() => api.player("pause").then(refresh)}>
                {p.paused ? "Play" : "Pause"}
              </Button>
              <Button focusKey="pl:fwd30" icon="fwd30" onPress={() => api.player("fwd30").then(refresh)}>Forward 30 s</Button>
            </div>
            <div className="player-side player-side-end">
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
