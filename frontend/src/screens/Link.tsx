import { useEffect, useState } from "react";
import { api } from "../api/client";
import type { LinkState } from "../api/types";

/** plex.tv/link flow: show the 4-character code big enough to read from the couch. */
export function Link({ onLinked }: { onLinked: () => void }) {
  const [link, setLink] = useState<LinkState | null>(null);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    let alive = true;
    api.startLink().then(setLink, (e) => setError(String(e)));
    const t = setInterval(async () => {
      try {
        const s = await api.linkStatus();
        if (!alive) return;
        setLink(s);
        if (s.state === "linked") onLinked();
      } catch (e) {
        setError(String(e));
      }
    }, 2000);
    return () => {
      alive = false;
      clearInterval(t);
    };
  }, [onLinked]);

  return (
    <div className="center-screen">
      <h1>Link your Plex account</h1>
      {link?.state === "pending" ? (
        <>
          <p>
            On your phone or computer, go to <strong>plex.tv/link</strong> and enter
          </p>
          <div className="link-code">{link.code}</div>
        </>
      ) : (
        <p>{error ?? "Getting a code…"}</p>
      )}
    </div>
  );
}
