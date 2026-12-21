import { createContext, useContext } from "react";

/**
 * Microcopy. Every joke has a plain twin: Settings → Taglines off swaps the whole app to the
 * plain column, not just the splash screen. Primary actions ("Play", "Resume") never live here:
 * they're plain everywhere, because at ten feet a joke must never cost a decision.
 */
export const COPY = {
  loading: ["Loading… no rush.", "Loading…"],
  emptyRow: ["Nothing here. Much like our ambition.", "Nothing here."],
  emptyLibrary: ["This library is empty. Bold choice.", "This library is empty."],
  emptyHome: ["Nothing to show yet. Plex is thinking about it.", "Nothing to show yet."],
  error: ["Something broke. We're as surprised as you are. We're not.", "Something went wrong."],
  daemonDown: ["Can't reach mehd. Trying again, eventually.", "Can't reach mehd. Retrying…"],
  playFailed: ["That didn't play. We'd apologize, but…", "That didn't play."],
  playerMissing: ["The player isn't installed. It's fine. It's not fine.", "The player isn't available."],
  personEmpty: ["Nothing of theirs in your library. Their loss.", "Nothing of theirs in your library."],
  noBio: ["Plex doesn't know much about them. Neither do we.", "No biography available."],
  ended: ["Finished. Now what?", "Finished."],
  watchedMarked: ["Marked as watched. We believe you.", "Marked as watched."],
  unwatchedMarked: ["Marked as unwatched. Fresh start.", "Marked as unwatched."],
  posterSet: ["New poster. Same movie.", "New poster set."],
  backgroundSet: ["New background. Same movie.", "New background set."],
  noArtwork: ["Plex has nothing else to offer here. Neither do we.", "Plex has no other choices for this."],
  noMatches: ["Plex found nothing. Try fewer words.", "No matches. Try a different title."],
  switchUnset: ["Not set. Pick one, or don't.", "Not set"],
  credit: ["A SofaWare production. Enterprise-grade laziness.", "A SofaWare production."],
  itsHere: ["It's here. You seemed interested at the time.", "It's here."],
  neverHeard: ["Never heard of it.", "Nothing found."],
  notHereYet: ["Not here yet. Want us to Get It?", "Not in your library. Get it?"],
  acquiringSlow: ["Acquiring… eventually.", "Downloading…"],
  waitingToExist: ["Waiting for it to exist.", "Not released yet."],
  searchingForIt: ["Looking for a copy. Patience is a virtue, apparently.", "Searching for a release."],
  almost: ["Almost… Plex is looking at it.", "Downloaded. Plex is adding it."],
  gettingIt: ["On it. Eventually.", "Added. Searching now."],
  tryingAnother: ["That one's gone. Looking for a better idea.", "Removed. Searching for another copy."],
  undone: ["Never mind, then.", "Cancelled."],
  upgradeAsked: ["Looking for a better copy. This one stays until it shows up.", "Searching for a better copy."],
  noReclinarr: ["Radarr and Sonarr aren't set up here. Getting things is someone else's problem.", "Radarr and Sonarr aren't set up."],
} as const satisfies Record<string, readonly [string, string]>;

export type CopyKey = keyof typeof COPY;

export const TAGLINES = [
  "It's fine.",
  "Aggressively adequate.",
  "Exceeding reasonable indifference.",
  "Painstakingly engineered to meet expectations.",
  "Probably the last media app you'll install. Or whatever.",
  "An unreasonable amount of effort went into this.",
];

/** What the splash and About show when taglines are off. */
export const PLAIN_TAGLINE = "Media Entertainment Hub";

export function pickTagline(seed = Date.now()): string {
  return TAGLINES[Math.floor(seed / 1000) % TAGLINES.length];
}

export const TaglinesContext = createContext(true);

/** copy("loading") → the joke or its plain twin, per the Taglines setting. */
export function useCopy(): (key: CopyKey) => string {
  const on = useContext(TaglinesContext);
  return (key) => COPY[key][on ? 0 : 1];
}

export function useTaglines(): boolean {
  return useContext(TaglinesContext);
}
