import { FocusContext, useFocusable } from "@noriginmedia/norigin-spatial-navigation";
import type { Letter } from "../api/types";

/** The first character a title files under, as Plex's jump bar counts them ("#" for anything not A-Z). */
export function letterOf(title: string | undefined): string {
  const c = (title ?? "").replace(/^(the|a|an)\s+/i, "").charAt(0).toUpperCase();
  return c >= "A" && c <= "Z" ? c : "#";
}

/** Where each letter starts in a title-sorted list: Plex's per-letter counts, summed in list order. */
export function letterOffsets(letters: Letter[], desc: boolean): { letter: Letter; offset: number }[] {
  const ordered = desc ? [...letters].reverse() : letters;
  let at = 0;
  return ordered.map((letter) => {
    const offset = at;
    at += letter.count;
    return { letter, offset };
  });
}

function Jump({ letter, active, first, last, onPress }: {
  letter: Letter;
  active: boolean;
  first: boolean;
  last: boolean;
  onPress: () => void;
}) {
  // The right edge of the screen: Right goes nowhere, and Up/Down stop at the ends of the bar.
  const { ref, focused } = useFocusable<HTMLButtonElement>({
    focusKey: `jump:${letter.key}`,
    onEnterPress: onPress,
    onArrowPress: (d) => d !== "right" && !(first && d === "up") && !(last && d === "down"),
  });
  return (
    <button ref={ref} className={`jump${focused ? " focused" : ""}${active ? " active" : ""}`} onClick={onPress}
      aria-label={`Jump to ${letter.title}`}>
      {letter.title}
    </button>
  );
}

/**
 * Plex's A-Z bar down the right of a title-sorted library. Right from the grid's last column lands
 * on the letter you're in; OK jumps the grid to that letter's first title.
 */
export function JumpBar({ letters, desc, current, onJump }: {
  letters: Letter[];
  desc: boolean;
  current: string;
  onJump: (offset: number) => void;
}) {
  const stops = letterOffsets(letters, desc);
  const here = stops.some((s) => s.letter.key === current) ? current : stops[0]?.letter.key;
  const { ref, focusKey } = useFocusable<HTMLDivElement>({
    focusKey: "jumpbar",
    trackChildren: true,
    preferredChildFocusKey: here ? `jump:${here}` : undefined,
  });
  if (stops.length < 2) return null;
  return (
    <FocusContext.Provider value={focusKey}>
      <nav ref={ref} className="jumpbar" aria-label="Jump to letter">
        {stops.map(({ letter, offset }, i) => (
          <Jump key={letter.key} letter={letter} active={letter.key === here} first={i === 0} last={i === stops.length - 1}
            onPress={() => onJump(offset)} />
        ))}
      </nav>
    </FocusContext.Provider>
  );
}
