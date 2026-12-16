import type { MediaItem } from "../api/types";
import { duration } from "../util";

/** The big top area on Home: follows whatever card has focus. */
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
          {item.content_rating && <span className="pill">{item.content_rating}</span>}
          {item.duration_ms > 0 && (
            <span>{item.progress > 0 ? `${duration(left)} left` : duration(item.duration_ms)}</span>
          )}
        </div>
        <p>{item.summary}</p>
      </div>
    </header>
  );
}
