/**
 * YouTube pictures that don't exist (2026-12-19, James: "YouTube videos that don't get a
 * thumbnail. Been seeing a lot of that"). i.ytimg.com answers a missing size with a 404 that is
 * still a picture, its grey 120×90 placeholder, so the browser shows it instead of failing.
 */
const YT = /^https:\/\/i\.ytimg\.com\/vi\/([^/]+)\/([A-Za-z0-9_]+)\.jpg$/;

/** YouTube's grey "no picture" placeholder, loaded in place of the one asked for. */
export function isYouTubePlaceholder(img: HTMLImageElement): boolean {
  return img.naturalWidth === 120 && img.naturalHeight === 90 && img.src.includes("ytimg.com");
}

/** The next picture to try for a YouTube video: its small 16:9 one, which every video has. */
export function youTubeFallback(url: string): string | null {
  const m = YT.exec(url);
  return m && m[2] !== "mqdefault" ? `https://i.ytimg.com/vi/${m[1]}/mqdefault.jpg` : null;
}
