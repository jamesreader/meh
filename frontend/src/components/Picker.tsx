import { FocusContext, setFocus, useFocusable } from "@noriginmedia/norigin-spatial-navigation";
import { useEffect } from "react";
import { useBack } from "../nav/keys";
import { slideIntoView } from "../nav/slide";
import { Slide } from "./Slide";

let openedAt = 0; // the first focus in a just-opened picker lands without a slide

export interface PickerOption {
  id: number | null;
  label: string;
  detail?: string;
  selected: boolean;
}

function Option({ opt, focusKey, onPick }: { opt: PickerOption; focusKey: string; onPick: (o: PickerOption) => void }) {
  const { ref, focused } = useFocusable<HTMLLIElement>({
    focusKey,
    onEnterPress: () => onPick(opt),
    onFocus: (l) => slideIntoView(l.node, "nearest", performance.now() - openedAt < 250),
  });
  return (
    <li ref={ref} className={`picker-option${focused ? " focused" : ""}${opt.selected ? " selected" : ""}`} onClick={() => onPick(opt)}>
      <span className="picker-check" aria-hidden>{opt.selected ? "●" : ""}</span>
      <span className="picker-label">{opt.label}</span>
      {opt.detail && <span className="picker-detail">{opt.detail}</span>}
    </li>
  );
}

/** A side sheet of choices (audio track, subtitle track). Back closes it. */
export function Picker({ title, options, onPick, onClose }: {
  title: string;
  options: PickerOption[];
  onPick: (o: PickerOption) => void;
  onClose: () => void;
}) {
  const { ref, focusKey } = useFocusable<HTMLDivElement>({ focusKey: "picker", isFocusBoundary: true, trackChildren: true });
  useBack(() => onClose());
  useEffect(() => {
    const sel = options.findIndex((o) => o.selected);
    openedAt = performance.now();
    setFocus(`picker:${Math.max(sel, 0)}`);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);
  return (
    <FocusContext.Provider value={focusKey}>
      <div className="picker-scrim">
        <Slide ref={ref} axis="y" className="picker" role="dialog" aria-label={title}>
          <h2>{title}</h2>
          <ul>
            {options.map((o, i) => (
              <Option key={`${o.id}`} opt={o} focusKey={`picker:${i}`} onPick={onPick} />
            ))}
          </ul>
        </Slide>
      </div>
    </FocusContext.Provider>
  );
}
