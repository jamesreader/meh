import { FocusContext, setFocus, useFocusable } from "@noriginmedia/norigin-spatial-navigation";
import { useCallback, useContext, useEffect, useRef, useState } from "react";
import { api, useDataVersion } from "../api/client";
import type { GroupAttr, GroupValue, Letter, LibraryView, MediaItem, Section, SortOption } from "../api/types";
import { Backdrop } from "../components/Backdrop";
import { Button } from "../components/Button";
import { Grid, gridCardKey } from "../components/Grid";
import { JumpBar, letterOf } from "../components/JumpBar";
import { MainNav, MenuContext, menuItemKey, useReselect } from "../components/MainNav";
import { Picker, type PickerOption } from "../components/Picker";
import { Row, cardKey } from "../components/Row";
import { useCopy } from "../copy";
import { useBackToMenu, useInitialFocus } from "../nav/focus";
import { routeFor, useNav } from "../nav/router";
import { Slide } from "../components/Slide";
import { slideTo } from "../nav/slide";

const PAGE = 96;
const JUMP_CHUNK = 192; // the daemon serves up to 200 a page; a jump fetches its gap in parallel chunks
const COLUMNS = 8;
const GROUP_ROW = 40;
const ROWS_AHEAD = 4; // grouped view: rows load this far below the one in focus (and the first few at once)

const DEFAULT_VIEW: LibraryView = { sort: "titleSort", desc: false, unwatched: false, group: null };

/** Each library remembers how it was last shown (sort, Unwatched, grouping), like Plex. */
function useLibraryView(sectionId: string): [LibraryView, (v: LibraryView) => void] {
  const storeKey = `meh.library.${sectionId}`;
  const [view, setView] = useState<LibraryView>(() => {
    try {
      return { ...DEFAULT_VIEW, ...JSON.parse(localStorage.getItem(storeKey) ?? "{}") };
    } catch {
      return DEFAULT_VIEW;
    }
  });
  const save = useCallback((v: LibraryView) => {
    setView(v);
    try {
      localStorage.setItem(storeKey, JSON.stringify(v));
    } catch { /* private mode: just this visit */ }
  }, [storeKey]);
  return [view, save];
}

const GROUPS: Record<"movie" | "show", { attr: GroupAttr; label: string; plural: string }[]> = {
  movie: [
    // not rows: one poster per film series Plex has two or more of (Radarr's TMDB collections)
    { attr: "franchise", label: "Franchise", plural: "franchises" },
    { attr: "genre", label: "Genre", plural: "genres" }, { attr: "decade", label: "Decade", plural: "decades" },
    { attr: "contentRating", label: "Content rating", plural: "content ratings" },
    { attr: "resolution", label: "Resolution", plural: "resolutions" },
  ],
  show: [
    { attr: "genre", label: "Genre", plural: "genres" }, { attr: "decade", label: "Decade", plural: "decades" },
    { attr: "network", label: "Network", plural: "networks" },
    { attr: "contentRating", label: "Content rating", plural: "content ratings" },
  ],
};

const DATE_SORTS = new Set(["addedAt", "originallyAvailableAt", "lastViewedAt", "episode.addedAt"]);
/** Which way a sort starts: A to Z for titles, newest or highest first for everything else (Plex's defaults). */
const startsDescending = (sort: string) => sort !== "titleSort";
function direction(sort: string, desc: boolean): string {
  if (sort === "titleSort") return desc ? "Z to A" : "A to Z";
  if (DATE_SORTS.has(sort)) return desc ? "newest first" : "oldest first";
  return desc ? "highest first" : "lowest first";
}

/** A whole library: a poster grid with Plex's sort, Unwatched filter and A-Z bar, or rows by group. */
export function Library({ sectionId, title, kind, sections }: {
  sectionId: string;
  title: string;
  kind?: "movie" | "show";
  sections: Section[];
}) {
  const nav = useNav();
  const copy = useCopy();
  const menu = useContext(MenuContext);
  const [view, setView] = useLibraryView(sectionId);
  const [sorts, setSorts] = useState<SortOption[]>([{ key: "titleSort", title: "Title" }]);
  const [picker, setPicker] = useState<"sort" | "group" | null>(null);
  const [focused, setFocused] = useState<MediaItem | undefined>();
  const type = kind ?? sections.find((s) => s.id === sectionId)?.type ?? "movie";
  const groupChoices = GROUPS[type];
  const gridKey = `lib-${sectionId}`;
  // Grouped by franchise is still a poster grid (of the series); every other grouping is rows
  const series = view.group === "franchise";
  const rows = view.group !== null && !series;
  const { ref, focusKey } = useFocusable<HTMLDivElement>({ focusKey: `library:${sectionId}`, trackChildren: true });

  useEffect(() => {
    api.sectionSorts(sectionId).then((r) => r.sorts.length && setSorts(r.sorts), () => undefined);
  }, [sectionId]);

  // ---- the grid (no grouping) ------------------------------------------------------------------
  const [items, setItems] = useState<MediaItem[]>([]);
  const [total, setTotal] = useState<number | null>(null);
  const [failed, setFailed] = useState(false);
  const itemsRef = useRef<MediaItem[]>([]);
  const totalRef = useRef<number | null>(null);
  const generation = useRef(0); // bumped when the view changes: late pages for the old view are dropped
  const busy = useRef<Promise<void> | null>(null);
  const viewRef = useRef(view);
  viewRef.current = view;

  /** Make sure titles [0, upTo) are loaded: one request per chunk, in parallel. */
  const loadTo = useCallback(async (upTo: number, chunk = PAGE): Promise<void> => {
    const gen = generation.current;
    while (busy.current) await busy.current;
    if (gen !== generation.current) return;
    const have = itemsRef.current.length;
    const want = totalRef.current === null ? upTo : Math.min(upTo, totalRef.current);
    if (have >= want && totalRef.current !== null) return;
    const run = (async () => {
      const starts: number[] = [];
      for (let s = have; s < Math.max(want, have + 1); s += chunk) starts.push(s);
      try {
        const v = viewRef.current;
        const pages = await Promise.all(starts.map((s) =>
          api.sectionItems(sectionId, s, chunk, { sort: v.sort, desc: v.desc, unwatched: v.unwatched })));
        if (gen !== generation.current) return;
        const acc = [...itemsRef.current];
        for (const p of pages) acc.push(...p.items);
        itemsRef.current = acc;
        totalRef.current = pages[pages.length - 1]?.total ?? acc.length;
        setItems(acc);
        setTotal(totalRef.current);
      } catch {
        if (gen === generation.current) setFailed(true);
      }
    })();
    busy.current = run;
    await run;
    busy.current = null;
  }, [sectionId]);

  const remembered = (nav.top.memo?.loaded as number | undefined) ?? PAGE;
  const viewKey = `${view.sort}|${view.desc}|${view.unwatched}|${view.group}`;
  const firstView = useRef(true);
  useEffect(() => {
    generation.current++;
    itemsRef.current = [];
    totalRef.current = null;
    setItems([]);
    setTotal(null);
    setFailed(false);
    if (series) {
      const gen = generation.current;
      api.franchises().then((r) => {
        if (gen !== generation.current) return;
        itemsRef.current = r.items;
        totalRef.current = r.items.length;
        setItems(r.items);
        setTotal(r.items.length);
      }, () => gen === generation.current && setFailed(true));
    } else if (!view.group) loadTo(firstView.current ? remembered : PAGE);
    if (!firstView.current) nav.remember({ loaded: PAGE });
    firstView.current = false;
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [viewKey, sectionId]);

  const onFocusIndex = (i: number) => {
    setFocused(itemsRef.current[i]);
    const t = totalRef.current;
    if (t !== null && itemsRef.current.length < t && i >= itemsRef.current.length - COLUMNS * 2) {
      nav.remember({ loaded: itemsRef.current.length + PAGE });
      loadTo(itemsRef.current.length + PAGE);
    }
  };

  // ---- the A-Z bar (title order, no grouping) --------------------------------------------------
  const [letters, setLetters] = useState<Letter[]>([]);
  const showJump = view.sort === "titleSort" && !view.group;
  useEffect(() => {
    setLetters([]);
    if (showJump) api.sectionLetters(sectionId, view.unwatched).then((r) => setLetters(r.letters), () => undefined);
  }, [sectionId, showJump, view.unwatched]);

  const jump = async (offset: number) => {
    await loadTo(offset + COLUMNS * 4, JUMP_CHUNK);
    nav.remember({ loaded: itemsRef.current.length });
    setFocus(gridCardKey(gridKey, Math.min(offset, itemsRef.current.length - 1)));
  };

  // ---- grouped rows ----------------------------------------------------------------------------
  const [groups, setGroups] = useState<GroupValue[] | null>(null);
  const firsts = useRef(new Map<string, string>()); // row key -> its first card's focus key, for Back
  const [firstRow, setFirstRow] = useState<string | null>(null);
  const [rowsLoaded, setRowsLoaded] = useState(ROWS_AHEAD + 2);
  useEffect(() => {
    setGroups(null);
    firsts.current.clear();
    setFirstRow(null);
    setRowsLoaded(ROWS_AHEAD + 2);
    if (rows) api.sectionGroups(sectionId, view.group!).then((r) => setGroups(r.groups), () => setFailed(true));
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [sectionId, view.group]);
  const onRowLoaded = useCallback((rowKey: string, rowItems: MediaItem[]) => {
    if (!rowItems.length) return;
    firsts.current.set(rowKey, cardKey(rowKey, rowItems[0]));
    setFirstRow((f) => f ?? cardKey(rowKey, rowItems[0]));
  }, []);

  // ---- focus and Back --------------------------------------------------------------------------
  useInitialFocus(rows ? firstRow !== null : items.length > 0,
    () => (rows ? firstRow ?? "lib-sort" : gridCardKey(gridKey, 0)));
  const toTop = () => ref.current && slideTo(ref.current, 0);
  useBackToMenu((key) => {
    if (key.startsWith(`${gridKey}:`)) return gridCardKey(gridKey, 0);
    for (const [rowKey, first] of firsts.current) if (key.startsWith(`${rowKey}:`)) return first;
    return null;
  }, menuItemKey(menu, gridKey), () => !rows && toTop());

  // OK on this library's own menu item: back to the top, smoothly; focus stays on the menu, and
  // Down from it lands on the first poster (James), not wherever the grid was left.
  useReselect(gridKey, () => {
    const back = menuItemKey(menu, gridKey);
    const first = rows ? firstRow : gridCardKey(gridKey, 0);
    if (first) {
      setFocus(first); // the grid (or rows) now remembers the first title
      setFocus(back);
    }
    toTop();
  });

  // ---- the controls ----------------------------------------------------------------------------
  const sortTitle = sorts.find((s) => s.key === view.sort)?.title ?? "Title";
  const groupLabel = groupChoices.find((g) => g.attr === view.group)?.label ?? "None";
  const change = (patch: Partial<LibraryView>) => setView({ ...view, ...patch });
  const closePicker = (back: string) => {
    setPicker(null);
    setTimeout(() => setFocus(back), 0);
  };

  let sheet = null;
  if (picker === "sort") {
    const options: PickerOption[] = sorts.map((s, i) => ({
      id: i, label: s.title, selected: s.key === view.sort,
      detail: s.key === view.sort ? `${direction(s.key, view.desc)} · OK to flip` : undefined,
    }));
    sheet = (
      <Picker title="Sort by" options={options} onClose={() => closePicker("lib-sort")} onPick={(o) => {
        const s = sorts[o.id as number];
        change(s.key === view.sort ? { desc: !view.desc } : { sort: s.key, desc: startsDescending(s.key) });
        closePicker("lib-sort");
      }} />
    );
  } else if (picker === "group") {
    const options: PickerOption[] = [{ id: -1, label: "None", selected: !view.group },
      ...groupChoices.map((g, i) => ({ id: i, label: g.label, selected: g.attr === view.group }))];
    sheet = (
      <Picker title="Group by" options={options} onClose={() => closePicker("lib-group")} onPick={(o) => {
        change({ group: o.id === -1 ? null : groupChoices[o.id as number].attr });
        closePicker("lib-group");
      }} />
    );
  }

  const count = rows ? groups?.length : total;
  return (
    <FocusContext.Provider value={focusKey}>
      <div className={`library${showJump && letters.length > 1 ? " has-jumpbar" : ""}`}>
        <Backdrop url={focused?.backdrop} dim />
        {/* Down from any tab: Sort/Group first (James), then the titles */}
        <MainNav sections={sections} current={gridKey} rightOf="lib-controls" below="lib-controls" />
        <Slide ref={ref} className="library-scroll" axis="y">
          <header className="library-head">
            <h1>{title}</h1>
            {count != null && (
              <span className="muted">
                {view.group ? `${count} ${groupChoices.find((g) => g.attr === view.group)?.plural ?? "groups"}` : `${count.toLocaleString()} ${view.unwatched ? "unwatched" : "titles"}`}
              </span>
            )}
            <Controls>
              {/* the series view is A to Z, every series: Sort and Unwatched don't apply */}
              {!series && (
                <Button focusKey="lib-sort" icon="sort" onPress={() => setPicker("sort")}>
                  {`${sortTitle}, ${direction(view.sort, view.desc)}`}
                </Button>
              )}
              <Button focusKey="lib-group" icon="group" onPress={() => setPicker("group")}>
                {view.group ? `By ${groupLabel.toLowerCase()}` : "No grouping"}
              </Button>
              {!series && (
                <Button focusKey="lib-unwatched" icon={view.unwatched ? "unwatched" : "check"}
                  onPress={() => change({ unwatched: !view.unwatched })}>
                  {view.unwatched ? "Unwatched only" : "All titles"}
                </Button>
              )}
              {/* this library's own Search (2026-12-19) */}
              <Button focusKey="lib-search" icon="search"
                onPress={() => nav.push({ name: "search", scope: { kind: "section", id: sectionId, title, type } })}>
                {`Search ${title}`}
              </Button>
            </Controls>
          </header>
          {failed && <p className="row-empty">{copy("error")}</p>}
          {!rows && total === 0 && <p className="row-empty">{series ? "No film series with two or more films here yet." : copy("emptyLibrary")}</p>}
          {!failed && (rows ? groups === null : total === null) && <p className="row-empty">{copy("loading")}</p>}
          {!rows && (
            <Grid gridKey={gridKey} items={items} columns={COLUMNS} onPress={(it) => nav.push(routeFor(it))}
              onFocusIndex={onFocusIndex} />
          )}
          {rows && groups?.length === 0 && <p className="row-empty">{copy("emptyLibrary")}</p>}
          {rows && groups?.map((g, i) => (
            <GroupRow key={`${view.group}:${g.id}`} sectionId={sectionId} attr={view.group!} group={g} view={view}
              load={i < rowsLoaded} onPress={(it) => nav.push(routeFor(it))} onLoaded={onRowLoaded}
              onFocusItem={(it) => {
                setFocused(it);
                setRowsLoaded((n) => Math.max(n, i + 1 + ROWS_AHEAD));
              }} />
          ))}
        </Slide>
        {showJump && (
          <JumpBar letters={letters} desc={view.desc} current={letterOf(focused?.title)} onJump={jump} />
        )}
        {sheet}
      </div>
    </FocusContext.Provider>
  );
}

/** Sort, grouping and Unwatched, top right. Up from the grid lands on Sort, wherever focus was. */
function Controls({ children }: { children: React.ReactNode }) {
  const { ref, focusKey } = useFocusable<HTMLDivElement>({
    focusKey: "lib-controls", trackChildren: true, preferredChildFocusKey: "lib-sort",
  });
  return (
    <FocusContext.Provider value={focusKey}>
      <div ref={ref} className="library-controls">{children}</div>
    </FocusContext.Provider>
  );
}

/** One group (a genre, a decade...) as a row; it loads once `load` says it's near focus. */
function GroupRow({ sectionId, attr, group, view, load, onPress, onFocusItem, onLoaded }: {
  sectionId: string;
  attr: GroupAttr;
  group: GroupValue;
  view: LibraryView;
  load: boolean;
  onPress: (item: MediaItem) => void;
  onFocusItem: (item: MediaItem) => void;
  onLoaded: (rowKey: string, items: MediaItem[]) => void;
}) {
  const rowKey = `grp-${attr}-${group.id}`;
  const [items, setItems] = useState<MediaItem[] | null>(null);
  const [total, setTotal] = useState<number | null>(null);
  const version = useDataVersion();
  useEffect(() => {
    if (!load) return;
    let live = true;
    api.sectionItems(sectionId, 0, GROUP_ROW, { sort: view.sort, desc: view.desc, unwatched: view.unwatched },
      { attr, value: group.id }).then((p) => {
      if (!live) return;
      setItems(p.items);
      setTotal(p.total);
      onLoaded(rowKey, p.items);
    }, () => live && setItems([]));
    return () => { live = false; };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [load, sectionId, attr, group.id, view.sort, view.desc, view.unwatched, version]);

  const heading = total !== null && total > GROUP_ROW ? `${group.title} · ${total.toLocaleString()}` : group.title;
  return (
    <div className="group-row">
      {items === null ? (
        <section className="row"><h2>{group.title}</h2><div className="row-track row-placeholder" /></section>
      ) : (
        <Row rowKey={rowKey} title={heading} items={items} onPress={onPress} onFocusItem={onFocusItem} variant="poster" />
      )}
    </div>
  );
}
