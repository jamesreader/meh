import { useFocusable } from "@noriginmedia/norigin-spatial-navigation";
import type { Person } from "../api/types";
import { scrollToFocus } from "../nav/focus";

function initials(name: string): string {
  return name.split(/\s+/).filter(Boolean).slice(0, 2).map((p) => p[0]).join("").toUpperCase();
}

export function PersonCard({ person, focusKey, onPress }: { person: Person; focusKey: string; onPress: (p: Person) => void }) {
  const { ref, focused } = useFocusable<HTMLDivElement>({
    focusKey,
    onEnterPress: () => onPress(person),
    onFocus: (layout) => scrollToFocus(layout.node, "center"),
  });
  return (
    <div ref={ref} className={`person-card${focused ? " focused" : ""}`} onClick={() => onPress(person)}>
      <div className="person-photo">
        {person.photo ? <img src={person.photo} alt="" loading="lazy" /> : <span>{initials(person.name)}</span>}
      </div>
      <div className="person-name">{person.name}</div>
      {person.role && <div className="person-role">{person.role}</div>}
    </div>
  );
}
