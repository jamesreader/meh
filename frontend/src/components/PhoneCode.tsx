/** Google's TV sign-in: the code to type on a phone. */
export function PhoneCode({ code, url }: { code: string; url: string }) {
  return <p className="yt-code">On your phone, go to <b>{url}</b> and enter <b className="yt-code-big">{code}</b></p>;
}

export const shortUrl = (url: string) => url.replace(/^https?:\/\/(www\.)?/, "");
