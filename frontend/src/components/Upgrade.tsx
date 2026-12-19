import { useEffect, useRef, useState } from "react";
import { ApiError, api } from "../api/client";
import type { CopyQuality, TitleDetail } from "../api/types";
import { useCopy } from "../copy";
import { Button } from "./Button";

/** "Telesync copy", "Pre-release copy", "SD copy · 480p": what's wrong with the copy Plex has. */
export const copyNote = (q: CopyQuality) =>
  q.kind === "cinema" ? `${q.label} copy` : q.label === "SD" ? "SD copy" : `SD copy · ${q.label}`;

/**
 * Upgrade, on the title page and in the player: Radarr looks for a better copy of a cam, a
 * telesync, an SD file, and replaces this one when it lands (mid-movie too: playback.py). While
 * one is on its way the button shows its progress, looked up every 10 s; `onChange` gets the
 * fresh title (the note goes once the better copy is in).
 */
export function UpgradeButton({ id, detail, focusKey, toast, onChange }: {
  id: string;
  detail: Pick<TitleDetail, "key" | "quality">;
  focusKey: string;
  toast: (m: string) => void;
  onChange?: (d: TitleDetail) => void;
}) {
  const copy = useCopy();
  const [q, setQ] = useState(detail.quality ?? null);
  const [asked, setAsked] = useState(false);
  useEffect(() => setQ(detail.quality ?? null), [detail.quality]);
  const changed = useRef(onChange);
  changed.current = onChange;
  const watching = asked || q?.downloading != null;
  useEffect(() => {
    if (!watching) return;
    const t = window.setInterval(() => api.item(id, true).then((x) => {
      setQ(x.quality ?? null);
      if (!x.quality) setAsked(false);
      changed.current?.(x);
    }, () => undefined), 10_000);
    return () => window.clearInterval(t);
  }, [id, watching]);

  if (!q?.upgrade || !detail.key) return null;
  const press = async () => {
    try {
      await api.upgrade(detail.key!);
      setAsked(true);
      toast(copy("upgradeAsked"));
    } catch (e) {
      toast(e instanceof ApiError && e.detail ? e.detail : copy("error"));
    }
  };
  return (
    <Button focusKey={focusKey} icon="upgrade" onPress={() => void press()}>
      {q.downloading != null ? `Better copy · ${Math.round(q.downloading * 100)}%` : asked ? "Looking for a better copy" : "Upgrade"}
    </Button>
  );
}
