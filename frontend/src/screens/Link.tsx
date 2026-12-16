import { useEffect, useState } from "react";
import { api } from "../api/client";
import type { LinkState } from "../api/types";
import { useCopy } from "../copy";

/** plex.tv/link flow: show the 4-character code big enough to read from the couch. */
export function Link({ onLinked }: { onLinked: () => void }) {
  const copy = useCopy();
  const [link, setLink] = useState<LinkState | null>(null);
  const [error, setError] = useState(false);

  useEffect(() => {
    let alive = true;
    api.startLink().then((s) => alive && setLink(s), () => alive && setError(true));
    const t = setInterval(async () => {
      try {
        let s = await api.linkStatus();
        if (!alive) return;
        if (s.state === "unlinked") s = await api.startLink(); // the code expired: get a fresh one
        setLink(s);
        if (s.state === "linked") onLinked();
      } catch {
        if (alive) setError(true);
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
        <p>{error ? copy("daemonDown") : copy("loading")}</p>
      )}
    </div>
  );
}
