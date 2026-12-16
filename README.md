# Marquee

A personal 10-foot media center: your **Plex** library and **YouTube** in one couch-friendly app. It's built for a remote, with voice coming, on a small Linux box under the TV.

> Early days. Phase 0 (foundations) is underway; see [docs/PLAN.md](docs/PLAN.md) for the roadmap.

## Why

Plex HTPC is the best Plex client, but on Linux it can't do GPU-only (zero-copy) decoding, can't match the display's refresh rate, and can't host anything that isn't Plex. Marquee keeps Plex as the source of truth for your library and watch progress, plays everything through stock **mpv** (zero-copy VA-API, gpu-next), and puts other sources and voice control in the same UI.

## How it fits together

- **`backend/` (marqueed):** a Python daemon (FastAPI) on `127.0.0.1:8765`. It handles Plex linking (the plex.tv/link code flow), library reads, artwork proxying (the Plex token never reaches the UI), playback in mpv over JSON IPC, and progress reporting back to Plex.
- **`frontend/`:** the TV UI, in React + TypeScript + Vite with D-pad spatial navigation. It's designed on a 1920×1080 canvas that scales to 4K.
- **`deploy/`:** systemd user units and an example config for the TV box.
- **`spikes/`:** throwaway experiments that answer hardware questions before we build on them.

## Develop

Requirements: Python 3.12+, Node 22+, pnpm, and a Plex Media Server you can reach.

```bash
make setup      # venv + pip install, pnpm install
make dev        # daemon on :8765 + Vite on :5173 → open http://127.0.0.1:5173
make test       # backend pytest + UI typecheck
```

Open `http://127.0.0.1:5173/?demo=1` to work on the UI without a daemon or Plex. The arrow keys, Enter and Escape act as the remote.

Configuration is through environment variables (see [deploy/env.example](deploy/env.example)). State, including the Plex token, lives in `~/.local/state/marquee/state.json` with mode 0600.

## License

GPL-3.0-or-later. See [LICENSE](LICENSE).
