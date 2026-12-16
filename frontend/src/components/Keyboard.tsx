import { FocusContext, useFocusable } from "@noriginmedia/norigin-spatial-navigation";
import { useEffect, useRef } from "react";
import { Icon, type IconName } from "./Icon";

/**
 * The remote's (or a keyboard's) own keys type too. Backspace deletes while there's something to
 * delete, and only then is Back again.
 */
export function useTyping(text: string, onChange: (next: string) => void): void {
  const textRef = useRef(text);
  textRef.current = text;
  const changeRef = useRef(onChange);
  changeRef.current = onChange;
  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if (e.ctrlKey || e.altKey || e.metaKey) return;
      if (e.key === "Backspace" && textRef.current) {
        changeRef.current(textRef.current.slice(0, -1));
      } else if (e.key.length === 1 && /[\p{L}\p{N} '&:.,!?-]/u.test(e.key)) {
        changeRef.current(textRef.current + e.key.toLowerCase());
      } else {
        return;
      }
      e.preventDefault();
      e.stopImmediatePropagation();
    };
    window.addEventListener("keydown", onKey, true);
    return () => window.removeEventListener("keydown", onKey, true);
  }, []);
}

const LETTERS = "abcdefghijklmnopqrstuvwxyz1234567890".split("");

function Key({ label, icon, focusKey, wide, primary, onPress }: {
  label: string;
  icon?: IconName;
  focusKey: string;
  wide?: boolean;
  primary?: boolean;
  onPress: () => void;
}) {
  const { ref, focused } = useFocusable<HTMLButtonElement>({ focusKey, onEnterPress: onPress });
  return (
    <button ref={ref} type="button" tabIndex={-1} onClick={onPress} aria-label={label}
      className={`key${wide ? " key-wide" : ""}${primary ? " key-primary" : ""}${focused ? " focused" : ""}`}>
      {icon ? <Icon name={icon} className="key-icon" /> : null}
      {!icon || primary ? label : null}
    </button>
  );
}

/**
 * Letters and digits in a grid, then Space, Delete and Clear: typing with arrows and OK. With
 * `onSubmit`, a Search key along the bottom (for searches that run on demand, not as you type).
 */
export function Keyboard({ onKey, onSpace, onDelete, onClear, onSubmit, onTalk, submitLabel = "Search" }: {
  onKey: (c: string) => void;
  onSpace: () => void;
  onDelete: () => void;
  onClear: () => void;
  /** Say it instead (when voice is set up): listens until the speaking stops. */
  onTalk?: () => void;
  onSubmit?: () => void;
  submitLabel?: string;
}) {
  const { ref, focusKey } = useFocusable<HTMLDivElement>({ focusKey: "keyboard", trackChildren: true,
    saveLastFocusedChild: true, preferredChildFocusKey: "kb:a" });
  return (
    <FocusContext.Provider value={focusKey}>
      <div ref={ref} className="keyboard">
        {LETTERS.map((c) => <Key key={c} label={c} focusKey={`kb:${c}`} onPress={() => onKey(c)} />)}
        <Key label="Space" focusKey="kb:space" wide onPress={onSpace} />
        <Key label="Delete" icon="backspace" focusKey="kb:delete" onPress={onDelete} />
        <Key label="Clear" icon="close" focusKey="kb:clear" onPress={onClear} />
        {onTalk && <Key label="Talk" icon="mic" focusKey="kb:talk" onPress={onTalk} />}
        {onSubmit && <Key label={submitLabel} icon="search" focusKey="kb:submit" wide primary onPress={onSubmit} />}
      </div>
    </FocusContext.Provider>
  );
}
