import { FocusContext, useFocusable } from "@noriginmedia/norigin-spatial-navigation";
import { useEffect, useState } from "react";
import { api, useDataVersion } from "../api/client";
import type { Franchise as FranchisePage, FranchiseFilm, MediaItem } from "../api/types";
import { Button } from "../components/Button";
import { Card } from "../components/Card";
import { OnYouTube } from "../components/OnYouTube";
import { Row } from "../components/Row";
import { Slide } from "../components/Slide";
import { useCopy } from "../copy";
import { useInitialFocus, useKeepFocus, usePagePlay } from "../nav/focus";
import { routeFor, useNav } from "../nav/router";
import { clock, duration } from "../util";

interface Props {
  id: string;
  title: string;
  onPlay: (item: MediaItem, resume: boolean) => void;
}

const FLAG = { resume: "Resume", next: "Up next", start: "Start here", again: "Watch again", none: null } as const;

/**
 * A film series on one screen (James: "all parts of a series gathered together in one screen, in
 * order of release ... a franchise playlist where the next up/last you were watching is selected,
 * already watched are dimmed"). The films in release order with the one he's on focused, then
 * every film's extras, then YouTube about the series. A film Plex doesn't have is a ghost in the
 * line-up: Enter shows what Get It would fetch.
 */
export function Franchise({ id, title, onPlay }: Props) {
  const nav = useNav();
  const copy = useCopy();
  const version = useDataVersion();
  const [d, setD] = useState<FranchisePage | null>(null);
  const [failed, setFailed] = useState(false);
  const { ref, focusKey } = useFocusable<HTMLDivElement>({ focusKey: `franchise:${id}`, trackChildren: true });

  useEffect(() => {
    let alive = true;
    api.franchise(id).then((x) => alive && setD(x), () => alive && setFailed(true));
    return () => {
      alive = false;
    };
  }, [id, version]); // after playback: the one just finished dims and the next is up

  const cardKey = (i: number) => `fr:${id}:${i}`;
  const start = () => (d && d.next != null ? cardKey(d.next) : "fr:act:primary");
  useInitialFocus(d !== null, start);
  useKeepFocus(d, start);
  const next: FranchiseFilm | null = d && d.next != null ? d.films[d.next] : null;
  const resume = d?.next_reason === "resume";
  usePagePlay(next ? () => onPlay(next, resume) : null);

  if (failed) return <div className="center-screen"><p>{copy("error")}</p></div>;
  if (!d) return <div className="center-screen"><p>{copy("loading")}</p></div>;

  const meta = [
    `${d.films.length} films`,
    d.years ? (d.years[0] === d.years[1] ? String(d.years[0]) : `${d.years[0]}–${d.years[1]}`) : null,
    // "4 films · 3 of 3 watched" read like a miscount: say which ones he has
    !d.in_library ? "none in your library"
      : d.in_library < d.films.length ? `${d.in_library} in your library, ${d.watched === d.in_library ? "all" : d.watched} watched`
      : `${d.watched} of ${d.films.length} watched`,
  ].filter(Boolean) as string[];
  const open = (x: MediaItem) => nav.push(routeFor(x));

  return (
    <FocusContext.Provider value={focusKey}>
      <div className="title-page franchise-page">
        {d.backdrop && <div className="title-backdrop" style={{ backgroundImage: `url("${d.backdrop}")` }} />}
        <Slide ref={ref} className="title-scroll" axis="y">
          <header className="title-head">
            <div className="title-info">
              <div className="title-kicker">Franchise</div>
              <h1>{d.title || title}</h1>
              <div className="title-meta">{meta.map((x) => <span key={x}>{x}</span>)}</div>
              {d.summary && <p className="title-summary">{d.summary}</p>}
              <div className="actions">
                {next && (
                  <Button focusKey="fr:act:primary" primary icon="play" onPress={() => onPlay(next, resume)}>
                    {resume ? "Resume" : "Play"}{/* which film: the line under it */}
                  </Button>
                )}
                {next && resume && (
                  <Button focusKey="fr:act:start" icon="restart" onPress={() => onPlay(next, false)}>Play from start</Button>
                )}
              </div>
              {next && (
                <div className="up-next">
                  <span className="up-next-label">{FLAG[d.next_reason]}</span>
                  <span>{next.title}{next.year ? ` · ${next.year}` : ""}</span>
                  {resume && (
                    <>
                      <span className="up-next-bar"><span style={{ width: `${Math.round(next.progress * 100)}%` }} /></span>
                      <span className="muted">{duration(next.duration_ms - next.view_offset_ms)} left · at {clock(next.view_offset_ms)}</span>
                    </>
                  )}
                </div>
              )}
            </div>
          </header>

          <Row rowKey={`fr-films-${id}`} title="In order" items={[]}>
            {d.films.map((f, i) => (
              <Card key={f.id} item={f} focusKey={cardKey(i)} onPress={open}
                mark={{ n: i + 1, dim: f.watched && i !== d.next, ghost: f.missing, caption: true,
                  flag: i === d.next ? FLAG[d.next_reason] : null }} />
            ))}
          </Row>
          {d.extras.map((x) => (
            <Row key={x.film_id} rowKey={`fr-extras-${x.film_id}`} title={`${x.film} · Extras`} items={x.items}
              variant="landscape" onPress={(clip) => onPlay(clip, false)} />
          ))}
          <OnYouTube rowKey={`fr-yt-${id}`} query={{ search: `${d.title} franchise` }} />
        </Slide>
      </div>
    </FocusContext.Provider>
  );
}
