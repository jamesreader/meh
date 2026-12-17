/**
 * Focus moves slide the screen instead of popping it (James, 2026-12-16: "I'd like a quick slide").
 *
 * A container marked `data-slide="x"` or `"y"` is a window (overflow: clip) onto one child, its
 * `.slide`, which moves by transform: translate3d only, so the compositor does the work at 4K.
 * A move while a slide is under way starts from wherever it is (a CSS transition retargets from
 * its current value), and a held key's repeats use a short linear glide that keeps pace with the
 * repeat rate instead of queueing. Containers that still scroll natively get scrollTo.
 */

const SLIDE_MS = 180;
const REPEAT_MS = 90; // held key: about two repeats' worth, linear, so it glides without lag
const EASE_OUT = "cubic-bezier(0.22, 0.9, 0.3, 1)";

let animations = true;
let repeating = false;

/** Settings → System → Animations. Off: every move jumps straight there. */
export function setAnimations(on: boolean): void {
  animations = on;
  document.documentElement.classList.toggle("no-anim", !on);
}
export const animationsOn = (): boolean => animations;

// Whether the move in progress comes from a held key: the browser's own repeat flag, or presses
// closer together than a person taps (remotes that send each repeat as a fresh press). Registered
// at load, in the capture phase, so it runs before the navigator moves focus.
let lastKeyAt = 0;
window.addEventListener("keydown", (e) => {
  const now = performance.now();
  repeating = e.repeat || now - lastKeyAt < 160;
  lastKeyAt = now;
}, true);

type Axis = "x" | "y";
export type Block = "nearest" | "center" | "start";

/** Where each slide is headed (not where it is mid-move). */
const targets = new WeakMap<HTMLElement, number>();

const contentOf = (viewport: HTMLElement): HTMLElement | null =>
  (viewport.firstElementChild as HTMLElement | null)?.classList.contains("slide") ? (viewport.firstElementChild as HTMLElement) : null;

/** How far the content is moved right now, mid-transition included. */
function currentOffset(viewport: HTMLElement, axis: Axis): number {
  const content = contentOf(viewport);
  if (!content) return 0;
  const t = getComputedStyle(content).transform;
  if (!t || t === "none") return 0;
  const m = new DOMMatrixReadOnly(t);
  return -(axis === "x" ? m.m41 : m.m42);
}

function px(style: CSSStyleDeclaration, prop: string): number {
  return parseFloat(style.getPropertyValue(prop)) || 0;
}

/** Move a slide's content to `offset` (clamped), animated or not. */
function apply(viewport: HTMLElement, axis: Axis, offset: number, animate: boolean): void {
  const content = contentOf(viewport);
  if (!content) return;
  const s = getComputedStyle(viewport);
  const [padStart, padEnd, size, view] = axis === "x"
    ? [px(s, "padding-left"), px(s, "padding-right"), content.offsetWidth, viewport.clientWidth]
    : [px(s, "padding-top"), px(s, "padding-bottom"), content.offsetHeight, viewport.clientHeight];
  const max = Math.max(0, padStart + size + padEnd - view);
  const to = Math.round(Math.min(max, Math.max(0, offset)));
  if (targets.get(viewport) === to && content.style.transform) return;
  targets.set(viewport, to);
  content.style.transition = animate && animations
    ? `transform ${repeating ? REPEAT_MS : SLIDE_MS}ms ${repeating ? "linear" : EASE_OUT}`
    : "none";
  content.style.transform = axis === "x" ? `translate3d(${-to}px, 0, 0)` : `translate3d(0, ${-to}px, 0)`;
}

/** Where a slide is headed. */
export const slideOffset = (viewport: HTMLElement): number => targets.get(viewport) ?? 0;

/** Move a slide by `delta` at once (cards added in front: keep what's on screen where it was). */
export function nudgeSlide(viewport: HTMLElement, delta: number): void {
  const axis = viewport.dataset.slide as Axis;
  apply(viewport, axis, slideOffset(viewport) + delta, false);
}

/** Keep a slide inside its content after a resize (rows removed, a window change): no animation. */
export function reclamp(viewport: HTMLElement): void {
  const axis = viewport.dataset.slide as Axis;
  if (contentOf(viewport)) apply(viewport, axis, slideOffset(viewport), false);
}

/** Send a slide to an offset (Library's back-to-the-top). */
export function slideTo(viewport: HTMLElement, offset: number, animate = true): void {
  apply(viewport, viewport.dataset.slide as Axis, offset, animate);
}

/**
 * Bring `node` into view in every container it's in: slides by transform, real scrollers by
 * scrollTo. `block` is for the vertical (nearest, or centred); sideways is always nearest.
 */
export function slideIntoView(node: HTMLElement, block: Block = "nearest", instant = false): void {
  const animate = !instant;
  for (let el = node.parentElement; el && el !== document.body; el = el.parentElement) {
    const slide = el.dataset.slide;
    const axes: Axis[] = [];
    let native = false;
    if (slide === "x" || slide === "y") {
      if (!contentOf(el)) continue;
      axes.push(slide);
    } else {
      const s = getComputedStyle(el);
      const scrolls = (v: string) => v === "auto" || v === "scroll";
      if (scrolls(s.overflowY) && el.scrollHeight > el.clientHeight) axes.push("y");
      if (scrolls(s.overflowX) && el.scrollWidth > el.clientWidth) axes.push("x");
      if (!axes.length) continue;
      native = true;
    }
    for (const axis of axes) {
      const r = node.getBoundingClientRect();
      const c = el.getBoundingClientRect();
      // the node's own box (its focus scale grows it about its centre), in the container's
      // scrolled coordinates
      const size = axis === "x" ? node.offsetWidth : node.offsetHeight;
      const centre = axis === "x" ? r.left + r.width / 2 : r.top + r.height / 2;
      const edge = axis === "x" ? c.left + el.clientLeft : c.top + el.clientTop;
      const now = native ? (axis === "x" ? el.scrollLeft : el.scrollTop) : currentOffset(el, axis);
      const start = centre - size / 2 - edge + now;
      const view = axis === "x" ? el.clientWidth : el.clientHeight;
      const style = getComputedStyle(el);
      const margin = axis === "x" ? px(style, "scroll-padding-left") : px(style, "scroll-padding-top");
      const from = native ? now : slideOffset(el);
      let to = from;
      if (axis === "y" && block === "center") to = start + size / 2 - view / 2;
      else if (axis === "y" && block === "start") to = start - margin;
      else if (start - margin < from) to = start - margin;
      else if (start + size + margin > from + view) to = start + size + margin - view;
      if (native) {
        const opts: ScrollToOptions = { behavior: animate && animations ? "smooth" : "instant" };
        if (axis === "x") opts.left = to;
        else opts.top = to;
        if (Math.round(to) !== Math.round(now)) el.scrollTo(opts);
      } else {
        apply(el, axis, to, animate);
      }
    }
  }
}
