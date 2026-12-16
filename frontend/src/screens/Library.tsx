import { FocusContext, useFocusable } from "@noriginmedia/norigin-spatial-navigation";
import { useCallback, useContext, useEffect, useRef, useState } from "react";
import { api } from "../api/client";
import type { MediaItem, Section } from "../api/types";
import { Grid, gridCardKey } from "../components/Grid";
import { Backdrop } from "../components/Backdrop";
import { MainNav, MenuContext, menuItemKey } from "../components/MainNav";
import { useCopy } from "../copy";
import { useBackToMenu, useInitialFocus } from "../nav/focus";
import { routeFor, useNav } from "../nav/router";

const PAGE = 96;
const COLUMNS = 8;

/** A whole library as a poster grid, loaded a page at a time as focus nears the end. */
export function Library({ sectionId, title, sections }: { sectionId: string; title: string; sections: Section[] }) {
  const nav = useNav();
  const copy = useCopy();
  const [items, setItems] = useState<MediaItem[]>([]);
  const [total, setTotal] = useState<number | null>(null);
  const [failed, setFailed] = useState(false);
  const [focused, setFocused] = useState<MediaItem | undefined>();
  const loading = useRef(false);
  const want = (nav.top.memo?.loaded as number | undefined) ?? PAGE;
  const { ref, focusKey } = useFocusable<HTMLDivElement>({ focusKey: `library:${sectionId}`, trackChildren: true });

  const load = useCallback(async (upTo: number) => {
    if (loading.current) return;
    loading.current = true;
    try {
      let have = items.length;
      const acc = [...items];
      while (have < upTo) {
        const page = await api.sectionItems(sectionId, have, PAGE);
        acc.push(...page.items);
        setTotal(page.total);
        have += PAGE;
        if (!page.items.length || acc.length >= page.total) break;
      }
      setItems(acc);
    } catch {
      setFailed(true);
    } finally {
      loading.current = false;
    }
  }, [items, sectionId]);

  useEffect(() => {
    load(want);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [sectionId]);

  useInitialFocus(items.length > 0, gridCardKey(`lib-${sectionId}`, 0));
  // Back: to the first poster (top of the grid), then up to this library in the menu, then Home.
  const menu = useContext(MenuContext);
  useBackToMenu((key) => (key.startsWith(`lib-${sectionId}:`) ? gridCardKey(`lib-${sectionId}`, 0) : null),
    menuItemKey(menu, `lib-${sectionId}`));

  const onFocusIndex = (i: number) => {
    setFocused(items[i]);
    if (total !== null && items.length < total && i >= items.length - COLUMNS * 2) {
      nav.remember({ loaded: items.length + PAGE });
      load(items.length + PAGE);
    }
  };

  return (
    <FocusContext.Provider value={focusKey}>
      <div className="library">
        <Backdrop url={focused?.backdrop} dim />
        <MainNav sections={sections} current={`lib-${sectionId}`} />
        <div ref={ref} className="library-scroll">
          <header className="library-head">
            <h1>{title}</h1>
            {total !== null && <span className="muted">{total.toLocaleString()} titles</span>}
          </header>
          {failed && <p className="row-empty">{copy("error")}</p>}
          {total === 0 && <p className="row-empty">{copy("emptyLibrary")}</p>}
          {total === null && !failed && <p className="row-empty">{copy("loading")}</p>}
          <Grid gridKey={`lib-${sectionId}`} items={items} columns={COLUMNS} onPress={(it) => nav.push(routeFor(it))}
            onFocusIndex={onFocusIndex} />
        </div>
      </div>
    </FocusContext.Provider>
  );
}
