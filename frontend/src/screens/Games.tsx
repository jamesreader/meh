import { FocusContext, useFocusable } from "@noriginmedia/norigin-spatial-navigation";
import { useCallback, useContext, useEffect, useState } from "react";
import { api, useDaemonEvents } from "../api/client";
import type { MediaItem, Section, SteamGames } from "../api/types";
import { Backdrop } from "../components/Backdrop";
import { Hero } from "../components/Hero";
import { MainNav, MenuContext, menuItemKey } from "../components/MainNav";
import { Row, cardKey } from "../components/Row";
import { Slide } from "../components/Slide";
import { useCopy } from "../copy";
import { HeroProvider, itemOf, useBrowse, useTile } from "../nav/browse";
import { useInitialFocus } from "../nav/focus";
import { SearchButton } from "../components/SearchButton";

const BIG_PICTURE = "steam:bigpicture";

/** Steam's Big Picture: the store, his whole library, friends, Steam's settings. */
function BigPictureTile({ onPress }: { onPress: () => void }) {
  const { ref, focused } = useTile({
    focusKey: BIG_PICTURE, onPress,
    hero: itemOf({ source: "steam", id: BIG_PICTURE, title: "Big Picture", subtitle: "Steam · the store, your whole library, friends" }),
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

/** OK on a game: start it here, or stream it from the PC it's on (Games, and its Search). */
export function playGame(it: MediaItem, toast: (m: string) => void): void {
  if (it.host && !it.online) {
    toast(`${it.host} is off, or Steam isn't running on it. Turn it on, then try again.`);
    return;
  }
  const what = it.host ? `streaming ${it.title} from ${it.host}` : it.title;
  api.playGame(it.id.replace("steam:", "")).then(
    (r) => toast(r.launched === "starting" ? `Starting Steam, then ${what}…` : it.host ? `Streaming ${it.title} from ${it.host}…` : `Starting ${it.title}…`),
    () => toast(`${it.title} didn't start.`),
  );
}

/**
 * Games (James, 2026-12-16: "direct launching an installed game from MEH."): his installed Steam
 * games, played last first; OK starts one, and quitting it comes back here. Then a row for each of
 * his other PCs (2026-12-18: "games available to stream from other PCs on my network"): OK
 * streams it from there with Steam Remote Play. Everything else (the store, games not installed
 * anywhere) is Steam's own Big Picture.
 */
export function Games({ sections, openSteam, toast }: { sections: Section[]; openSteam: () => void; toast: (m: string) => void }) {
  const copy = useCopy();
  const [games, setGames] = useState<SteamGames | null>(null);
  const [failed, setFailed] = useState(false);
  const { ref, focusKey } = useFocusable<HTMLDivElement>({ focusKey: "games", trackChildren: true });

  const items = games?.items ?? [];
  const hosts = games?.hosts ?? [];
  const menu = useContext(MenuContext);
  const { hero, setHero } = useBrowse(menuItemKey(menu, "games"), { first: items[0] ?? hosts[0]?.items[0] });
  const load = useCallback(() => {
    api.steamGames().then((g) => {
      setGames(g);
      const all = [...g.items, ...(g.hosts ?? []).flatMap((pc) => pc.items)];
      setHero((h) => h && all.find((it) => it.id === h.id)); // played just now: its "Played" line, fresh
    }, () => setFailed(true));
  }, []);
  useEffect(load, [load]);
  // back from Steam: what he installed (or played) there shows here
  useDaemonEvents((e) => {
    if (e.type === "switch" && e.front === "meh") load();
  });

  const play = (it: MediaItem) => playGame(it, toast);

  const first = items[0] ? cardKey("games", items[0]) : hosts[0] ? cardKey(`pc:${hosts[0].id}`, hosts[0].items[0]) : BIG_PICTURE;
  useInitialFocus(games !== null || failed, first);

  return (
    <FocusContext.Provider value={focusKey}>
      <HeroProvider value={setHero}>
      <div className="home games">
        <Backdrop url={hero?.backdrop} dim />
        <MainNav sections={sections} current="games" below={first} />
        <SearchButton scope={{ kind: "games" }} label="Search games" />
        <Hero item={hero} />
        <Slide ref={ref} className="rows" axis="y">
          {failed && <p className="row-empty">{copy("error")}</p>}
          {games === null && !failed && <p className="row-empty">{copy("loading")}</p>}
          {items.length > 0 && (
            <Row rowKey="games" title="Your games" items={items} onPress={play} />
          )}
          {hosts.map((pc) => (
            <Row key={pc.id} rowKey={`pc:${pc.id}`} title={pc.online ? `Stream from ${pc.hostname}` : `On ${pc.hostname} (off)`}
              items={pc.items} onPress={play} />
          ))}
          {games && items.length === 0 && hosts.length === 0 && (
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
      </HeroProvider>
    </FocusContext.Provider>
  );
}
