import { FocusContext, setFocus, useFocusable } from "@noriginmedia/norigin-spatial-navigation";
import { useEffect, useState } from "react";
import { api, useDataVersion } from "../api/client";
import type { Hub, MediaItem, Person, TitleDetail } from "../api/types";
import { Button } from "../components/Button";
import { PersonCard } from "../components/PersonCard";
import { Row } from "../components/Row";
import { useCopy } from "../copy";
import { useInitialFocus, useKeepFocus } from "../nav/focus";
import { routeFor, useNav } from "../nav/router";
import { channels, clock, duration } from "../util";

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

function techLine(d: TitleDetail): string[] {
  const m = d.media;
  if (!m) return [];
  return [m.resolution, m.hdr, [m.audio_codec, channels(m.audio_channels)].filter(Boolean).join(" ")].filter(Boolean) as string[];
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
  const { ref, focusKey } = useFocusable<HTMLDivElement>({ focusKey: `title:${id}`, trackChildren: true });

  useEffect(() => {
    let alive = true;
    api.item(id).then((x) => alive && (setD(x), setWatched(x.watched)), () => alive && setFailed(true));
    api.related(id).then((r) => alive && setRelated(r.hubs), () => undefined);
    return () => {
      alive = false;
    };
  }, [id, version]); // reload after playback: Resume picks up where Back stopped it

  useInitialFocus(d !== null, "act:primary");
  useKeepFocus(d, "act:primary");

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
  const openPerson = (p: Person) =>
    p.id && nav.push({ name: "person", id: p.id, personName: p.name, photo: p.photo });
  const selectedAudio = d.audio_tracks.find((t) => t.selected) ?? d.audio_tracks[0];
  const selectedSub = d.subtitle_tracks.find((t) => t.selected) ?? d.subtitle_tracks.find((t) => !t.forced);

  return (
    <FocusContext.Provider value={focusKey}>
      <div className="title-page">
        {d.backdrop && <div className="title-backdrop" style={{ backgroundImage: `url("${d.backdrop}")` }} />}
        <div ref={ref} className="title-scroll">
          <header className="title-head">
            {d.poster_large && d.type !== "episode" && <img className="title-poster" src={d.poster_large} alt="" />}
            {d.type === "episode" && d.still && <img className="title-still" src={d.still} alt="" />}
            <div className="title-info">
              {d.type === "episode" && <div className="title-kicker">{d.title} · {epLabel(d)}</div>}
              <h1>{d.type === "episode" ? d.episode_title : d.title}</h1>
              <div className="title-meta">
                {metaLine(d).map((x) => <span key={x}>{x}</span>)}
                {d.content_rating && <span className="pill">{d.content_rating}</span>}
                {d.rating ? <span>★ {d.rating.toFixed(1)}</span> : null}
                {techLine(d).map((x) => <span key={x} className="pill pill-quiet">{x}</span>)}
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
                {!target && isShow && (
                  <Button focusKey="act:primary" primary icon="seasons" onPress={() => setFocus(`row:seasons-${d.id}`)}>
                    Seasons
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
                  <Button focusKey="act:watched" icon={watched ? "unwatched" : "check"} onPress={markWatched}>
                    {watched ? "Mark as unwatched" : "Mark as watched"}
                  </Button>
                )}
              </div>

              {(selectedAudio || selectedSub) && (
                <div className="title-tracks">
                  {selectedAudio && <span>Audio: {selectedAudio.label}</span>}
                  {selectedSub && <span>Subtitles: {selectedSub.label}</span>}
                </div>
              )}
              {d.directors.length > 0 && <div className="title-credits">Directed by {d.directors.join(", ")}</div>}
            </div>
          </header>

          {isShow && <Seasons showId={d.id} showTitle={d.title} />}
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
          {related.map((h) => (
            <Row key={h.id} rowKey={`rel-${d.id}-${h.id}`} title={h.title} items={h.items} onPress={(x) => nav.push(routeFor(x))} />
          ))}
        </div>
      </div>
    </FocusContext.Provider>
  );
}

function Seasons({ showId, showTitle }: { showId: string; showTitle: string }) {
  const nav = useNav();
  const [seasons, setSeasons] = useState<MediaItem[]>([]);
  useEffect(() => {
    api.children(showId).then((r) => setSeasons(r.items), () => undefined);
  }, [showId]);
  return (
    <Row rowKey={`seasons-${showId}`} title="Seasons" items={seasons}
      onPress={(s) => nav.push({ name: "season", id: s.id, showId, showTitle })} />
  );
}
