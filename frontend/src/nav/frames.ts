/**
 * How smooth the slides really are on the TV: from a burst of arrow presses until things settle,
 * time every frame, then tell mehd (it logs "frames: ..."). A frame that takes over 1.5 frame
 * intervals is a dropped one. Costs nothing between bursts.
 */
// not imported from api/demo: this module loads first, and pulling the demo in here would load it
// before the API client that picks between them
const isDemo = new URLSearchParams(location.search).has("demo");

const ARROWS = new Set(["ArrowUp", "ArrowDown", "ArrowLeft", "ArrowRight"]);
const SETTLE_MS = 400; // after the last press: the slide (180 ms) and the focus ease are done
const FRAME_MS = 1000 / 60;

let burst: { keys: number; repeats: number; last: number; times: number[] } | null = null;

function tick(t: number): void {
  if (!burst) return;
  burst.times.push(t);
  if (t - burst.last < SETTLE_MS) {
    requestAnimationFrame(tick);
    return;
  }
  const { keys, repeats, times } = burst;
  burst = null;
  const gaps = times.slice(1).map((x, i) => x - times[i]);
  if (gaps.length < 5) return;
  const report = {
    keys, repeats, frames: gaps.length, ms: Math.round(times[times.length - 1] - times[0]),
    worst_ms: Math.round(Math.max(...gaps) * 10) / 10,
    dropped: gaps.reduce((n, g) => n + Math.max(0, Math.round(g / FRAME_MS) - 1), 0),
    animations: !document.documentElement.classList.contains("no-anim"),
    screen: document.documentElement.dataset.screen ?? null,
  };
  void fetch("/api/debug/frames", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(report) })
    .catch(() => undefined);
}

if (!isDemo) {
  window.addEventListener("keydown", (e) => {
    if (!ARROWS.has(e.key)) return;
    const now = performance.now();
    if (burst) {
      burst.keys += 1;
      burst.repeats += e.repeat ? 1 : 0;
      burst.last = now;
    } else {
      burst = { keys: 1, repeats: e.repeat ? 1 : 0, last: now, times: [] };
      requestAnimationFrame(tick);
    }
  }, true);
}
