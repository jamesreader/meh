import { useEffect } from "react";

// Remote buttons arrive as keyboard events. The air mouse's Back lands as one of these
// depending on the shell (X11 keysym XF86Back -> "BrowserBack" in Chromium).
const BACK_KEYS = new Set(["Escape", "Backspace", "BrowserBack", "GoBack"]);

export function isBack(e: KeyboardEvent): boolean {
  return BACK_KEYS.has(e.key);
}

/** Global handlers for keys the spatial-navigation layer doesn't own. */
export function useGlobalKeys(handlers: { onBack?: () => void; onPlayPause?: () => void }): void {
  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if (isBack(e) && handlers.onBack) {
        e.preventDefault();
        handlers.onBack();
      } else if (e.key === "MediaPlayPause" && handlers.onPlayPause) {
        e.preventDefault();
        handlers.onPlayPause();
      }
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [handlers]);
}
