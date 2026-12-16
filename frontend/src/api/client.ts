import { useEffect } from "react";
import type { DaemonEvent, Hub, LinkState } from "./types";

export class ApiError extends Error {
  constructor(public status: number, message: string) {
    super(message);
  }
}

async function call<T>(path: string, init?: RequestInit): Promise<T> {
  const r = await fetch(path, init);
  if (!r.ok) throw new ApiError(r.status, `${init?.method ?? "GET"} ${path}: ${r.status}`);
  return r.json() as Promise<T>;
}

export const api = {
  linkStatus: () => call<LinkState>("/api/plex/link"),
  startLink: () => call<LinkState>("/api/plex/link", { method: "POST" }),
  home: () => call<{ hubs: Hub[] }>("/api/plex/home"),
  play: (id: string, resume = true) =>
    call<{ ok: boolean }>("/api/play", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ source: "plex", id, resume }),
    }),
  player: (action: "pause" | "stop" | "back30" | "fwd30") =>
    call<{ ok: boolean }>(`/api/player/${action}`, { method: "POST" }),
};

/** Daemon events over a WebSocket, reconnecting with backoff. */
export function useDaemonEvents(onEvent: (e: DaemonEvent) => void): void {
  useEffect(() => {
    let ws: WebSocket | null = null;
    let closed = false;
    let delay = 500;
    const connect = () => {
      const proto = location.protocol === "https:" ? "wss" : "ws";
      ws = new WebSocket(`${proto}://${location.host}/api/events`);
      ws.onopen = () => (delay = 500);
      ws.onmessage = (m) => onEvent(JSON.parse(m.data) as DaemonEvent);
      ws.onclose = () => {
        if (!closed) setTimeout(connect, (delay = Math.min(delay * 2, 10_000)));
      };
    };
    connect();
    return () => {
      closed = true;
      ws?.close();
    };
  }, [onEvent]);
}
