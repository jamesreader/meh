import { forwardRef, useCallback, useEffect, useRef, type HTMLAttributes, type ReactNode } from "react";
import { reclamp } from "../nav/slide";

interface Props extends Omit<HTMLAttributes<HTMLDivElement>, "className" | "children"> {
  axis: "x" | "y";
  className: string;
  children?: ReactNode;
}

/**
 * A window onto content that moves by transform when focus moves (nav/slide.ts): the content sits
 * in one `.slide` child, and the window clips it. Use it where a list or a page used to scroll.
 */
export const Slide = forwardRef<HTMLDivElement, Props>(function Slide({ axis, className, children, ...rest }, outer) {
  const own = useRef<HTMLDivElement | null>(null);
  const content = useRef<HTMLDivElement>(null);
  const setRef = useCallback((el: HTMLDivElement | null) => {
    own.current = el;
    if (typeof outer === "function") outer(el);
    else if (outer) outer.current = el;
  }, [outer]);
  useEffect(() => {
    const view = own.current;
    const inner = content.current;
    if (!view || !inner) return;
    const ro = new ResizeObserver(() => reclamp(view));
    ro.observe(view);
    ro.observe(inner);
    return () => ro.disconnect();
  }, []);
  return (
    <div {...rest} ref={setRef} className={className} data-slide={axis}>
      <div ref={content} className="slide">{children}</div>
    </div>
  );
});
