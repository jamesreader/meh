import { getCurrentFocusKey, setFocus } from "@noriginmedia/norigin-spatial-navigation";
import { useEffect, useLayoutEffect, useState } from "react";
import { ApiError, api, useDaemonEvents } from "../api/client";
import type { Sending, SendStatus } from "../api/types";
import { useCopy } from "../copy";
import { duration } from "../util";
import { Button } from "./Button";
import { PhoneCode, shortUrl } from "./PhoneCode";

/** What's being sent to the Drive folder (mehd/drive.py), kept up to date by mehd's events. */
function useSends(): [SendStatus | null, (s: SendStatus) => void] {
  const [s, setS] = useState<SendStatus | null>(null);
  useEffect(() => {
    api.sends().then(setS, () => undefined);
  }, []);
  useDaemonEvents((e) => {
    if (e.type === "send" || e.type === "send-link") setS(e);
  });
  return [s, setS];
}

const percent = (it: Sending) => `${Math.floor(it.progress * 100)}%`;
const howFar = (it: Sending) => `${percent(it)} sent${it.left_s ? `, about ${duration(it.left_s * 1000)} left` : ""}.`;

/** "Send to Dad": the movie's file goes to MEH.'s folder in Google Drive, on the title page and in the player. */
export function SendButton({ id, focusKey, toast }: { id: string; focusKey: string; toast: (m: string) => void }) {
  const copy = useCopy();
  const [s, setS] = useSends();
  if (!s?.available || !s.to) return null;
  const it = s.items.find((x) => x.id === id);
  const busy = it?.state === "waiting" || it?.state === "sending";
  const press = async () => {
    if (busy) return toast(it.state === "waiting" ? "It goes when the one before it is done." : howFar(it));
    try {
      const now = await api.send(id);
      setS(now);
      const mine = now.items.find((x) => x.id === id);
      toast(mine?.state === "sent" ? `${mine.title} is already there.`
        : `Sending to ${s.to}: ${((mine?.size ?? 0) / 1e9).toFixed(1)} GB. Keep watching.`);
    } catch (e) {
      toast(e instanceof ApiError && e.detail ? e.detail : copy("error"));
    }
  };
  return (
    <Button focusKey={focusKey} icon={it?.state === "sent" ? "check" : "send"} onPress={() => void press()}>
      {it?.state === "sending" ? `Sending to ${s.to} · ${percent(it)}` : it?.state === "waiting" ? `Waiting to send to ${s.to}`
        : it?.state === "sent" ? `Sent to ${s.to}` : `Send to ${s.to}`}
    </Button>
  );
}

/** Settings: connect Google Drive, see what's going, stop it. Nothing here unless the box has someone to send to. */
export function SendSetting({ toast }: { toast: (m: string) => void }) {
  const copy = useCopy();
  const [s, setS] = useSends();
  const [code, setCode] = useState<{ code: string; url: string } | null>(null);
  useDaemonEvents((e) => {
    if (e.type !== "send-link") return;
    setCode(null);
    toast(e.state === "linked" ? `Google Drive is connected${e.account ? ` as ${e.account}` : ""}.` : "That code ran out. Try again.");
  });
  const going = (s?.items ?? []).filter((x) => x.state === "sending" || x.state === "waiting");
  const now = going.find((x) => x.state === "sending") ?? going[0];
  // Stop goes away once nothing is being sent (stopped, or done): the focus on it moves to its neighbor
  const stoppable = !!now;
  useLayoutEffect(() => {
    if (stoppable) return () => { if (getCurrentFocusKey() === "set:send-stop") setFocus("set:send"); };
  }, [stoppable]);
  if (!s?.available || !s.to) return null;
  const connect = async () => {
    try {
      if (s.connected) return setS(await api.sendUnlink());
      const c = await api.sendLink();
      setCode({ code: c.code, url: shortUrl(c.url) });
    } catch (e) {
      toast(e instanceof ApiError && e.detail ? e.detail : copy("error"));
    }
  };
  return (
    <section className="setting">
      <div className="setting-text">
        <h2>Send to {s.to} <span className="setting-now">{s.connected ? `Google Drive${s.account ? `, ${s.account}` : ""}` : "Not connected"}</span></h2>
        {code ? <PhoneCode {...code} />
          : now ? <p>{now.title}: {howFar(now)}{going.length > 1 ? ` ${going.length - 1} more waiting.` : ""}</p>
          : <p>{s.connected ? `Movies you send go to the "${s.folder}" folder in Google Drive. Move it into any folder you like.`
            : "Connect Google Drive, and movies get a button that sends the file there. MEH. only sees what it put there itself."}</p>}
      </div>
      {now && <Button focusKey="set:send-stop" icon="close" onPress={() => void api.sendCancel(now.id).then(setS, () => toast(copy("error")))}>
        Stop sending
      </Button>}
      <Button focusKey="set:send" icon="send" onPress={() => void connect()}>{s.connected ? "Disconnect" : code ? "New code" : "Connect"}</Button>
    </section>
  );
}
