import { FocusContext, useFocusable } from "@noriginmedia/norigin-spatial-navigation";
import { useCallback, useContext, useEffect, useState } from "react";
import { api, useDaemonEvents } from "../api/client";
import type { MediaItem, Section } from "../api/types";
import { Backdrop } from "../components/Backdrop";
import { Hero } from "../components/Hero";
import { MainNav, MenuContext, menuItemKey } from "../components/MainNav";
import { Row, cardKey } from "../components/Row";
import { Slide } from "../components/Slide";
import { useCopy } from "../copy";
import { scrollToFocus, useBackToMenu, useInitialFocus } from "../nav/focus";

const BIG_PICTURE = "steam:bigpicture";

/** Steam's Big Picture: the store, his whole library, friends, Steam's settings. */
function BigPictureTile({ onPress }: { onPress: () => void }) {
  const { ref, focused } = useFocusable<HTMLDivElement>({
    focusKey: BIG_PICTURE,
    onEnterPress: onPress,
    onFocus: (layout) => scrollToFocus(layout.node, "center"),
  });
  return (
    <div className="card-wrap card-landscape" onClick={onPress}>
      <div ref={ref} className={`card park-tile${focused ? " focused" : ""}`} aria-label="Steam Big Picture">
        <span className="park-kicker">Steam</span>
        <span className="park-title">Big Picture</span>
      </div>
      <div className="card-caption">
        <div className="card-caption-sub">Store, library, friends</div>
      </div>
    </div>
  );
}

/**
 * Games (James, 2026-12-16: "direct launching an installed game from MEH."): his installed Steam
 * games, played last first; OK starts one, and quitting it comes back here. Everything else
 * (the store, games not installed) is Steam's own Big Picture.
 */
export function Games({ sections, openSteam, toast }: { sections: Section[]; openSteam: () => void; toast: (m: string) => void }) {
  const copy = useCopy();
  const [games, setGames] = useState<{ items: MediaItem[]; signed_in: boolean } | null>(null);
  const [failed, setFailed] = useState(false);
  const [hero, setHero] = useState<MediaItem | undefined>();
  const { ref, focusKey } = useFocusable<HTMLDivElement>({ focusKey: "games", trackChildren: true });

  const load = useCallback(() => {
    api.steamGames().then((g) => {
      setGames(g);
      setHero((h) => (h ? g.items.find((it) => it.id === h.id) ?? g.items[0] : g.items[0]));
    }, () => setFailed(true));
  }, []);
  useEffect(load, [load]);
  // back from Steam: what he installed (or played) there shows here
  useDaemonEvents((e) => {
    if (e.type === "switch" && e.front === "meh") load();
  });

  const play = (it: MediaItem) => {
    api.playGame(it.id.replace("steam:", "")).then(
      (r) => toast(r.launched === "starting" ? `Starting Steam, then ${it.title}…` : `Starting ${it.title}…`),
      () => toast(`${it.title} didn't start.`),
    );
  };

  const items = games?.items ?? [];
  useInitialFocus(games !== null || failed, items[0] ? cardKey("games", items[0]) : BIG_PICTURE);
  const menu = useContext(MenuContext);
  useBackToMenu((key) => (key.startsWith("games:") && items[0] ? cardKey("games", items[0]) : BIG_PICTURE), menuItemKey(menu, "games"));

  return (
    <FocusContext.Provider value={focusKey}>
      <div className="home games">
        <Backdrop url={hero?.backdrop} dim />
        <MainNav sections={sections} current="games" />
        <Hero item={hero} />
        <Slide ref={ref} className="rows" axis="y">
          {failed && <p className="row-empty">{copy("error")}</p>}
          {games === null && !failed && <p className="row-empty">{copy("loading")}</p>}
          {items.length > 0 && (
            <Row rowKey="games" title="Your games" items={items} onPress={play} onFocusItem={setHero} />
          )}
          {games && items.length === 0 && (
            <p className="row-empty">
              {games.signed_in
                ? "No games installed yet. Get some from the store in Big Picture; they show up here."
                : "Sign in to Steam in Big Picture, then install some games. They show up here."}
            </p>
          )}
          <Row rowKey="steam" title="Steam" items={[]}>
            <BigPictureTile onPress={openSteam} />
          </Row>
        </Slide>
      </div>
    </FocusContext.Provider>
  );
}
