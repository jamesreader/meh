# MEH.

**Media Entertainment Hub.** *It's fine.*

A 10-foot media center for the couch. Your **Plex** library, **YouTube**, and your **\*arr stack** live in one app with one search and one title page. Browse it, watch it, or press **Get It** and get told when it's here. You never have to get up, and you never have to open another app.

> Early days: Phase 0. See [docs/PLAN.md](docs/PLAN.md) for the roadmap. An unreasonable amount of effort went into this.

## The idea

Search for a movie you don't have:

- **Plex** checks your library.
- **YouTube** brings the trailers, reviews and related videos.
- **Reclinarr** handles the request, the download and the progress tracking.
- **MEH.** puts all of it on a single title page.

The primary button changes as things happen: **Get It** → **Acquiring…** → **Play**. When it lands you get a notification: ***It's here.*** *You seemed interested at the time.*

## What's in the box

- **`backend/` (mehd):** a Python daemon (FastAPI) on `127.0.0.1:8765`. It handles Plex linking (the plex.tv/link code flow), library reads, artwork proxying (the Plex token never reaches the UI), playback in stock **mpv** over JSON IPC (zero-copy VA-API, gpu-next), and progress reporting back to Plex. Plex stays the source of truth for what you've watched.
- **`frontend/`:** the TV UI, in React + TypeScript + Vite with D-pad spatial navigation. It's designed on a 1920×1080 canvas that scales to 4K.
- **`deploy/`:** systemd user units and an example config for the TV box.
- **`spikes/`:** throwaway experiments that answer hardware questions before we build on them.

**Reclinarr** (the Sonarr/Radarr/Prowlarr integration) and YouTube are on the roadmap.

## Develop

Requirements: Python 3.12+, Node 22+, pnpm, and a Plex Media Server you can reach.

```bash
make setup      # venv + pip install, pnpm install
make dev        # mehd on :8765 + Vite on :5173 → open http://127.0.0.1:5173
make test       # backend pytest + UI typecheck
```

Open `http://127.0.0.1:5173/?demo=1` to work on the UI without a daemon or Plex. The arrow keys, Enter and Escape act as the remote.

Configuration is through environment variables (see [deploy/env.example](deploy/env.example)). State, including the Plex token, lives in `~/.local/state/meh/state.json` with mode 0600.

## License

GPL-3.0-or-later. See [LICENSE](LICENSE).

---

*A SofaWare production. Enterprise-grade laziness.*
