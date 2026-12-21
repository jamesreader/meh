import { FocusContext, useFocusable } from "@noriginmedia/norigin-spatial-navigation";
import { Fragment, useContext, useEffect, useRef, useState } from "react";
import { api, lastDataChange, useDataVersion } from "../api/client";
import type { Hub, MediaItem, Section } from "../api/types";
import { Hero } from "../components/Hero";
import { Row, cardKey } from "../components/Row";
import { Backdrop } from "../components/Backdrop";
import { MainNav, MenuContext, menuItemKey } from "../components/MainNav";
import { useCopy } from "../copy";
import { HeroProvider, useBrowse } from "../nav/browse";
import { useInitialFocus, useKeepFocus } from "../nav/focus";
import { openItem, routeFor, useNav } from "../nav/router";
import { Slide } from "../components/Slide";

const NEAR_END = 6; // cards from the end of a row when the next page is asked for

/**
 * Plex got something new (not anything he did): add it without reshuffling. Each row keeps what
 * it had, in its order and with however many pages it had loaded (so the card he's on stays
 * put), refreshed, with anything new in front: Recently Added's newest first.
 */
export function mergeHubs(old: Hub[], fresh: Hub[]): Hub[] {
  return fresh.map((h) => {
    const o = old.find((x) => x.id === h.id);
    if (!o) return h;
    const had = new Set(o.items.map((it) => it.id));
    const now = new Map(h.items.map((it) => [it.id, it]));
    const added = h.items.filter((it) => !had.has(it.id));
    return { ...h, items: [...added, ...o.items.map((it) => now.get(it.id) ?? it)], more: o.more || h.more };
  });
}

/**
 * Home's rows as last shown, so coming back (from a video, say) shows them at once and focus lands
 * where it was. It used to start empty: focus went to the first card until the YouTube rows came
 * back, then jumped to the card it was on (James, 2026-12-19). They're refreshed as before.
 */
const shown: { hubs: Hub[] | null; lists: Hub[]; yt: Hub | null } = { hubs: null, lists: [], yt: null };

/** Continue Watching, On Deck, Recently Added, under a hero that follows focus. */
export function Home({ sections }: { sections: Section[] }) {
  const nav = useNav();
  const copy = useCopy();
  const [hubs, setHubs] = useState<Hub[] | null>(shown.hubs);
  const [failed, setFailed] = useState(false);
  const { ref, focusKey } = useFocusable<HTMLDivElement>({ focusKey: "home", trackChildren: true });

  const version = useDataVersion();
  useEffect(() => {
    const quiet = lastDataChange() === "library";
    api.home().then((r) => {
      setHubs((old) => (quiet && old ? mergeHubs(old, r.hubs) : r.hubs));
    }, () => setFailed(true));
  }, [version]); // reload after playback (Continue Watching moves), and quietly when Plex gets something

  // The hand-picked YouTube lists (2026-12-19), second, under Plex's first row: read from the box,
  // so they're up at once
  const [lists, setLists] = useState<Hub[]>(shown.lists);
  useEffect(() => {
    api.youtubeLists("home").then((r) => setLists(r.rows.map((x) => ({ ...x, more: false }) as Hub)), () => undefined);
  }, [version]);

  // One row from YouTube's tab under Plex's (his Recommended, or new trailers), once Plex's are up
  const [yt, setYt] = useState<Hub | null>(shown.yt);
  useEffect(() => {
    shown.hubs = hubs;
    shown.lists = lists;
    shown.yt = yt;
  }, [hubs, lists, yt]);
  useEffect(() => {
    if (hubs === null) return;
    api.youtubeHome().then((h) => {
      const r = h.rows.find((x) => x.id !== "yt.continue");
      if (r?.items.length) setYt({ id: "yt.home", title: `YouTube · ${r.title}`, items: r.items.slice(0, 20), more: false } as Hub);
    }, () => undefined);
  }, [hubs === null]); // eslint-disable-line react-hooks/exhaustive-deps

  // More of a row once focus is this close to its end, so the row never runs out under you
  const loading = useRef(new Set<string>());
  const loadMore = (hub: Hub) => {
    if (!hub.more || loading.current.has(hub.id)) return;
    loading.current.add(hub.id);
    api.homeRow(hub.id, hub.items.length).then((r) => {
      setHubs((hs) => hs && hs.map((h) => {
        if (h.id !== hub.id) return h;
        const have = new Set(h.items.map((it) => it.id));
        return { ...h, items: [...h.items, ...r.items.filter((it) => !have.has(it.id))], more: r.more && r.items.length > 0 };
      }));
    }, () => undefined).finally(() => loading.current.delete(hub.id));
  };
  const onFocusItem = (hub: Hub, item: MediaItem) => {
    if (hub.items.length - hub.items.findIndex((it) => it.id === item.id) <= NEAR_END) loadMore(hub);
  };

  const first = hubs?.[0];
  const homeFocus = first?.items[0] ? cardKey(first.id, first.items[0]) : "topnav";
  useInitialFocus(hubs !== null, homeFocus);
  useKeepFocus(hubs, homeFocus);
  const open = (item: MediaItem) => nav.push(routeFor(item));
  // Back: to the start of the row, then up to Home in the menu; the hero follows focus
  const menu = useContext(MenuContext);
  const { hero, setHero } = useBrowse(menuItemKey(menu, "home"), { first: first?.items[0] });

  return (
    <FocusContext.Provider value={focusKey}>
      <HeroProvider value={setHero}>
      <div className="home">
        <Backdrop url={hero?.backdrop} />
        <MainNav sections={sections} current="home" />
        <Hero item={hero} />
        <Slide ref={ref} className="rows" axis="y">
          {failed && <p className="row-empty">{copy("error")}</p>}
          {hubs === null && !failed && <p className="row-empty">{copy("loading")}</p>}
          {hubs?.length === 0 && <p className="row-empty">{copy("emptyHome")}</p>}
          {hubs?.map((hub, i) => (
            <Fragment key={hub.id}>
              <Row rowKey={hub.id} title={hub.title} items={hub.items} onPress={open}
                onFocusItem={(it) => onFocusItem(hub, it)}
                variant={hub.id === "meh.continue" || hub.id === "meh.ondeck" ? "landscape" : "poster"}
                empty={copy("emptyRow")} />
              {i === 0 && lists.map((l) => (
                <Row key={l.id} rowKey={l.id} title={l.title} items={l.items} variant="landscape"
                  onPress={(it) => openItem(nav, it)} />
              ))}
            </Fragment>
          ))}
          {yt && <Row rowKey={yt.id} title={yt.title} items={yt.items} variant="landscape" onPress={(it) => openItem(nav, it)} />}
        </Slide>
      </div>
      </HeroProvider>
    </FocusContext.Provider>
  );
}
