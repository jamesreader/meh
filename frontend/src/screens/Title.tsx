import { FocusContext, setFocus, useFocusable } from "@noriginmedia/norigin-spatial-navigation";
import { type ReactNode, useEffect, useState } from "react";
import { ApiError, api, useDataVersion } from "../api/client";
import type { CopyQuality, Hub, MediaItem, Person, TitleDetail, Track } from "../api/types";
import { Button } from "../components/Button";
import { PersonCard } from "../components/PersonCard";
import { Picker, type PickerOption } from "../components/Picker";
import { Row } from "../components/Row";
import { ShowEpisodes } from "../components/ShowEpisodes";
import { useCopy } from "../copy";
import { useInitialFocus, useKeepFocus, usePagePlay } from "../nav/focus";
import { routeFor, useNav } from "../nav/router";
import { channels, clock, duration } from "../util";
import { OnYouTube } from "../components/OnYouTube";
import { Slide } from "../components/Slide";

interface Props {
  id: string;
  onPlay: (item: MediaItem, resume: boolean) => void;
  toast: (msg: string) => void;
}

function metaLine(d: TitleDetail): string[] {
  const out: string[] = [];
  if (d.type === "episode") {
    if (d.originally_available) out.push(new Date(d.originally_available).toLocaleDateString([], { year: "numeric", month: "short", day: "numeric" }));
  } else if (d.year) out.push(String(d.year));
  if (d.type === "show" && d.child_count) out.push(`${d.child_count} season${d.child_count === 1 ? "" : "s"}`);
  if (d.duration_ms > 0 && d.type !== "show") out.push(duration(d.duration_ms));
  return out;
}

const join = (xs: (string | null | undefined | false)[]) => xs.filter(Boolean).join(" · ");

/** "Telesync copy", "SD copy · 480p": what's wrong with the copy Plex has. */
const copyNote = (q: CopyQuality) =>
  q.kind === "cinema" ? `${q.label} copy` : q.label === "SD" ? "SD copy" : `SD copy · ${q.label}`;

/** The facts column on the right, like Plex's: who made it, then what the file is. */
function Facts({ d, audio, sub }: { d: TitleDetail; audio?: Track; sub?: Track }) {
  const m = d.media;
  const others = (n: number) => (n > 1 ? <span className="fact-more"> +{n - 1} more</span> : null);
  const rows: [string, ReactNode][] = [];
  if (d.directors.length) rows.push([d.directors.length > 1 ? "Directors" : "Director", d.directors.join(", ")]);
  if (d.studio) rows.push([d.type === "show" ? "Network" : "Studio", d.studio]);
  if (m) {
    const video = join([m.resolution, m.video_codec, m.hdr]);
    if (video) rows.push(["Video", video]);
  }
  if (audio) rows.push(["Audio", <>{audio.label}{others(d.audio_tracks.length)}</>]);
  else if (m?.audio_codec) rows.push(["Audio", join([m.audio_codec, channels(m.audio_channels)])]);
  if (m && (sub || d.subtitle_tracks.length)) {
    rows.push(["Subtitles", sub ? <>{sub.label}{others(d.subtitle_tracks.length)}</> : `Off · ${d.subtitle_tracks.length} available`]);
  } else if (m) rows.push(["Subtitles", "None"]);
  if (m?.size_bytes) {
    rows.push(["File", join([m.container?.toUpperCase(), `${(m.size_bytes / 1e9).toFixed(1)} GB`,
      m.bitrate_kbps ? `${(m.bitrate_kbps / 1000).toFixed(1)} Mbps` : null])]);
  }
  if (!rows.length) return null;
  return (
    <dl className="title-facts">
      {rows.map(([k, v]) => (
        <div key={k} className="fact"><dt>{k}</dt><dd>{v}</dd></div>
      ))}
    </dl>
  );
}

/** The title page (Plex-only for now): movie, show or episode. */
export function Title({ id, onPlay, toast }: Props) {
  const nav = useNav();
  const copy = useCopy();
  const version = useDataVersion();
  const [d, setD] = useState<TitleDetail | null>(null);
  const [related, setRelated] = useState<Hub[]>([]);
  const [failed, setFailed] = useState(false);
  const [watched, setWatched] = useState<boolean | null>(null);
  const [menu, setMenu] = useState(false);
  const [upgradeAsked, setUpgradeAsked] = useState(false);
  const { ref, focusKey } = useFocusable<HTMLDivElement>({ focusKey: `title:${id}`, trackChildren: true });

  useEffect(() => {
    let alive = true;
    api.item(id).then((x) => alive && (setD(x), setWatched(x.watched)), () => alive && setFailed(true));
    api.related(id).then((r) => alive && setRelated(r.hubs), () => undefined);
    return () => {
      alive = false;
    };
  }, [id, version]); // reload after playback: Resume picks up where Back stopped it

  // a better copy on its way: its progress, and the note gone once it's in
  const watching = upgradeAsked || d?.quality?.downloading != null;
  useEffect(() => {
    if (!watching) return;
    const t = window.setInterval(() => api.item(id, true).then((x) => {
      setD(x);
      if (!x.quality) setUpgradeAsked(false);
    }, () => undefined), 10_000);
    return () => window.clearInterval(t);
  }, [id, watching]);

  useInitialFocus(d !== null, "act:primary");
  useKeepFocus(d, "act:primary");
  // the remote's Play key, anywhere on the page that isn't a card: what the primary button plays
  const playTarget = d && (d.type === "show" ? d.on_deck : d.type === "clip" ? null : d);
  usePagePlay(playTarget ? () => onPlay(playTarget, playTarget.view_offset_ms > 0) : null);

  if (failed) return <div className="center-screen"><p>{copy("error")}</p></div>;
  if (!d) return <div className="center-screen"><p>{copy("loading")}</p></div>;

  const isShow = d.type === "show";
  const target = isShow ? d.on_deck : d; // what Play plays
  const started = !!target && target.view_offset_ms > 0;
  const epLabel = (e: MediaItem) => `S${e.parent_index} · E${e.index}`;

  const markWatched = async () => {
    const next = !watched;
    await api.setWatched(d.id, next);
    setWatched(next);
    toast(copy(next ? "watchedMarked" : "unwatchedMarked"));
  };
  // a cam, a telesync, an SD copy: Radarr looks for a better one, which replaces this one when it lands
  const q = d.quality;
  const upgrade = async () => {
    if (!d.key) return;
    try {
      await api.upgrade(d.key);
      setUpgradeAsked(true);
      toast(copy("upgradeAsked"));
    } catch (e) {
      toast(e instanceof ApiError && e.detail ? e.detail : copy("error"));
    }
  };
  const openPerson = (p: Person) =>
    p.id && nav.push({ name: "person", id: p.id, personName: p.name, photo: p.photo });
  // More: poster, background and Fix match, for what Plex matches (movies and shows)
  const editable = d.type === "movie" || d.type === "show";
  const MORE: PickerOption[] = [
    { id: 0, label: "Change poster", selected: false },
    { id: 1, label: "Change background", selected: false },
    { id: 2, label: "Fix match", detail: d.year ? `Now: ${d.title} (${d.year})` : `Now: ${d.title}`, selected: false },
  ];
  const onMore = (o: PickerOption) => {
    setMenu(false);
    // Back from the next screen lands on More, not on the menu that was open
    if (o.id === 0) nav.push({ name: "artwork", id: d.id, kind: "poster", title: d.title }, "act:more");
    else if (o.id === 1) nav.push({ name: "artwork", id: d.id, kind: "art", title: d.title }, "act:more");
    else nav.push({ name: "match", id: d.id, title: d.title, year: d.year ?? null }, "act:more");
  };
  const selectedAudio = d.audio_tracks.find((t) => t.selected) ?? d.audio_tracks[0];
  const selectedSub = d.subtitle_tracks.find((t) => t.selected) ?? d.subtitle_tracks.find((t) => !t.forced);

  return (
    <FocusContext.Provider value={focusKey}>
      <div className="title-page">
        {d.backdrop && <div className="title-backdrop" style={{ backgroundImage: `url("${d.backdrop}")` }} />}
        <Slide ref={ref} className="title-scroll" axis="y">
          <header className="title-head">
            {d.poster_large && d.type !== "episode" && <img className="title-poster" src={d.poster_large} alt="" />}
            {d.type === "episode" && d.still && <img className="title-still" src={d.still} alt="" />}
            <div className="title-info">
              {d.type === "episode" && <div className="title-kicker">{d.title} · {epLabel(d)}</div>}
              <h1>{d.type === "episode" ? d.episode_title : d.title}</h1>
              <div className="title-meta">
                {metaLine(d).map((x) => <span key={x}>{x}</span>)}
                {watched && d.type !== "show" && <span className="title-watched">✓ Watched</span>}
                {q && <span className="title-lowq">{copyNote(q)}</span>}
                {d.content_rating && <span className="pill">{d.content_rating}</span>}
                {d.rating ? <span>★ {d.rating.toFixed(1)}</span> : null}
              </div>
              {d.genres.length > 0 && <div className="title-genres">{d.genres.join(" · ")}</div>}
              {d.tagline && <p className="title-tagline">{d.tagline}</p>}
              <p className="title-summary">{d.summary}</p>

              <div className="actions">
                {target && started && (
                  <Button focusKey="act:primary" primary icon="play" onPress={() => onPlay(target, true)}>
                    {isShow ? `Resume ${epLabel(target)}` : `Resume from ${clock(target.view_offset_ms)}`}
                  </Button>
                )}
                {target && !started && (
                  <Button focusKey="act:primary" primary icon="play" onPress={() => onPlay(target, false)}>
                    {isShow ? `Play ${epLabel(target)}` : "Play"}
                  </Button>
                )}
                {target && started && (
                  <Button focusKey="act:start" icon="restart" onPress={() => onPlay(target, false)}>Play from start</Button>
                )}
                {q?.upgrade && d.key && (
                  <Button focusKey="act:upgrade" icon="upgrade" onPress={upgrade}>
                    {q.downloading != null ? `Better copy · ${Math.round(q.downloading * 100)}%`
                      : upgradeAsked ? "Looking for a better copy" : "Upgrade"}
                  </Button>
                )}
                {d.type === "episode" && d.parent_id && (
                  <Button focusKey="act:season" icon="season" onPress={() => nav.push({ name: "season", id: d.parent_id!, showId: d.grandparent_id ?? null, showTitle: d.title })}>
                    Season {d.parent_index}
                  </Button>
                )}
                {d.type === "episode" && d.grandparent_id && (
                  <Button focusKey="act:show" icon="show" onPress={() => nav.push({ name: "title", id: d.grandparent_id! })}>Show</Button>
                )}
                {d.type !== "clip" && (
                  <Button focusKey="act:watched" icon={watched ? "check" : "unwatched"} onPress={markWatched}>
                    {watched ? "Mark as unwatched" : "Mark as watched"}
                  </Button>
                )}
                {d.franchise && (
                  <Button focusKey="act:franchise" icon="franchise"
                    onPress={() => nav.push({ name: "franchise", id: d.franchise!.id, title: d.franchise!.title }, "act:franchise")}>
                    {`All ${d.franchise.count} ${d.franchise.title} films`}
                  </Button>
                )}
                {editable && <Button focusKey="act:more" icon="more" onPress={() => setMenu(true)}>More</Button>}
              </div>
              {isShow && target && (
                <div className="up-next">
                  <span className="up-next-label">{started ? "Resume" : watched ? "Start over" : "Up next"}</span>
                  <span>{epLabel(target)} · {target.episode_title}</span>
                  {started && (
                    <>
                      <span className="up-next-bar"><span style={{ width: `${Math.round(target.progress * 100)}%` }} /></span>
                      <span className="muted">{duration(target.duration_ms - target.view_offset_ms)} left</span>
                    </>
                  )}
                </div>
              )}

            </div>
            <Facts d={d} audio={selectedAudio} sub={selectedSub} />
          </header>

          {isShow && <ShowEpisodes showId={d.id} upNext={target ?? null} upTo="act:primary" onPlay={onPlay} />}
          {d.extras.length > 0 && (
            <Row rowKey={`extras-${d.id}`} title="Extras" items={d.extras} variant="landscape"
              onPress={(x) => onPlay(x, false)} />
          )}
          {d.cast.length > 0 && (
            <Row rowKey={`cast-${d.id}`} title="Cast" items={[]}>
              {d.cast.map((p, i) => (
                <PersonCard key={`${p.id}-${i}`} person={p} focusKey={`cast:${d.id}:${i}`} onPress={openPerson} />
              ))}
            </Row>
          )}
          {(d.type === "movie" || d.type === "show") && (
            <OnYouTube rowKey={`yt-${d.id}`} query={{ title: d.title, year: d.year, kind: d.type }} />
          )}
          {related.map((h) => (
            <Row key={h.id} rowKey={`rel-${d.id}-${h.id}`} title={h.title} items={h.items} onPress={(x) => nav.push(routeFor(x))} />
          ))}
        </Slide>
        {menu && (
          <Picker title={d.title} options={MORE} onPick={onMore}
            onClose={() => {
              setMenu(false);
              setFocus("act:more");
            }} />
        )}
      </div>
    </FocusContext.Provider>
  );
}
