import { FocusContext, setFocus, useFocusable } from "@noriginmedia/norigin-spatial-navigation";
import { useCallback, useEffect, useState } from "react";
import { ApiError, api, useDaemonEvents } from "../api/client";
import type { Playing, PlayerTracks } from "../api/types";
import { Button } from "../components/Button";
import { Picker, type PickerOption } from "../components/Picker";
import { useInitialFocus } from "../nav/focus";
import { useBack } from "../nav/keys";
import { useNav } from "../nav/router";
import { clock } from "../util";

/**
 * Now playing: transport, audio and subtitle pickers, stop. On the TV the video plays in mpv's own
 * window on top; Down or Menu in mpv brings this screen up. Back stops playback, here as in mpv,
 * and goes straight back to the screen it started from (Plex's behavior).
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
    api.switchStatus().then((s) => setCanFront(s.available && s.running.includes("mpv")), () => undefined);
    const t = setInterval(refresh, 1000);
    return () => clearInterval(t);
  }, [refresh, loadTracks]);

  useDaemonEvents((e) => {
    if (e.type === "tracks") setTracks({ audio: e.audio, subtitle: e.subtitle });
    if (e.type === "playback" && e.state !== "ended") setP(e);
  });

  useInitialFocus(p !== null, "pl:pause");

  const backToVideo = () => api.player("front").catch(() => undefined);
  const stop = () => {
    nav.popIf("player"); // back where playback started, before the daemon's "stopping" arrives
    api.player("stop").catch(() => undefined); // mehd reports the position to Plex, then closes mpv
  };
  useBack(() => {
    if (picker) return false; // the picker closes first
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
          <div className="actions">
            {canFront && <Button focusKey="pl:video" icon="video" onPress={backToVideo}>Back to video</Button>}
            <Button focusKey="pl:back30" icon="back30" onPress={() => api.player("back30").then(refresh)}>Back 30 s</Button>
            <Button focusKey="pl:pause" primary icon={p.paused ? "play" : "pause"} onPress={() => api.player("pause").then(refresh)}>
              {p.paused ? "Play" : "Pause"}
            </Button>
            <Button focusKey="pl:fwd30" icon="fwd30" onPress={() => api.player("fwd30").then(refresh)}>Forward 30 s</Button>
            <Button focusKey="pl:stop" icon="stop" onPress={stop}>Stop</Button>
          </div>
          <div className="actions">
            <Button focusKey="pl:audio" icon="audio" onPress={() => tracks?.audio.length && setPicker("audio")}>
              Audio: {audio?.label ?? "—"}
            </Button>
            <Button focusKey="pl:subs" icon="subtitles" onPress={() => tracks && setPicker("subtitle")}>
              Subtitles: {sub?.label ?? "Off"}
            </Button>
          </div>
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
