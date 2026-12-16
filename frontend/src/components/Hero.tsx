import type { MediaItem } from "../api/types";

function minutes(ms: number): string {
  const m = Math.round(ms / 60_000);
  return m >= 60 ? `${Math.floor(m / 60)} h ${m % 60} min` : `${m} min`;
}

/** The big top area: follows whatever card has focus. */
export function Hero({ item }: { item: MediaItem | undefined }) {
  if (!item) return <header className="hero" />;
  const left = item.duration_ms - item.view_offset_ms;
  return (
    <header className="hero">
      {item.backdrop && (
        <div key={item.id} className="hero-backdrop" style={{ backgroundImage: `url("${item.backdrop}")` }} />
      )}
      <div className="hero-text">
        <h1>{item.title}</h1>
        <div className="hero-meta">
          {item.subtitle && <span>{item.subtitle}</span>}
          {item.duration_ms > 0 && (
            <span>{item.progress > 0 ? `${minutes(left)} left` : minutes(item.duration_ms)}</span>
          )}
        </div>
        <p>{item.summary}</p>
      </div>
    </header>
  );
}
