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
import { clock } from "../util";

const IDLE_MS = 5000;

/**
 * Now playing, laid out like Plex's player: transport in the middle, audio and subtitles on the
 * left, Back to video on the right (Back stops, so no Stop button: James), the cast one press Down. OK or an arrow in the video brings it up with
 * Play/Pause in focus; it goes back to the video after a few idle seconds, and stays while paused.
 * Back stops playback, here as in mpv, and returns to the screen it started from (Plex's behavior).
 * (Until the native shell draws it over the video, it shows instead of the video.)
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

  // Back to the video after a few idle seconds, unless paused or a picker is open.
  const idle = useRef<number | undefined>(undefined);
  const paused = p?.paused ?? false;
  const arm = useCallback(() => {
    window.clearTimeout(idle.current);
    if (!canFront || paused || picker) return;
    idle.current = window.setTimeout(() => api.player("front").catch(() => undefined), IDLE_MS);
  }, [canFront, paused, picker]);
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
      setFocus("pl:pause"); // up again from the video: OK now pauses
      arm();
    }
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
  const pct = p.duration_ms ? Math.min(100, (p.position_ms / p.duration_ms) * 100) : 0;
  const audio = tracks?.audio.find((t) => t.selected);
  const sub = tracks?.subtitle.find((t) => t.selected);

  return (
    <FocusContext.Provider value={focusKey}>
      <div className="player">
        {item.backdrop && <div className="title-backdrop dim" style={{ backgroundImage: `url("${item.backdrop}")` }} />}
        <div ref={ref} className="player-panel">
          <div className="title-kicker">{p.paused ? "Paused" : "Now playing"}</div>
          <h1>{item.type === "episode" ? item.episode_title : item.title}</h1>
          {item.type === "episode" && <div className="player-sub">{item.title} · {item.subtitle.split("  ")[0]}</div>}
          <div className="progress">
            <div className="progress-bar"><div style={{ width: `${pct}%` }} /></div>
            <div className="progress-times">
              <span>{clock(p.position_ms)}</span>
              <span>-{clock(p.duration_ms - p.position_ms)}</span>
            </div>
          </div>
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
              {canFront && <Button focusKey="pl:video" icon="video" onPress={backToVideo}>Back to video</Button>}
            </div>
          </div>
          {cast.length > 0 && (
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
