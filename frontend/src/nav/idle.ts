/**
 * Every key press and remote click comes through here first: this registers at load, ahead of
 * every screen's own capture listeners. It keeps the screensaver's idle clock, and while the
 * screensaver is up, the press that wakes it goes no further (nor do its repeats or its release).
 */
type Waker = (key: string) => void;

let last = Date.now();
let waker: Waker | null = null;
let held: string | null = null; // the key that woke it, until it's let go
let clickUntil = 0; // the rest of the click that woke it

/** When a key or button was last pressed. */
export const lastInput = (): number => last;
/** Counts as a press for the idle clock (voice, say). */
export const touch = (): void => {
  last = Date.now();
};
/** While set, the next press calls this instead of reaching the page. */
export function onWake(w: Waker | null): void {
  waker = w;
}

const swallow = (e: Event) => {
  e.preventDefault();
  e.stopImmediatePropagation();
};

function wake(e: Event, key: string): void {
  swallow(e);
  const w = waker!;
  waker = null;
  w(key);
}

window.addEventListener("keydown", (e) => {
  last = Date.now();
  if (held !== null) {
    if (e.key === held && e.repeat) return swallow(e);
    held = null; // a fresh press: its release was missed
  }
  if (!waker) return;
  held = e.key;
  wake(e, e.key);
}, true);

window.addEventListener("keyup", (e) => {
  if (held !== null && e.key === held) {
    held = null;
    swallow(e);
  }
}, true);

for (const type of ["mousedown", "mouseup", "click", "auxclick", "wheel"]) {
  window.addEventListener(type, (e) => {
    last = Date.now();
    if (Date.now() < clickUntil) return swallow(e);
    if (!waker || (type !== "mousedown" && type !== "wheel")) return;
    clickUntil = Date.now() + 600;
    wake(e, type === "wheel" ? "Wheel" : `Mouse${(e as MouseEvent).button}`);
  }, { capture: true, passive: false });
}
