import { useEffect, useState } from "react";

const SETTLE_MS = 220; // focus flicking along a row doesn't load every picture on the way

/**
 * Full-screen art behind a browse screen, like Plex: the focused title's background fills the
 * whole screen under the rows. The next picture loads first, then fades in over the last one.
 */
export function Backdrop({ url, dim = false }: { url: string | null | undefined; dim?: boolean }) {
  const [layers, setLayers] = useState<string[]>([]);

  useEffect(() => {
    if (!url) return;
    let alive = true;
    const t = setTimeout(() => {
      const img = new Image();
      img.onload = () => alive && setLayers((ls) => (ls[ls.length - 1] === url ? ls : [...ls.slice(-1), url]));
      img.src = url;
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
