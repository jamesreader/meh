# Marquee: plan

Marquee is James's personal 10-foot media center app. One app on the TV for the Plex library and YouTube, later other sources. It's driven by the air-mouse remote and, later, by voice. It runs first on **lilfucker** (Beelink SER5, Ryzen APU, Ubuntu 26.04, Xorg kiosk), and it should be ready to move to a better mini PC.

"Marquee" is a working name. Renaming is cheap until it's deployed.

## Why build it

Plex HTPC is James's pick over every other client, but on Linux it has fixed limits (see the LLM Wiki page `htpc-voice-remote`):

- **GPU-only (zero-copy) decoding isn't possible.** Plex's bundled libmpv has no EGL, so it always copies frames back through the CPU (`vaapi-copy`). 4K works only while the process is fresh, which is why there's a nightly restart at 04:00.
- **No Dolby Digital Plus passthrough, and no control over refresh-rate matching.**
- **No way to add YouTube or voice inside the app.**
- **It runs on an EOL Flatpak runtime (23.08).** If Plex stops updating the Linux HTPC app, it's stuck.

A custom app with stock mpv fixes all four, and it's the home for the voice remote.

## Goals

1. **One app.** Plex library and YouTube in the same UI, with unified search and no app switching.
2. **Polished.** Smooth 60 fps UI at 4K output, artwork-rich, instant-feeling, built for D-pad navigation from across the room.
3. **The best playback the hardware can do.** Zero-copy VA-API, refresh-rate matching, correct audio.
4. **Plex stays the source of truth.** Watch progress and watched state sync both ways with every other Plex app.
5. **Voice.** "Play Gran Turismo", "search YouTube for…", "turn it up". It uses the Granite STT on daedalus (tailnet) and a local LLM for intent.
6. **Portable.** No lilfucker-specific assumptions baked into the core; hardware specifics live in config.

## Not now

Live TV/DVR, music (Plexamp exists), multiple user profiles, Plex server management, and phone casting *into* Marquee. All of these can come later.

## Architecture

```
 remote (evdev) ──────────────┐
 voice remote mic ─► STT ─► intent ─┤   (Phase 4)
                               ▼
 marqueed: Python daemon, FastAPI + WebSocket on 127.0.0.1:8765
   ├─ plex/    PIN link, server discovery, hubs, libraries, search, metadata,
   │           direct-play URLs, timeline + scrobble reporting
   ├─ youtube/ search/browse, stream resolution via yt-dlp       (Phase 3)
   ├─ player/  mpv over JSON IPC: hwdec=vaapi, vo=gpu-next,
   │           refresh-rate switching, track selection, progress events
   ├─ tv/      Roku TV over ECP: power, input, volume (absorbs tvkeys later)
   └─ serves the built UI
                               ▼
 UI: React + TypeScript + Vite, 1920×1080 design canvas scaled to the screen,
     spatial navigation (norigin), shown in a kiosk shell
```

- **Backend in Python.** It matches the rest of lilfucker's tooling (tvkeys, nightly restart). yt-dlp is a Python library, and the voice pipeline will be Python. Plex is reached with a thin async httpx client rather than python-plexapi, which is sync and heavy.
- **UI in web tech.** It's the fastest path to polish, develops and previews in any browser, and carries over unchanged to the native shell (Phase 5).
- **mpv for all playback.** Plex files direct-play from the server URL, and YouTube plays through mpv's ytdl hook. Unlike Plex's bundled build, Ubuntu's mpv has EGL, so zero-copy VA-API should work. Phase 0 proves it on the box.

### Shell: two stages

- **Stage 1 (Phases 1–4):** a kiosk browser window for the UI and a separate fullscreen mpv window for playback. Playback controls come from mpv's OSD (uosc, themed to match). It's simple and debuggable, but the cut between UI and video isn't seamless.
- **Stage 2 (Phase 5):** a native shell with Qt 6 WebEngine drawing the same UI transparently over embedded libmpv in one window. This is the architecture Plex HTPC and Jellyfin Media Player use. The UI can then overlay live video (voice bubble, styled controls, previews). This time libmpv is built *with* EGL.

## Phases

### Phase 0: foundations and spikes *(in progress)*
- [x] Repo scaffold: backend daemon, UI shell, deploy units, docs
- [ ] Spike A: stock mpv on lilfucker plays 4K HEVC 10-bit with `hwdec=vaapi` (not `-copy`) and zero dropped frames → `spikes/mpv-zerocopy.sh`
- [ ] Spike B: kiosk browser candidates (Chromium, cog/WPE, Firefox kiosk) run the UI at 4K output with smooth scrolling on the Renoir iGPU
- [ ] Spike C: switching between the UI window and the mpv window takes under ~300 ms with no desktop flash under matchbox
- [ ] Spike D: `xrandr` refresh switching to 23.976: how long the HDMI/ARC re-sync takes on the Hisense
- [ ] Plex PIN link works end to end against FuturePlex

### Phase 1: Plex MVP
- Home rows: Continue Watching, On Deck, Recently Added (Movies / TV)
- Library grids: movies; shows → seasons → episodes
- Detail page with artwork, synopsis, resume or play from start
- Playback in mpv with resume; timeline reporting every 10 s; scrobble at the end
- Audio and subtitle track pickers. **Subtitles default on** (James keeps them on; never turn them off automatically)
- **A test switch:** one remote button flips between Plex HTPC and Marquee while both run (tvkeys raises the chosen window). Plex HTPC stays the fallback until Marquee earns the TV.
- Deploy to lilfucker as user services, with Marquee started by the kiosk.

### Phase 2: playback polish
- Skip intro / skip credits (Plex markers), auto-play the next episode
- Refresh-rate matching (23.976 / 24 / 25 / 29.97 / 59.94), with a switch back to 60 Hz for the UI
- Themed OSD (uosc), seek thumbnails from Plex BIF previews
- Audio: mpv's native PipeWire output and a retry of passthrough. Stereo is fine for the current Bose; this matters for a future eARC bar.
- Transcode fallback through the Plex universal transcoder for anything mpv can't direct-play

### Phase 3: YouTube
- Search and play (yt-dlp + mpv), SponsorBlock segments
- Home feed and subscriptions: needs an account decision (see the open questions)
- Unified search across Plex and YouTube

### Phase 4: voice
- Push-to-talk from the voice remote's USB mic → Granite STT on daedalus (home LLM box, over the tailnet) → intent through the local LLM gateway → actions
- Actions: play title, search a source, transport (pause, skip, rewind 30 s), TV volume and power
- On-screen listening and result feedback

### Phase 5: native shell
- Qt 6 WebEngine + embedded libmpv (EGL), transparent UI over video
- Packaging for a fresh mini PC: one install script and a config file

### Phase 6: hardening
- Crash recovery, structured logs, health endpoint, deploy-by-git, the nightly restart folded into the daemon

## Development workflow

- Develop on **lostandfound**. FuturePlex is local there (`127.0.0.1:32400`, host network).
- `make dev` runs marqueed and the Vite dev server; open the UI in a browser at 1920×1080.
- `make test` runs the backend tests (pytest) and the UI typecheck/build.
- `make deploy` rsyncs to `lilfucker:~/marquee` and restarts the user services *(Phase 1)*.
- CPU budget on lostandfound: 4 cores for builds and tests, one heavy job at a time.

## Open questions for James

1. **YouTube account.** Do you have YouTube Premium, and do you want your subscriptions and home feed or just search? A personalized feed needs a Google sign-in. Playback through yt-dlp has no ads, which is against YouTube's terms. With Premium you're paying for ad-free anyway.
2. **The name.** Keep "Marquee" or pick another.
3. **GitHub.** Public like quay/berth, private, or local only for now (current: local only).

## Needs James (when we get there)

- `sudo apt install mpv` on lilfucker for Spike A, plus the browser packages Spike B picks.
- Link Plex: Marquee shows a 4-character code to enter at plex.tv/link.
- Pick the remote button for the Plex HTPC ⇄ Marquee switch.
