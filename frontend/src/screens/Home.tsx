import { FocusContext, useFocusable } from "@noriginmedia/norigin-spatial-navigation";
import { useContext, useEffect, useState } from "react";
import { api, useDataVersion } from "../api/client";
import type { Hub, MediaItem, Section } from "../api/types";
import { Hero } from "../components/Hero";
import { Row, cardKey } from "../components/Row";
import { Backdrop } from "../components/Backdrop";
import { MainNav, MenuContext, menuItemKey } from "../components/MainNav";
import { useCopy } from "../copy";
import { useBackToMenu, useInitialFocus, useKeepFocus } from "../nav/focus";
import { routeFor, useNav } from "../nav/router";

/** Continue Watching, On Deck, Recently Added, under a hero that follows focus. */
export function Home({ sections }: { sections: Section[] }) {
  const nav = useNav();
  const copy = useCopy();
  const [hubs, setHubs] = useState<Hub[] | null>(null);
  const [failed, setFailed] = useState(false);
  const [hero, setHero] = useState<MediaItem | undefined>();
  const { ref, focusKey } = useFocusable<HTMLDivElement>({ focusKey: "home", trackChildren: true });

  const version = useDataVersion();
  useEffect(() => {
    api.home().then((r) => {
      setHubs(r.hubs);
      setHero((h) => h ?? r.hubs[0]?.items[0]);
    }, () => setFailed(true));
  }, [version]); // reload after playback: Continue Watching moves

  const first = hubs?.[0];
  const homeFocus = first?.items[0] ? cardKey(first.id, first.items[0]) : "topnav";
  useInitialFocus(hubs !== null, homeFocus);
  useKeepFocus(hubs, homeFocus);
  const open = (item: MediaItem) => nav.push(routeFor(item));
  // Back: to the start of the row, then up to Home in the menu.
  const menu = useContext(MenuContext);
  useBackToMenu((key) => {
    const hub = hubs?.find((h) => h.items.some((it) => cardKey(h.id, it) === key));
    return hub ? cardKey(hub.id, hub.items[0]) : null;
  }, menuItemKey(menu, "home"));

  return (
    <FocusContext.Provider value={focusKey}>
      <div className="home">
        <Backdrop url={hero?.backdrop} />
        <MainNav sections={sections} current="home" />
        <Hero item={hero} />
        <div ref={ref} className="rows">
          {failed && <p className="row-empty">{copy("error")}</p>}
          {hubs === null && !failed && <p className="row-empty">{copy("loading")}</p>}
          {hubs?.length === 0 && <p className="row-empty">{copy("emptyHome")}</p>}
          {hubs?.map((hub) => (
            <Row key={hub.id} rowKey={hub.id} title={hub.title} items={hub.items} onPress={open} onFocusItem={setHero}
              variant={hub.id === "meh.continue" || hub.id === "meh.ondeck" ? "landscape" : "poster"}
              empty={copy("emptyRow")} />
          ))}
        </div>
      </div>
    </FocusContext.Provider>
  );
}
