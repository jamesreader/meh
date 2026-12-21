// Button icons: 24×24 line art in currentColor, so they follow the button's focus colors.
// SVG rather than Unicode glyphs, which depend on whatever fonts the TV box has.
const PATHS = {
  play: <path d="M8 5.5v13l10.5-6.5z" fill="currentColor" stroke="none" />,
  pause: <path d="M7 5h3.5v14H7zM13.5 5H17v14h-3.5z" fill="currentColor" stroke="none" />,
  stop: <rect x="6" y="6" width="12" height="12" rx="1.5" fill="currentColor" stroke="none" />,
  restart: <><path d="M4.5 12a7.5 7.5 0 1 0 2.2-5.3" /><path d="M4.5 3.5v4h4" /></>,
  back30: <><path d="M5 12a7 7 0 1 0 2-4.9" /><path d="M5 3.5V7h3.5" /><text x="12" y="15.3" fontSize="7.5" fontWeight="700" textAnchor="middle" fill="currentColor" stroke="none">30</text></>,
  fwd30: <><path d="M19 12a7 7 0 1 1-2-4.9" /><path d="M19 3.5V7h-3.5" /><text x="12" y="15.3" fontSize="7.5" fontWeight="700" textAnchor="middle" fill="currentColor" stroke="none">30</text></>,
  check: <path d="M5 12.5l4.5 4.5L19 7.5" />,
  unwatched: <circle cx="12" cy="12" r="7" />,
  seasons: <><rect x="4" y="5" width="16" height="4" rx="1" /><rect x="4" y="11" width="16" height="4" rx="1" /><path d="M6 19h12" /></>,
  season: <><path d="M5 6h14M5 12h14M5 18h9" /></>,
  show: <><rect x="3.5" y="5" width="17" height="11.5" rx="1.5" /><path d="M8.5 20h7M12 16.5V20" /></>,
  video: <><rect x="3.5" y="5" width="17" height="14" rx="1.5" /><path d="M10.5 9.5v5l4-2.5z" fill="currentColor" /></>,
  audio: <><path d="M4.5 9.5h3l4-3.5v12l-4-3.5h-3z" /><path d="M15 9a4.5 4.5 0 0 1 0 6M17.5 6.5a8 8 0 0 1 0 11" /></>,
  subtitles: <><rect x="3.5" y="5.5" width="17" height="13" rx="2" /><path d="M7 11.5h4M13 11.5h4M7 14.5h7M16 14.5h1" /></>,
  remote: <><rect x="8" y="2.5" width="8" height="19" rx="3" /><circle cx="12" cy="8" r="1.6" /><path d="M10.5 13h3M10.5 16h3" /></>,
  close: <path d="M6.5 6.5l11 11M17.5 6.5l-11 11" />,
  home: <><path d="M4 11l8-6.5 8 6.5" /><path d="M6.5 9.5V19h11V9.5" /><path d="M10.5 19v-5h3v5" /></>,
  power: <><path d="M12 3.5v8" /><path d="M7.2 6.3a7.5 7.5 0 1 0 9.6 0" /></>,
  franchise: <><rect x="8" y="3.5" width="12.5" height="13" rx="1.5" /><path d="M5.5 6.5v12a1 1 0 0 0 1 1H17" /><path d="M12.5 7.5v5l4-2.5z" fill="currentColor" /></>,
  gamepad: <><path d="M7.2 7.5h9.6a4.2 4.2 0 0 1 4.1 4.9l-.6 3.6a2.4 2.4 0 0 1-4.2 1.1l-1.7-2.1H9.6l-1.7 2.1a2.4 2.4 0 0 1-4.2-1.1l-.6-3.6a4.2 4.2 0 0 1 4.1-4.9z" /><path d="M8 10v3.4M6.3 11.7h3.4" /><circle cx="15.6" cy="10.8" r=".9" fill="currentColor" /><circle cx="17.4" cy="12.8" r=".9" fill="currentColor" /></>,
  film: <><rect x="4" y="4" width="16" height="16" rx="1.5" /><path d="M8 4v16M16 4v16M4 8h4M4 12h4M4 16h4M16 8h4M16 12h4M16 16h4" /></>,
  gear: <><circle cx="12" cy="12" r="3" /><path d="M12 3.5v2.2M12 18.3v2.2M3.5 12h2.2M18.3 12h2.2M6 6l1.6 1.6M16.4 16.4L18 18M6 18l1.6-1.6M16.4 7.6L18 6" /></>,
  menu: <><rect x="3.5" y="4.5" width="5" height="15" rx="1" /><path d="M11.5 8h9M11.5 12h9M11.5 16h6" /></>,
  tabs: <><rect x="3.5" y="4.5" width="17" height="4" rx="1" /><path d="M5 13h14M5 17h10" /></>,
  on: <><rect x="2.5" y="7" width="19" height="10" rx="5" /><circle cx="16.5" cy="12" r="3" fill="currentColor" /></>,
  off: <><rect x="2.5" y="7" width="19" height="10" rx="5" /><circle cx="7.5" cy="12" r="3" /></>,
  sort: <><path d="M7 4.5v15M3.5 16l3.5 3.5 3.5-3.5" /><path d="M13 7h7.5M13 12h5.5M13 17h3.5" /></>,
  group: <><rect x="3.5" y="4.5" width="17" height="4.5" rx="1" /><rect x="3.5" y="11" width="7.5" height="8.5" rx="1" /><rect x="13" y="11" width="7.5" height="8.5" rx="1" /></>,
  backspace: <><path d="M9 5.5h10.5a1 1 0 0 1 1 1v11a1 1 0 0 1-1 1H9L3.5 12z" /><path d="M11.5 9.5l5 5M16.5 9.5l-5 5" /></>,
  previous: <><path d="M18 6l-8.5 6 8.5 6z" fill="currentColor" /><path d="M6.5 6v12" strokeWidth="2.4" /></>,
  next: <><path d="M6 6l8.5 6L6 18z" fill="currentColor" /><path d="M17.5 6v12" strokeWidth="2.4" /></>,
  skip: <><path d="M5 6l7 6-7 6z" fill="currentColor" /><path d="M12 6l7 6-7 6z" fill="currentColor" /></>,
  more: <><circle cx="5.5" cy="12" r="1.4" fill="currentColor" /><circle cx="12" cy="12" r="1.4" fill="currentColor" /><circle cx="18.5" cy="12" r="1.4" fill="currentColor" /></>,
  image: <><rect x="3.5" y="4.5" width="17" height="15" rx="1.5" /><circle cx="9" cy="9.5" r="1.6" /><path d="M4 17l5-5 4 4 2.5-2.5L20 18" /></>,
  match: <><circle cx="10.5" cy="10.5" r="6" /><path d="M15 15l5 5" /><path d="M8 10.5l2 2 3.5-3.5" /></>,
  search: <><circle cx="10.5" cy="10.5" r="6" /><path d="M15 15l5 5" /></>,
  who: <><circle cx="12" cy="8" r="3.5" /><path d="M5 20c0-3.9 3.1-7 7-7s7 3.1 7 7" /></>,
  upgrade: <><path d="M12 20V8.5M7 13l5-5 5 5" /><path d="M5.5 4h13" /></>,
  send: <><path d="M20.5 3.5 10.5 13.5" /><path d="M20.5 3.5 14.5 20.5l-4-7-7-4z" /></>,
  download: <><path d="M12 4v11M7.5 10.5 12 15l4.5-4.5" /><path d="M5 19.5h14" /></>,
  clock: <><circle cx="12" cy="12" r="8" /><path d="M12 7.5V12l3 2" /></>,
  youtube: <><rect x="3" y="6" width="18" height="12" rx="3.5" /><path d="m10.5 9.5 4 2.5-4 2.5z" /></>,
  star: <path d="M12 3.8l2.5 5.2 5.7.8-4.1 4 1 5.6L12 16.7l-5.1 2.7 1-5.6-4.1-4 5.7-.8z" />,
  starred: <path d="M12 3.8l2.5 5.2 5.7.8-4.1 4 1 5.6L12 16.7l-5.1 2.7 1-5.6-4.1-4 5.7-.8z" fill="currentColor" />,
  like: <><path d="M7.5 10.5v9h-3v-9zM7.5 10.5l3.6-6.3c1.2 0 2.1 1 1.9 2.2l-.6 3.4h5.1a2 2 0 0 1 2 2.4l-1.2 5.6a2 2 0 0 1-2 1.7H7.5" /></>,
  dim: <><circle cx="12" cy="12" r="4" /><path d="M12 2.5v2M12 19.5v2M2.5 12h2M19.5 12h2M5.3 5.3l1.4 1.4M17.3 17.3l1.4 1.4M5.3 18.7l1.4-1.4M17.3 6.7l1.4-1.4" /></>,
  mic: <><rect x="9" y="3.5" width="6" height="11" rx="3" /><path d="M6 11.5a6 6 0 0 0 12 0M12 17.5V21" /></>,
} as const;

export type IconName = keyof typeof PATHS;

export function Icon({ name, className }: { name: IconName; className?: string }) {
  return (
    <svg className={className} viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2"
      strokeLinecap="round" strokeLinejoin="round" aria-hidden="true" focusable="false">
      {PATHS[name]}
    </svg>
  );
}
