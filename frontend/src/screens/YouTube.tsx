import { FocusContext, useFocusable } from "@noriginmedia/norigin-spatial-navigation";
import { useContext, useEffect, useState } from "react";
import { api, useDataVersion } from "../api/client";
import type { MediaItem, Section, TrailerChannel, YouTubeHome } from "../api/types";
import { Backdrop } from "../components/Backdrop";
import { Hero } from "../components/Hero";
import { MainNav, MenuContext, menuItemKey } from "../components/MainNav";
import { Row, cardKey } from "../components/Row";
import { useCopy } from "../copy";
import { scrollToFocus, useBackToMenu, useInitialFocus } from "../nav/focus";
import { openItem, useNav } from "../nav/router";
import { Slide } from "../components/Slide";
import { SearchButton } from "../components/SearchButton";

/** A Trailer Park channel: OK starts the trailers rolling. */
export function ParkTile({ channel, focusKey, onPress }: { channel: TrailerChannel; focusKey: string; onPress: (c: TrailerChannel) => void }) {
  const { ref, focused } = useFocusable<HTMLDivElement>({
    focusKey,
    onEnterPress: () => onPress(channel),
    onFocus: (layout) => scrollToFocus(layout.node, "center"),
  });
  const [pic, setPic] = useState<"loading" | "shown" | "none">(channel.thumb ? "loading" : "none");
  return (
    <div className="card-wrap card-landscape" onClick={() => onPress(channel)}>
      <div ref={ref} className={`card park-tile${pic === "shown" ? " has-thumb" : ""}${focused ? " focused" : ""}`}
        aria-label={`Trailer Park: ${channel.title}`}>
        {/* a trailer from the channel (or, failing that, a backdrop from the library) */}
        {pic !== "none" && channel.thumb && (
          <img className="park-thumb" src={channel.thumb} alt="" loading="lazy" decoding="async"
            onLoad={() => setPic("shown")} onError={() => setPic("none")} />
        )}
        <span className="park-kicker">Trailer Park</span>
        <span className="park-title">{channel.title}</span>
      </div>
    </div>
  );
}

/** One of his channels or playlists: OK opens its videos. */
function ListTile({ focusKey, title, detail, thumb, onPress }: { focusKey: string; title: string; detail?: string; thumb?: string | null; onPress: () => void }) {
  const { ref, focused } = useFocusable<HTMLDivElement>({ focusKey, onEnterPress: onPress, onFocus: (l) => scrollToFocus(l.node, "center") });
  return (
    <div className="card-wrap yt-list-wrap" onClick={onPress}>
      <div ref={ref} className={`card yt-list${focused ? " focused" : ""}`} aria-label={title}>
        {thumb ? <img src={thumb} alt="" loading="lazy" /> : <span className="yt-list-initials">{title.slice(0, 2)}</span>}
      </div>
      <div className="card-caption">
        <div className="card-caption-title">{title}</div>
        {detail && <div className="card-caption-sub">{detail}</div>}
      </div>
    </div>
  );
}

/**
 * YouTube's tab: his own feeds when MEH. has his cookies (Recommended, Subscriptions, Watch later,
 * History), MEH.'s Saved for later, and Trailer Park. OK on a video plays it.
 */
export function YouTube({ sections, startPark }: { sections: Section[]; startPark: (c: TrailerChannel) => void }) {
  const nav = useNav();
  const copy = useCopy();
  const [home, setHome] = useState<YouTubeHome | null>(null);
  const [failed, setFailed] = useState(false);
  const [hero, setHero] = useState<MediaItem | undefined>();
  const { ref, focusKey } = useFocusable<HTMLDivElement>({ focusKey: "youtube", trackChildren: true });
  const version = useDataVersion();
  useEffect(() => {
    api.youtubeHome().then((h) => {
      setHome(h);
      setHero((x) => x ?? h.rows[0]?.items[0]);
    }, () => setFailed(true));
  }, [version]);

  const rows = home?.rows.filter((r) => r.items.length) ?? [];
  // his first row, then the hand-picked lists (2026-12-19), then Trailer Park, then the rest
  let lead = rows.length ? 1 : 0;
  while (rows[lead]?.id.startsWith("yt.list.")) lead++;
  const first = rows[0];
  const firstKey = first ? cardKey(first.id, first.items[0]) : home?.trailer_park[0] ? `park:${home.trailer_park[0].id}` : "topnav";
  useInitialFocus(home !== null || failed, firstKey);
  const menu = useContext(MenuContext);
  useBackToMenu((key) => {
    if (key.startsWith("park:")) return home?.trailer_park[0] ? `park:${home.trailer_park[0].id}` : null;
    const row = rows.find((r) => r.items.some((it) => cardKey(r.id, it) === key));
    return row ? cardKey(row.id, row.items[0]) : null;
  }, menuItemKey(menu, "youtube"));

  return (
    <FocusContext.Provider value={focusKey}>
      <div className="home youtube">
        <Backdrop url={hero?.backdrop} dim />
        <MainNav sections={sections} current="youtube" below={first ? firstKey : undefined} />
        <SearchButton scope={{ kind: "youtube" }} label="Search YouTube" />
        <Hero item={hero} />
        <Slide ref={ref} className="rows" axis="y">
          {failed && <p className="row-empty">{copy("error")}</p>}
          {home === null && !failed && <p className="row-empty">{copy("loading")}</p>}
          {rows.slice(0, lead).map((r) => (
            <Row key={r.id} rowKey={r.id} title={r.title} items={r.items} variant="landscape"
              onPress={(it) => openItem(nav, it)} onFocusItem={setHero} />
          ))}
          {home && home.trailer_park.length > 0 && (
            <Row rowKey="park" title="Trailer Park" items={[]}>
              {home.trailer_park.map((c) => <ParkTile key={c.id} channel={c} focusKey={`park:${c.id}`} onPress={startPark} />)}
            </Row>
          )}
          {rows.slice(lead).map((r) => (
            <Row key={r.id} rowKey={r.id} title={r.title} items={r.items} variant="landscape"
              onPress={(it) => openItem(nav, it)} onFocusItem={setHero} />
          ))}
          {home && home.channels.length > 0 && (
            <Row rowKey="yt-channels" title="Your channels" items={[]}>
              {home.channels.map((c) => (
                <ListTile key={c.id} focusKey={`ytc:${c.id}`} title={c.title} thumb={c.thumb}
                  onPress={() => nav.push({ name: "channel", id: c.id, title: c.title })} />
              ))}
            </Row>
          )}
          {home && home.playlists.length > 0 && (
            <Row rowKey="yt-playlists" title="Your playlists" items={[]}>
              {home.playlists.map((pl) => (
                <ListTile key={pl.id} focusKey={`ytp:${pl.id}`} title={pl.title} detail={`${pl.count} video${pl.count === 1 ? "" : "s"}`}
                  onPress={() => nav.push({ name: "channel", id: pl.id, title: pl.title })} />
              ))}
            </Row>
          )}
          {home && !home.feeds && (
            <p className="row-empty yt-hint">
              {home.signed_in ? "Signed in for likes and subscriptions. " : ""}
              Your own YouTube (recommendations, subscriptions, Watch later) shows up here once MEH. has your YouTube cookies; see Settings → YouTube.
            </p>
          )}
        </Slide>
      </div>
    </FocusContext.Provider>
  );
}

/** A channel's latest videos (from the player's "More from …"). */
export function Channel({ id, title }: { id: string; title: string }) {
  const nav = useNav();
  const copy = useCopy();
  const [items, setItems] = useState<MediaItem[] | null>(null);
  const [hero, setHero] = useState<MediaItem | undefined>();
  const { ref, focusKey } = useFocusable<HTMLDivElement>({ focusKey: "channel", trackChildren: true });
  useEffect(() => {
    api.youtubeChannel(id).then((r) => {
      setItems(r.items);
      setHero(r.items[0]);
    }, () => setItems([]));
  }, [id]);
  useInitialFocus(items !== null, items?.[0] ? cardKey("chan", items[0]) : "channel");
  return (
    <FocusContext.Provider value={focusKey}>
      <div className="home youtube">
        <Backdrop url={hero?.backdrop} dim />
        <div className="title-kicker channel-kicker">{id.startsWith("UC") ? "YouTube channel" : "YouTube playlist"}</div>
        <Hero item={hero ? { ...hero, title: hero.title } : undefined} />
        <Slide ref={ref} className="rows" axis="y">
          {items === null && <p className="row-empty">{copy("loading")}</p>}
          {items && <Row rowKey="chan" title={title} items={items} variant="landscape" empty={copy("emptyRow")}
            onPress={(it) => openItem(nav, it)} onFocusItem={setHero} />}
        </Slide>
      </div>
    </FocusContext.Provider>
  );
}
