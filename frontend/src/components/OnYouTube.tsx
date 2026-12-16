import { useEffect, useState } from "react";
import { api } from "../api/client";
import type { MediaItem } from "../api/types";
import { openItem, useNav } from "../nav/router";
import { Row } from "./Row";

type Query = { title: string; year?: number | null; kind: "movie" | "show" } | { person: string } | { search: string };

/**
 * An "On YouTube" row: trailers and reviews on a title page, interviews on a person page, matches
 * in Search. Asked for a moment after the page settles, so it never holds the page up; no row at
 * all when YouTube has nothing (or doesn't answer).
 */
export function OnYouTube({ rowKey, query, title = "On YouTube" }: { rowKey: string; query: Query; title?: string }) {
  const nav = useNav();
  const [items, setItems] = useState<MediaItem[]>([]);
  const q = JSON.stringify(query);
  useEffect(() => {
    let live = true;
    setItems([]);
    const t = window.setTimeout(() => {
      const r = "person" in query ? api.youtubePerson(query.person)
        : "search" in query ? api.youtubeSearch(query.search)
        : api.youtubeAbout(query.title, query.year, query.kind);
      r.then((x) => live && setItems(x.items), () => undefined);
    }, "search" in query ? 600 : 300);
    return () => {
      live = false;
      window.clearTimeout(t);
    };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [q]);
  if (!items.length) return null;
  return <Row rowKey={rowKey} title={title} items={items} variant="landscape" onPress={(it) => openItem(nav, it)} />;
}
