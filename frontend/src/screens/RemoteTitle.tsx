import { FocusContext, setFocus, useFocusable } from "@noriginmedia/norigin-spatial-navigation";
import { useCallback, useEffect, useState } from "react";
import { api, useDaemonEvents } from "../api/client";
import type { MediaItem, TitleState, TvMonitor } from "../api/types";
import { Button } from "../components/Button";
import { Picker, type PickerOption } from "../components/Picker";
import { useCopy } from "../copy";
import { useInitialFocus, useKeepFocus } from "../nav/focus";
import { Title } from "./Title";
import { OnYouTube } from "../components/OnYouTube";
import { Slide } from "../components/Slide";

const UNDO_S = 10; // Get It's Undo stays up this long (PLAN: a 10 s Undo, not a confirm dialog)
const POLL_MS: Partial<Record<TitleState["state"], number>> = { acquiring: 5000, almost: 5000, wanted: 30000 };
const MONITORS: { id: TvMonitor; label: string; detail: string }[] = [
  { id: "all", label: "Everything", detail: "Every season, and new episodes as they air" },
  { id: "latest", label: "Latest season", detail: "Just the newest season, and what comes after" },
  { id: "future", label: "Just new episodes", detail: "Nothing old: only episodes from now on" },
];

const dateLabel = (iso: string) => new Date(`${iso}T12:00`).toLocaleDateString([], { year: "numeric", month: "short", day: "numeric" });
const etaLabel = (iso: string | null | undefined) => {
  if (!iso) return null;
  const mins = Math.round((new Date(iso).getTime() - Date.now()) / 60000);
  if (mins <= 1) return "any minute now";
  return mins < 90 ? `about ${mins} min left` : `about ${Math.round(mins / 60)} h left`;
};

/**
 * The title page for something Plex doesn't have (keyed movie:tmdb:… / show:tvdb:…). What Radarr
 * or Sonarr know about it, and the one button that moves it along: Get It → Wanted / Acquiring… →
 * Almost… → Play. Once Plex has it, this is the ordinary title page.
 */
export function RemoteTitle({ id, onPlay, toast }: { id: string; onPlay: (item: MediaItem, resume: boolean) => void; toast: (m: string) => void }) {
  const copy = useCopy();
  const [t, setT] = useState<TitleState | null>(null);
  const [failed, setFailed] = useState(false);
  const [undoLeft, setUndoLeft] = useState(0);
  const [choose, setChoose] = useState(false);
  const [busy, setBusy] = useState(false);
  const { ref, focusKey } = useFocusable<HTMLDivElement>({ focusKey: `remote:${id}`, trackChildren: true });

  const load = useCallback(() => api.titleState(id).then(setT, () => setFailed(true)), [id]);
  useEffect(() => {
    void load();
  }, [load]);
  useEffect(() => {
    const ms = t ? POLL_MS[t.state] : undefined;
    if (!ms) return;
    const timer = setInterval(() => void load(), ms);
    return () => clearInterval(timer);
  }, [t, load]);
  useDaemonEvents((e) => {
    if (e.type === "arrival" && e.key === id) void load();
  });
  useEffect(() => {
    if (undoLeft <= 0) return;
    const timer = setTimeout(() => setUndoLeft((n) => n - 1), 1000);
    return () => clearTimeout(timer);
  }, [undoLeft]);

  useInitialFocus(t !== null && t.state !== "play", "act:primary");
  useKeepFocus(t?.state, "act:primary");

  if (t?.state === "play" && t.id) return <Title id={t.id} onPlay={onPlay} toast={toast} />;
  if (failed) return <div className="center-screen"><p>{copy("error")}</p></div>;
  if (!t) return <div className="center-screen"><p>{copy("loading")}</p></div>;
  if (!t.meta) return <div className="center-screen"><p>{copy("noReclinarr")}</p></div>;

  const m = t.meta;
  const isShow = t.key.startsWith("show:");
  const get = async (monitor?: TvMonitor) => {
    if (busy) return;
    setBusy(true);
    try {
      const r = await api.getIt(t.key, monitor);
      setT(r);
      toast(copy("gettingIt"));
      if (r.undo) {
        setUndoLeft(UNDO_S);
        setTimeout(() => setFocus("act:primary"), 0);
      }
    } catch {
      toast(copy("error"));
    } finally {
      setBusy(false);
    }
  };
  const retry = async () => {
    if (busy) return;
    setBusy(true);
    try {
      setT(await api.retryGet(t.key));
      toast(copy("tryingAnother"));
    } catch {
      toast(copy("error"));
    } finally {
      setBusy(false);
    }
  };
  const undo = async () => {
    setUndoLeft(0);
    try {
      await api.undoGet(t.key);
      toast(copy("undone"));
      await load();
    } catch {
      toast(copy("error"));
    }
  };

  let status: string | null = null;
  if (t.state === "wanted") status = t.release ? `${copy("waitingToExist")} ${t.release.label}: ${dateLabel(t.release.date)}.` : copy("searchingForIt");
  const arr = isShow ? "Sonarr" : "Radarr";
  const stuck = t.state === "acquiring" && !!t.stuck;
  if (t.state === "acquiring") status = stuck ? `${arr} downloaded this, but won't add it: ${t.stuck}` : etaLabel(t.eta) ?? copy("acquiringSlow");
  if (t.state === "almost") status = copy("almost");
  const meta = [m.year, isShow && m.seasons ? `${m.seasons} season${m.seasons === 1 ? "" : "s"}` : null,
    !isShow && m.runtime_min ? `${Math.floor(m.runtime_min / 60)} h ${m.runtime_min % 60} min` : null].filter(Boolean);

  return (
    <FocusContext.Provider value={focusKey}>
      <div className="title-page">
        {m.backdrop && <div className="title-backdrop" style={{ backgroundImage: `url("${m.backdrop}")` }} />}
        <Slide ref={ref} className="title-scroll" axis="y">
          <header className="title-head">
            {m.poster && <img className="title-poster" src={m.poster} alt="" />}
            <div className="title-info">
              <div className="title-kicker">{t.state === "get" ? "Not in your library" : `${stuck ? "Stuck" : "On its way"} · ${arr}`}</div>
              <h1>{m.title}</h1>
              <div className="title-meta">
                {meta.map((x) => <span key={String(x)}>{x}</span>)}
                {m.content_rating && <span className="pill">{m.content_rating}</span>}
                {m.rating ? <span>★ {m.rating.toFixed(1)}</span> : null}
              </div>
              {m.genres.length > 0 && <div className="title-genres">{m.genres.join(" · ")}</div>}
              <p className="title-summary">{m.summary}</p>
              <div className="actions">
                {t.state === "get" && (
                  <Button focusKey="act:primary" primary icon="download" onPress={() => void get()}>Get It</Button>
                )}
                {t.state === "get" && isShow && (
                  <Button focusKey="act:choose" icon="seasons" onPress={() => setChoose(true)}>Choose seasons</Button>
                )}
                {t.state === "wanted" && <Button focusKey="act:primary" primary icon="clock" onPress={() => status && toast(status)}>Wanted</Button>}
                {stuck && <Button focusKey="act:primary" primary icon="restart" onPress={() => void retry()}>Try another copy</Button>}
                {t.state === "acquiring" && !stuck && (
                  <Button focusKey="act:primary" primary icon="download" onPress={() => status && toast(status)}>
                    {`Acquiring… ${Math.round((t.progress ?? 0) * 100)} %`}
                  </Button>
                )}
                {t.state === "almost" && <Button focusKey="act:primary" primary icon="clock" onPress={() => void load()}>Almost…</Button>}
                {undoLeft > 0 && <Button focusKey="act:undo" icon="close" onPress={() => void undo()}>{`Undo (${undoLeft})`}</Button>}
              </div>
              {status && <p className="remote-status">{status}</p>}
              {t.state === "acquiring" && !stuck && (
                <div className="remote-progress"><span style={{ width: `${Math.round((t.progress ?? 0) * 100)}%` }} /></div>
              )}
            </div>
            {m.studio && (
              <dl className="title-facts">
                <div className="fact"><dt>{isShow ? "Network" : "Studio"}</dt><dd>{m.studio}</dd></div>
              </dl>
            )}
          </header>
          <OnYouTube rowKey={`yt-${t.key}`} query={{ title: m.title, year: m.year, kind: isShow ? "show" : "movie" }} />
        </Slide>
        {choose && (
          <Picker title="Get which episodes?" options={MONITORS.map((o, i): PickerOption => ({ id: i, label: o.label, detail: o.detail, selected: false }))}
            onPick={(o) => {
              setChoose(false);
              void get(MONITORS[o.id ?? 0].id);
            }}
            onClose={() => {
              setChoose(false);
              setFocus("act:choose");
            }} />
        )}
      </div>
    </FocusContext.Provider>
  );
}
