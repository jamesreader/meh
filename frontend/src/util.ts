export function duration(ms: number): string {
  const m = Math.round(ms / 60_000);
  if (m < 1) return "under a minute";
  return m >= 60 ? `${Math.floor(m / 60)} h ${m % 60} min` : `${m} min`;
}

export function clock(ms: number): string {
  const s = Math.max(0, Math.floor(ms / 1000));
  const h = Math.floor(s / 3600);
  const mm = String(Math.floor((s % 3600) / 60)).padStart(h ? 2 : 1, "0");
  const ss = String(s % 60).padStart(2, "0");
  return h ? `${h}:${mm}:${ss}` : `${mm}:${ss}`;
}

/** How long ago a YouTube video was posted, from its Unix time: "today", "3 days ago", "6 years ago". */
export function ago(ts: number | null | undefined, now = Date.now()): string | null {
  if (!ts) return null;
  const days = (now / 1000 - ts) / 86400;
  for (const [size, unit] of [[365, "year"], [30, "month"], [7, "week"], [1, "day"]] as const) {
    if (days >= size) {
      const n = Math.floor(days / size);
      return `${n} ${unit}${n > 1 ? "s" : ""} ago`;
    }
  }
  return "today";
}

export function channels(n: number | null | undefined): string {
  if (!n) return "";
  return n === 6 ? "5.1" : n === 8 ? "7.1" : n === 2 ? "Stereo" : n === 1 ? "Mono" : `${n} ch`;
}
