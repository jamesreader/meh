import { FocusContext, useFocusable } from "@noriginmedia/norigin-spatial-navigation";
import { useEffect, useState } from "react";
import { api } from "../api/client";
import type { ArtKind, Artwork } from "../api/types";
import { useIndexGrid } from "../components/Grid";
import { useCopy } from "../copy";
import { scrollToFocus, useInitialFocus } from "../nav/focus";
import { useNav } from "../nav/router";
import { Slide } from "../components/Slide";

const GRID = "art";

function Tile({ a, kind, focusKey, onPress }: { a: Artwork; kind: ArtKind; focusKey: string; onPress: (a: Artwork) => void }) {
  const { ref, focused } = useFocusable<HTMLDivElement>({
    focusKey,
    onEnterPress: () => onPress(a),
    onFocus: (l) => scrollToFocus(l.node),
  });
  return (
    <div className={`art-tile art-${kind}`} onClick={() => onPress(a)}>
      <div ref={ref} className={`card${focused ? " focused" : ""}`}>
        <img src={a.image} alt="" loading="lazy" decoding="async" />
        {a.selected && <span className="art-current">Current</span>}
      </div>
      {a.provider && <div className="card-caption-sub art-provider">{a.provider}</div>}
    </div>
  );
}

/** Every poster (or background) Plex's agents offer for a title; OK makes one the title's own. */
export function ArtworkPicker({ id, kind, title, toast }: { id: string; kind: ArtKind; title: string; toast: (msg: string) => void }) {
  const nav = useNav();
  const copy = useCopy();
  const [items, setItems] = useState<Artwork[] | null>(null);
  const [failed, setFailed] = useState(false);
  const [busy, setBusy] = useState(false);
  const columns = kind === "poster" ? 7 : 4;
  const { ref, focusKey } = useIndexGrid(GRID, items?.length ?? 0, columns);

  useEffect(() => {
    let alive = true;
    api.artwork(id, kind).then((r) => alive && setItems(r.items), () => alive && setFailed(true));
    return () => {
      alive = false;
    };
  }, [id, kind]);

  useInitialFocus(!!items?.length, () => `${GRID}:${Math.max(0, items?.findIndex((a) => a.selected) ?? 0)}`);

  const pick = async (a: Artwork) => {
    if (busy) return;
    if (a.selected) {
      nav.pop();
      return;
    }
    setBusy(true);
    try {
      await api.setArtwork(id, kind, a.id);
      toast(copy(kind === "poster" ? "posterSet" : "backgroundSet"));
      nav.pop();
    } catch {
      toast(copy("error"));
      setBusy(false);
    }
  };

  return (
    <div className="library art-picker">
      <Slide className="library-scroll" axis="y">
        <header className="library-head">
          <h1>{kind === "poster" ? "Choose a poster" : "Choose a background"}</h1>
          <span className="muted">{title}{items?.length ? ` · ${items.length} to choose from` : ""}</span>
        </header>
        {failed && <p className="row-empty">{copy("error")}</p>}
        {!failed && !items && <p className="row-empty">{copy("loading")}</p>}
        {items && !items.length && <p className="row-empty">{copy("noArtwork")}</p>}
        <FocusContext.Provider value={focusKey}>
          <div ref={ref} className="grid" style={{ gridTemplateColumns: `repeat(${columns}, 1fr)` }}>
            {items?.map((a, i) => <Tile key={a.id} a={a} kind={kind} focusKey={`${GRID}:${i}`} onPress={pick} />)}
          </div>
        </FocusContext.Provider>
      </Slide>
    </div>
  );
}
