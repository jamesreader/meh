import { useEffect, useState } from "react";
import { isYouTubePlaceholder, youTubeFallback } from "./ytpic";

const SETTLE_MS = 220; // focus flicking along a row doesn't load every picture on the way

/**
 * Full-screen art behind a browse screen, like Plex: the focused title's background fills the
 * whole screen under the rows. The next picture loads first, then fades in over the last one.
 */
export function Backdrop({ url, dim = false }: { url: string | null | undefined; dim?: boolean }) {
  const [layers, setLayers] = useState<string[]>([]);

  useEffect(() => {
    let alive = true;
    const t = setTimeout(() => {
      if (!url) { // a tile with no picture (Big Picture, a channel): no picture, not the last one's
        setLayers([]);
        return;
      }
      const load = (u: string) => {
        const img = new Image();
        img.onload = () => {
          if (!alive) return;
          if (isYouTubePlaceholder(img)) { // YouTube has no picture that size: its smaller one
            const next = youTubeFallback(u);
            if (next) load(next);
            return;
          }
          setLayers((ls) => (ls[ls.length - 1] === u ? ls : [...ls.slice(-1), u]));
        };
        img.src = u;
      };
      load(url);
    }, SETTLE_MS);
    return () => {
      alive = false;
      clearTimeout(t);
    };
  }, [url]);

  return (
    <div className={`backdrop${dim ? " backdrop-dim" : ""}`} aria-hidden="true">
      {layers.map((u) => (
        <div key={u} className="backdrop-art" style={{ backgroundImage: `url("${u}")` }} />
      ))}
    </div>
  );
}
