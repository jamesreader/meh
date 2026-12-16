import { useFocusable } from "@noriginmedia/norigin-spatial-navigation";
import { Children, type ReactNode } from "react";
import { scrollToFocus } from "../nav/focus";
import { Icon, type IconName } from "./Icon";

interface Props {
  focusKey: string;
  onPress: () => void;
  icon: IconName;
  /** The label, shown only while focused (James: icons unless highlighted). Plain: "Play" says Play. */
  children: ReactNode;
  primary?: boolean;
  /** Never show the label, even focused (the player's Play/Pause: the symbol says it). */
  iconOnly?: boolean;
  className?: string;
  onFocus?: () => void;
}

/**
 * A focusable button: just its icon until focused, then icon and label. The label stays in the
 * DOM (collapsed, not hidden), so it is still the button's accessible name.
 */
export function Button({ focusKey, onPress, icon, children, primary, iconOnly, className, onFocus }: Props) {
  const { ref, focused } = useFocusable<HTMLButtonElement>({
    focusKey,
    onEnterPress: onPress,
    onFocus: (layout) => {
      scrollToFocus(layout.node);
      onFocus?.();
    },
  });
  const label = Children.toArray(children).join("");
  return (
    <button
      ref={ref}
      type="button"
      tabIndex={-1}
      aria-label={label}
      className={`btn${primary ? " btn-primary" : ""}${iconOnly ? " btn-icon-only" : ""}${focused ? " focused" : ""}${className ? ` ${className}` : ""}`}
      onClick={onPress}
    >
      <Icon name={icon} className="btn-icon" />
      {!iconOnly && <span className="btn-label"><span>{children}</span></span>}
    </button>
  );
}
