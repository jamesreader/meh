import { FocusContext, useFocusable } from "@noriginmedia/norigin-spatial-navigation";
import type { SearchScope } from "../api/types";
import { useNav } from "../nav/router";
import { Button } from "./Button";

/**
 * A browse screen's own Search, top right under the menu (James, 2026-12-19: "library-scoped
 * search on each screen"). It opens Search stacked on this screen, looking only here; Back
 * comes back. Like a library's Sort row, Up from the screen's first row lands on it (then the
 * menu): it's a strip the width of the screen, so it's the nearest thing above any card.
 */
export function SearchButton({ scope, label }: { scope: SearchScope; label: string }) {
  const nav = useNav();
  const { ref, focusKey } = useFocusable<HTMLDivElement>({
    focusKey: "screen-search", trackChildren: true, preferredChildFocusKey: SEARCH_KEY,
  });
  return (
    <FocusContext.Provider value={focusKey}>
      <div ref={ref} className="screen-search">
        <Button focusKey={SEARCH_KEY} icon="search" onPress={() => nav.push({ name: "search", scope })}>{label}</Button>
      </div>
    </FocusContext.Provider>
  );
}
const SEARCH_KEY = "screen-search-btn";
