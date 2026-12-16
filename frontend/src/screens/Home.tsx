import { FocusContext, setFocus, useFocusable } from "@noriginmedia/norigin-spatial-navigation";
import { useEffect, useState } from "react";
import type { Hub, MediaItem } from "../api/types";
import { Hero } from "../components/Hero";
import { Row, cardKey } from "../components/Row";

interface Props {
  hubs: Hub[];
  onPlay: (item: MediaItem) => void;
}

export function Home({ hubs, onPlay }: Props) {
  const [hero, setHero] = useState<MediaItem | undefined>(hubs[0]?.items[0]);
  const { ref, focusKey } = useFocusable<HTMLDivElement>({ focusKey: "home", trackChildren: true });

  useEffect(() => {
    const first = hubs[0];
    if (first?.items[0]) setFocus(cardKey(first, first.items[0]));
  }, [hubs]);

  return (
    <FocusContext.Provider value={focusKey}>
      <div className="home">
        <Hero item={hero} />
        <div ref={ref} className="rows">
          {hubs.map((hub) => (
            <Row key={hub.id} hub={hub} onPress={onPlay} onFocusItem={setHero} />
          ))}
        </div>
      </div>
    </FocusContext.Provider>
  );
}
