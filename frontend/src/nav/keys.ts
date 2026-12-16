import { useEffect, useRef } from "react";

// Remote buttons arrive as keyboard events. The air mouse's Back lands as one of these
// depending on the shell (X11 keysym XF86Back -> "BrowserBack" in Chromium).
const BACK_KEYS = new Set(["Escape", "Backspace", "BrowserBack", "GoBack"]);

export function isBack(e: KeyboardEvent): boolean {
  return BACK_KEYS.has(e.key);
}

/**
 * Back, handled by the innermost screen or overlay that registered last. A picker open on top
 * of the player closes before the player does, and so on down to the root screen.
 */
type BackHandler = () => boolean | void;
const backStack: BackHandler[] = [];

function back(): void {
  for (let i = backStack.length - 1; i >= 0; i--) {
    if (backStack[i]() !== false) return;
  }
}

window.addEventListener("keydown", (e) => {
  if (!isBack(e)) return;
  e.preventDefault();
  back();
});

// An air mouse's Back can arrive as the mouse "back" button (button 3) instead of a key.
window.addEventListener("mouseup", (e) => {
  if (e.button !== 3) return;
  e.preventDefault();
  back();
});

/** Register a Back handler while mounted. Return false from it to let the next one handle Back. */
export function useBack(handler: BackHandler, active = true): void {
  const ref = useRef(handler);
  ref.current = handler;
  useEffect(() => {
    if (!active) return;
    const h: BackHandler = () => ref.current();
    backStack.push(h);
    return () => {
      const i = backStack.lastIndexOf(h);
      if (i >= 0) backStack.splice(i, 1);
    };
  }, [active]);
}

export const PLAY_PAUSE_KEYS = new Set(["MediaPlayPause", "MediaPlay", "MediaPause"]);

/** Global media keys the spatial-navigation layer doesn't own. */
export function useMediaKeys(handlers: { onPlayPause?: () => void }): void {
  const ref = useRef(handlers);
  ref.current = handlers;
  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      // A remote's one Play/Pause button arrives as MediaPlay in the shell (Qt reads X11's
      // XF86AudioPlay that way) and as MediaPlayPause in Chromium: both toggle, and so does Pause.
      if (PLAY_PAUSE_KEYS.has(e.key) && ref.current.onPlayPause) {
        e.preventDefault();
        ref.current.onPlayPause();
      }
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, []);
}
