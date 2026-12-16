import { FocusContext, useFocusable } from "@noriginmedia/norigin-spatial-navigation";
import { useEffect, useState } from "react";
import { api } from "../api/client";
import type { Hub, MediaItem, Section } from "../api/types";
import { Hero } from "../components/Hero";
import { Row, cardKey } from "../components/Row";
import { TopNav } from "../components/TopNav";
import { useCopy } from "../copy";
import { useInitialFocus } from "../nav/focus";
import { routeFor, useNav } from "../nav/router";

/** Continue Watching, On Deck, Recently Added, under a hero that follows focus. */
export function Home({ sections }: { sections: Section[] }) {
  const nav = useNav();
  const copy = useCopy();
  const [hubs, setHubs] = useState<Hub[] | null>(null);
  const [failed, setFailed] = useState(false);
  const [hero, setHero] = useState<MediaItem | undefined>();
  const { ref, focusKey } = useFocusable<HTMLDivElement>({ focusKey: "home", trackChildren: true });

  useEffect(() => {
    api.home().then((r) => {
      setHubs(r.hubs);
      setHero(r.hubs[0]?.items[0]);
    }, () => setFailed(true));
  }, []);

  const first = hubs?.[0];
  useInitialFocus(hubs !== null, first?.items[0] ? cardKey(first.id, first.items[0]) : "topnav");
  const open = (item: MediaItem) => nav.push(routeFor(item));

  return (
    <FocusContext.Provider value={focusKey}>
      <div className="home">
        <TopNav sections={sections} current="home" />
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
