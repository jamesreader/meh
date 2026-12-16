import { useFocusable } from "@noriginmedia/norigin-spatial-navigation";
import type { ReactNode } from "react";
import { scrollToFocus } from "../nav/focus";

interface Props {
  focusKey: string;
  onPress: () => void;
  children: ReactNode;
  primary?: boolean;
  icon?: ReactNode;
  className?: string;
  onFocus?: () => void;
}

/** A plain, focusable button. Labels stay plain: "Play" says Play. */
export function Button({ focusKey, onPress, children, primary, icon, className, onFocus }: Props) {
  const { ref, focused } = useFocusable<HTMLButtonElement>({
    focusKey,
    onEnterPress: onPress,
    onFocus: (layout) => {
      scrollToFocus(layout.node);
      onFocus?.();
    },
  });
  return (
    <button
      ref={ref}
      type="button"
      tabIndex={-1}
      className={`btn${primary ? " btn-primary" : ""}${focused ? " focused" : ""}${className ? ` ${className}` : ""}`}
      onClick={onPress}
    >
      {icon && <span className="btn-icon" aria-hidden>{icon}</span>}
      <span>{children}</span>
    </button>
  );
}
