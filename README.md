# MEH.

**Media Entertainment Hub.** *It's fine.*

A 10-foot media center for the couch. Your **Plex** library, **YouTube**, and your **\*arr stack** live in one app with one search and one title page. Browse it, watch it, or press **Get It** and get told when it's here. You never have to get up, and you never have to open another app.

> Phase 1 (Plex) works. See [docs/PLAN.md](docs/PLAN.md) for the roadmap. An unreasonable amount of effort went into this.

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

## What works now (Phase 1: Plex)

- **Home:** Continue Watching, On Deck and Recently Added.
- **Libraries:** every movie and show library as a grid; shows → seasons → episodes, landing on the next one up.
- **Title pages:** the plot, the tech facts, Resume / Play / Play from start, Mark as watched, **extras** (trailers, behind the scenes, interviews), the cast, and More like this.
- **People:** pick a cast member to see their bio and everything of theirs in your library.
- **Playback in mpv:** it resumes where you left off, reports progress to Plex every 10 s, and marks the title watched at the end. Audio and subtitle pickers sit on the player screen (Back during a video). **Subtitles are on by default.** Track choices are saved to Plex.
- **Settings:** *Taglines* (on by default) is the joke copy; off makes every line plain. Buttons are always plain.
- **Plex HTPC ⇄ MEH.:** one remote button flips the TV between the two apps while both run. **It's unbound by default.** To bind it, go to Settings → *Plex HTPC ⇄ MEH. button* → *Set button* and press the button you want. Keys MEH. already needs (arrows, OK, Back, volume, power...) are refused.

## Develop

Requirements: Python 3.12+, Node 22+, pnpm, and a Plex Media Server you can reach.

```bash
make setup      # venv + pip install, pnpm install
make dev        # mehd on :8765 + Vite on :5173 → open http://127.0.0.1:5173
make test       # backend pytest + UI typecheck
```

Open `http://127.0.0.1:5173/?demo=1` to work on the UI without a daemon or Plex. The arrow keys, Enter and Escape act as the remote.

Configuration is through environment variables (see [deploy/env.example](deploy/env.example)). State, including the Plex token, lives in `~/.local/state/meh/state.json` with mode 0600. Settings live next to it in `settings.json`.

## Deploy to the TV box

```bash
echo DEPLOY_HOSTS=tvbox > deploy.local   # gitignored; ssh host names, and "local" for this machine
make deploy
```

`make deploy` builds the UI, builds the Python dependencies here (the box needs only `python3` of the same minor version, `mpv` and `rsync`; no venv), waits until nobody is using MEH. on any of the boxes, then copies everything to `~/meh` on each, and installs and starts the `mehd` user service. It also installs `meh-ui.service`, the kiosk browser for the UI, but **doesn't start it**, so whatever is on the TV stays there. To show MEH. on the TV:

```bash
systemctl --user start meh-ui     # needs chromium, firefox or cog on the box
systemctl --user enable meh-ui    # start it with the session from then on
```

The first time, the UI shows a code to enter at plex.tv/link.

## License

GPL-3.0-or-later. See [LICENSE](LICENSE).

---

*A SofaWare production. Enterprise-grade laziness.*
