import { useCallback, useEffect, useMemo, useState } from "react";
import { ApiError, api, useDaemonEvents } from "./api/client";
import { demoHubs, isDemo } from "./api/demo";
import type { DaemonEvent, Hub, MediaItem } from "./api/types";
import { useGlobalKeys } from "./nav/keys";
import { Home } from "./screens/Home";
import { Link } from "./screens/Link";

type Screen =
  | { name: "loading" }
  | { name: "link" }
  | { name: "home"; hubs: Hub[] }
  | { name: "error"; message: string };

export function App() {
  const [screen, setScreen] = useState<Screen>({ name: "loading" });
  const [toast, setToast] = useState<string | null>(null);

  const loadHome = useCallback(async () => {
    if (isDemo) return setScreen({ name: "home", hubs: demoHubs });
    try {
      const { hubs } = await api.home();
      setScreen({ name: "home", hubs });
    } catch (e) {
      if (e instanceof ApiError && e.status === 409) setScreen({ name: "link" });
      else setScreen({ name: "error", message: "Can't reach mehd. Trying again, eventually." });
    }
  }, []);

  useEffect(() => {
    loadHome();
  }, [loadHome]);

  // Daemon down: keep retrying quietly.
  useEffect(() => {
    if (screen.name !== "error") return;
    const t = setTimeout(loadHome, 3000);
    return () => clearTimeout(t);
  }, [screen, loadHome]);

  const onEvent = useCallback(
    (e: DaemonEvent) => {
      if (e.type === "playback" && e.state === "ended") loadHome(); // refresh Continue Watching
      if (e.type === "playback" && e.state === "started") setToast(`Playing ${e.title}`);
    },
    [loadHome],
  );
  useDaemonEvents(isDemo ? noop : onEvent);

  useEffect(() => {
    if (!toast) return;
    const t = setTimeout(() => setToast(null), 3000);
    return () => clearTimeout(t);
  }, [toast]);

  const onPlay = useCallback(async (item: MediaItem) => {
    if (isDemo) return setToast(`Demo: would play ${item.title}`);
    try {
      await api.play(item.id);
    } catch {
      setToast(`Couldn't play ${item.title}`);
    }
  }, []);

  const keys = useMemo(() => ({ onPlayPause: () => !isDemo && api.player("pause") }), []);
  useGlobalKeys(keys);

  return (
    <>
      {screen.name === "loading" && <div className="center-screen" />}
      {screen.name === "link" && <Link onLinked={loadHome} />}
      {screen.name === "home" && <Home hubs={screen.hubs} onPlay={onPlay} />}
      {screen.name === "error" && (
        <div className="center-screen">
          <p>{screen.message}</p>
        </div>
      )}
      {toast && <div className="toast">{toast}</div>}
    </>
  );
}

function noop() {}
