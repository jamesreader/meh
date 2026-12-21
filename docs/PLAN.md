# MEH: plan

**MEH.** (Media Entertainment Hub) is James's personal 10-foot media center. It's fine.

It puts the Plex library, YouTube and the *arr stack in one couch app. You can browse, watch and *get* things without ever leaving the couch or opening another application. It's driven by the air-mouse remote and, later, by voice. It runs first on **lilfucker** (Beelink SER5, Ryzen APU, Ubuntu 26.04, Xorg kiosk), and it's ready to move to a better mini PC.

## The family

| Name | What it is |
|---|---|
| **SofaWare** | The developer brand. Enterprise-grade laziness. |
| **MEH.** | The flagship application. It's fine. |
| **Reclinarr** | The optional module for Sonarr, Radarr, Prowlarr (Lidarr, Overseerr/Jellyseerr later): search for and **add** movies, TV and music right from the couch, then track them until they arrive. |
| **mehd** | The daemon behind MEH. (internal name) |

## Brand voice

MEH. is the personality of the whole environment: unenthused on the surface, with an unreasonable amount of effort underneath. The joke only works if the product is genuinely polished.

**The rule:** the personality lives in the microcopy (loading screens, empty states, errors, notifications, the About screen), while **primary actions stay plain**. "Play" says Play. At ten feet, a joke must never cost a decision.

**Taglines are a setting:** Settings → Taglines, on by default. Every piece of joke microcopy also has a plain twin, so turning Taglines off quiets the whole app, not just the splash screen.

Taglines (rotate them on the splash and About screens):
- It's fine.
- Aggressively adequate.
- Exceeding reasonable indifference.
- Painstakingly engineered to meet expectations.
- Probably the last media app you'll install. Or whatever.
- An unreasonable amount of effort went into this.

Microcopy bank (grows over time):

| Where | Copy |
|---|---|
| Loading | Loading… no rush. |
| Search, nothing found anywhere | Never heard of it. |
| Search, found only via Reclinarr | Not here yet. Want us to Get It? |
| Empty row | Nothing here. Much like our ambition. |
| Error | Something broke. We're as surprised as you are. We're not. |
| Acquiring, slow | Acquiring… eventually. |
| Arrival notification | **It's here.** You seemed interested at the time. |
| Update available | There's an update. It's probably better. |
| Daemon unreachable | Can't reach mehd. Trying again, eventually. |

## Why build it

Plex HTPC is James's pick over every other client, but on Linux it has fixed limits (see the LLM Wiki page `htpc-voice-remote`):

- **GPU-only (zero-copy) decoding isn't possible.** Plex's bundled libmpv has no EGL, so it always copies frames back through the CPU (`vaapi-copy`). 4K works only while the process is fresh, which is why there's a nightly restart at 04:00.
- **No Dolby Digital Plus passthrough, and no control over refresh-rate matching.**
- **No way to add YouTube, requests or voice inside the app.**
- **It runs on an EOL Flatpak runtime (23.08).** If Plex stops updating the Linux HTPC app, it's stuck.

## Goals

1. **One app.** Plex, YouTube and Reclinarr behind one search and one title page, with no app switching.
2. **Polished.** Smooth 60 fps UI at 4K output, artwork-rich, instant-feeling, built for D-pad navigation from across the room.
3. **The best playback the hardware can do.** Zero-copy VA-API, refresh-rate matching, correct audio.
4. **Plex stays the source of truth** for the library and watch state, which sync both ways with every other Plex app.
5. **Get things from the couch.** Search for something you don't have, press Get It, and get a notification when it's here.
6. **Voice.** "Play Gran Turismo", "get me Dune", "search YouTube for…", "turn it up".
7. **Portable.** Hardware specifics live in config, not code.

## Not now

Live TV/DVR, music *playback* (Plexamp exists; music *requests* via Lidarr can come with Reclinarr), multiple user profiles and server management.

**No mobile component, ever** (James, 2026-12-15): MEH. lives on the TV. No phone app, no phone notifications, no casting from a phone. The couch, the remote and your voice are the whole interface.

## The title page: the core idea

One page per title, whatever the source. Every source contributes what it knows:

- **Plex:** whether you have it, playback, progress, versions, tracks.
- **YouTube:** trailers, reviews, related videos.
- **Reclinarr:** metadata for things you don't have (Radarr/Sonarr lookup are TMDB/TVDB-backed), request state, acquisition progress.
- **MEH.:** presents it all as one cohesive page.

Sources are matched on **external IDs**, not titles: Plex items carry `Guid` entries (`tmdb://`, `imdb://`, `tvdb://`), and Radarr/Sonarr key on TMDB/TVDB. A title page is keyed `movie:tmdb:<id>` or `show:tvdb:<id>`.

**The primary button changes with state:**

| State | How we know | Button | Notes |
|---|---|---|---|
| In Plex, unwatched | Plex has an item with this GUID | **Play** | |
| In Plex, part-watched | `viewOffset > 0` | **Resume** | secondary: Play from start |
| Not anywhere | not in Plex, not in Radarr/Sonarr | **Get It** | One press adds and searches. A 10 s toast offers *Undo* instead of a confirm dialog. |
| Wanted, not found yet | in the *arr, monitored, no file, not queued | **Wanted** | Shows the release date if it's unreleased: "Waiting for it to exist." |
| Downloading | in the *arr queue | **Acquiring… 43 %** | progress and ETA from the *arr queue (the download client underneath) |
| Downloaded, Plex not scanned yet | *arr `hasFile`, not in Plex | **Almost…** | nudge a Plex section refresh |
| Arrived | Plex has it | **Play** | plus the notification **It's here.** *You seemed interested at the time.* |

**TV shows:** Get It offers three choices: *Everything*, *Latest season*, *Just new episodes* (Sonarr monitor options). Episode-level state shows on the season pages.

### Reclinarr (in mehd)

- Talks to **Radarr and Sonarr directly** (their v3 APIs: lookup, add with `searchForMovie`/`searchForMissingEpisodes`, queue, history). For one household that's simpler than putting Overseerr in between; a Jellyseerr/Overseerr adapter can come later if requests ever involve other people.
- **Config:** base URLs and API keys in `~/.config/meh/env` on the box, never in the repo.
- **Defaults are settings, not code:** Settings → Reclinarr picks the quality profile and root folder per service (read live from Radarr's and Sonarr's own lists) and the TV default (Everything / Latest season / Just new episodes). James's default root folder is the **MorMedia** share (`/mnt/mormedia`). Get It uses the defaults; a long-press offers the choices for that one request.
- **Arrival:** Radarr/Sonarr *Connect → Webhook* (On Import) posts to mehd. Fallback: poll the queue and history every 30 s while anything is in flight. Plex picks up the import through its existing connection; mehd confirms by GUID, then notifies.
- **Notifications:** an on-screen toast on the TV. Nothing goes to a phone (see Not now).
- **Lidarr** (music) once there's a music story.
- **Prowlarr** stays behind Radarr and Sonarr; Reclinarr doesn't search indexers itself.

## Architecture

```
 remote (evdev) ──────────────┐
 voice remote mic ─► STT ─► intent ─┤                       (Phase 7)
                               ▼
 mehd: Python daemon, FastAPI + WebSocket on 127.0.0.1:8765
   ├─ plex/       PIN link, discovery, hubs, libraries, search, metadata,
   │              direct-play URLs, timeline + scrobble
   ├─ youtube/    search, trailers/reviews by title, stream resolution  (Phase 5)
   ├─ reclinarr/  Radarr/Sonarr lookup, add, queue, webhooks, notify  (Phase 6)
   ├─ titles/     the merge: one title page from every source, keyed by external IDs
   ├─ player/     mpv over JSON IPC: hwdec=vaapi, vo=gpu-next, refresh switching
   ├─ tv/         Roku TV over ECP: power, input, volume (absorbs tvkeys later)
   └─ serves the built UI
                               ▼
 UI: React + TypeScript + Vite, 1920×1080 design canvas scaled to the screen,
     spatial navigation (norigin), in a kiosk shell
```

- **Backend in Python.** It matches the rest of lilfucker's tooling (tvkeys, nightly restart). yt-dlp is a Python library, and the voice pipeline will be Python. Plex is reached with a thin async httpx client rather than python-plexapi, which is sync and heavy.
- **UI in web tech.** It's the fastest path to polish, develops and previews in any browser, and carries over unchanged to the native shell.
- **mpv for all playback.** Plex direct-plays from the server URL, and YouTube plays through mpv's ytdl hook. Ubuntu's mpv has EGL, so zero-copy VA-API should work (Spike A proves it).

### Shell: two stages

- **Stage 1 (now, first look only):** Chromium in kiosk mode for the UI plus a separate fullscreen mpv window for playback.
- **Stage 2 (Phase 2, moved up 2026-12-15):** the **native shell**. Qt 6 WebEngine draws the same React UI transparently over embedded libmpv (EGL, zero-copy VA-API) in one window, the Plex HTPC / Jellyfin Media Player pattern. Why it comes early (James agreed):
  - the UI can draw over live video (styled controls, "It's here." mid-movie, the voice bubble), which two separate windows can't;
  - no black flash or desktop peek between browsing and playing;
  - no Chromium snap that updates and restarts itself mid-movie;
  - the remote keys and the voice mic go straight to the app.
  The UI code doesn't change: it still develops and previews in any browser. A fully native UI rewrite (QML, Flutter) is not planned.

## Phases

### Phase 0: foundations and spikes *(done 2026-12-15)*
- [x] Repo scaffold: daemon, UI shell, deploy units, docs, CI
- [x] Spike A: stock mpv on lilfucker plays 4K HEVC with `hwdec=vaapi` (not `-copy`) and zero drops. **Passed 2026-12-15**, live in MEH. (F1: The Movie, 3840×1604 HEVC 23.976, vo=gpu-next): hwdec-current=vaapi, 0 dropped frames, mpv ~12% CPU, GPU ~26% busy. Plex HTPC needed ~80% CPU for the same class of file and stutters after resumes.
- [x] Spike B: kiosk browser candidates run the UI at 4K. Chromium ran it through Phase 1; **superseded by the native shell** (Phase 2), which carries its own Chromium (Qt WebEngine)
- [x] Spike C: UI ⇄ mpv window switching. **Superseded by the native shell**: one window, so there is nothing to switch and nothing to flash
- [x] Spike D: `xrandr` refresh switching to 23.976 on the Hisense: James turned Match frame rate on 2026-12-16 and played Spaceballs (4K 23.976, 60 → 23.98 Hz): "looks adequate"
- [x] Plex PIN link works end to end against FuturePlex (2026-12-15)

### Phase 1: Plex MVP *(done 2026-12-15; the on-TV checks wait for the TV)*
- [x] Home rows: Continue Watching, On Deck, Recently Added
- [x] Library grids; shows → seasons → episodes
- [x] A Plex-only title page with **extras** (trailers, behind the scenes, interviews, deleted scenes, featurettes), **cast → person page** (photo, bio, everything of theirs in the library) and **More like this** (James, 2026-12-15)
- [x] Playback in mpv with resume, timeline every 10 s, scrobble at the end; track pickers; **subtitles default on**
- [x] Settings: **Taglines** on/off (off makes every joke line plain)
- [x] **A test switch:** one remote button flips between Plex HTPC and MEH. while both run. **Unbound by default**; bound in Settings by pressing the button. Plex HTPC stays the fallback until MEH. earns the TV.
- [x] Deploy to lilfucker as user services: `make deploy` installs and starts `mehd`; `meh-ui.service` (kiosk browser) is installed, not started
- [x] On the TV: dogfooded on lilfucker from 2026-12-15 (James, with the remote)

### Phase 2: native shell *(done 2026-12-15)*
- One window: Qt 6 WebEngine (the existing React UI, transparent background) composited over libmpv via the mpv render API, with EGL (`QT_XCB_GL_INTEGRATION=xcb_egl`) so `hwdec=vaapi` is zero-copy
- Replaces `meh-ui.service` (Chromium) and the separate mpv window; mehd keeps talking to mpv over IPC (or the shell exposes the same commands)
- Remote keys reach the page as ordinary key events through the shell window (James tested them 2026-12-15). Reading evdev and the voice-remote mic directly moves to Phase 7 (voice), which needs the mic anyway. The shell identifies as `meh-ui` / "MEH." just as Chromium did, so the Plex HTPC ⇄ MEH. flip code is unchanged; not exercised again yet because Plex HTPC is stopped on the box
- Language: **C++** (Qt 6 Quick + QML, `shell/`), decided 2026-12-15. It is a thin layer (one `MpvItem`, one QML file), built on the box by `make deploy`; `deploy/meh-ui.sh` runs it instead of Chromium once it's built.
- Status 2026-12-15: **live on lilfucker**, controls drawn over the playing movie. Lessons:
  - The page's own background (html/body) must stay unpainted from the first frame in the shell. Once Chromium has seen an opaque page background it keeps treating the page as opaque and stops clearing it, and the "transparent" player shows stale UI instead of the movie. The dark backdrop sits on `#root` instead.
  - mpv must not block Qt's render thread waiting for display time (`MPV_RENDER_PARAM_BLOCK_FOR_TARGET_TIME=0`).
  - **Zero-copy since 2026-12-15:** EGL (`xcb_egl`) with Chromium's ANGLE also on EGL (`--use-angle=gl-egl`), both set by `main.cpp`. With ANGLE left on GLX, WebEngine's GPU thread holds a GLX context while WebEngine shares buffers through EGL on the same thread; libglvnd refuses that (EGL_BAD_ACCESS) and WebEngine aborts ("Failed to query DRM FD for EGL"). F1 4K HEVC: `hwdec-current=vaapi`, 0 drops, the shell at 12% of one core, against 60% with GLX and `vaapi-copy`.
- Done = 4K HEVC zero-copy with zero drops in the shell, the UI drawn over a playing movie, and no flash between browse and play, on lilfucker — **met 2026-12-15**

### Phase 3: playback polish
- Done 2026-12-15: **Skip intro / Skip credits** from Plex's markers (OK skips while the pill is up, as in Plex), **auto-play the next episode** (at the end, or Next episode over the final credits; Back still stops), seek thumbnails from Plex's index files (the scrub bar).
- Markers come from Plex Pass detection, which FuturePlex runs as a scheduled task (2–5 AM), so a show added today has none until tomorrow. Since 2026-12-16 (James said yes) FuturePlex generates intro and credits markers "as a scheduled task and when media is added", so a new episode can skip its intro the same day.
- Done overnight 2026-12-15/16:
  - **Refresh-rate matching** (Settings → Match frame rate, off until tried on the TV): mehd switches HDMI-A-0 with xrandr to the video's rate at 4K (23.976 → 23.98, 24 → 24, 29.97 → 59.94; no 50 Hz on the Hisense, so 25/50 fps stays at 60), pauses while the TV re-syncs (2 s), and switches back when playback ends; auto-play keeps the rate. The xrandr side takes 0.2–0.3 s on lilfucker; on the TV since 2026-12-16 (James: Spaceballs "looks adequate"); the 2 s pause covers the Hisense's re-sync.
  - **Audio** (PipeWire-native: mpv 0.41's default `ao=pipewire`): Settings → Audio passthrough (Off / Dolby Digital / Dolby Digital Plus; PipeWire's HDMI sink already advertises AC3 and E-AC3) and Audio channels (Automatic / Stereo / 5.1 / 7.1). Off until James hears it.
  - **Themed OSD:** mpv draws nothing over the video (`osd-level=0`); MEH.'s own controls cover pause and seeking.
  - **Transcode fallback:** when mpv can't open a file, Plex's transcoder takes over from the same spot (HLS, H.264 up to 1080p, audio copied where possible), with a toast saying so.

### Phase 4: the title page *(built 2026-12-16)*
- `titles/` merge layer keyed by external IDs; one title page for movies and shows; the dynamic primary button (Plex-only states first)
- Unified search: one box, results grouped by state (Have it, Can get it, On YouTube)
- Built 2026-12-16: `mehd/titles.py` (keys `movie:tmdb:…` / `show:tvdb:…`, a Plex index by external id from one `includeGuids` listing per library, ~1 s for 2,000 movies, cached 10 min); Plex title pages carry their key; `GET /api/titles/{key}` gives the primary button's state; `/api/search` = Plex's results plus **Can get it** (Radarr/Sonarr finds Plex doesn't have). On YouTube joins with Phase 5.
- **Match check** (James, 2026-12-15: Plex's matches "are usually good but when they're not they're very not"). 300 went to a bikini parody twice: Plex re-adds an upgraded file under a new id and guesses again from the name. First line: Radarr/Sonarr put `{tmdb-…}`/`{tvdb-…}` in folder names, so Plex matches on the id. Second: mehd reviews new and changed matches against the file (name, year, runtime, the agent's ids, whether the match has a poster or cast), asks the local LLM only about the doubtful ones, fixes the clear cases with Fix match and lists the rest for James. Fix match itself shipped 2026-12-15 (title page → More).
- **Match check built 2026-12-16** (`mehd/matchcheck.py`, Settings → Match check). Each movie's Plex match is checked against the folder's own `{tmdb-…}`/`{imdb-…}` tag and against what Radarr downloaded that folder for; a clear disagreement is **wrong** with a known fix (one press: Fix to …), a name or year that doesn't fit is **doubtful**, and only those go to the local LLM (`MEH_LLM_URL`) for a second opinion. Where Radarr and Plex picked different films with the same name, James picks (it's listed, never fixed by itself). Report-only by default; "Fixes clear cases itself" is a switch for James. Runs 2 minutes after start, then every 6 hours over what was added or changed. First run on FuturePlex: 1,970 movies in 14 s, 24 to look at (e.g. Everything Must Go matched as "Welcome to Dopeland", Pearl as its making-of documentary, The Grey / The Gentlemen / Knock Knock matched to year-less duplicates).
- **2026-12-16, James said yes to id folders:** Radarr's movie folder format is now `{Movie Title} ({Release Year}) {tmdb-{TmdbId}}` (new movies only; the 2,022 existing folders keep their names until renamed). Get It for movies uses Radarr's "4K (<=10GB) + 1080p fallback" profile (James's pick); shows stay on Sonarr's "Any" (James, 2026-12-16). Renaming the existing folders: not now, maybe later (James).
- **2026-12-16, live library and webhooks:** mehd holds Plex's notification socket (`/:/websockets/notifications`, outbound): a debounced `library` event refreshes Home, rows and search quietly and fires "It's here." at once. James also said yes to Radarr/Sonarr webhooks on top of it: mehd's API stays on 127.0.0.1, and a second listener (`MEH_WEBHOOK_LISTEN=0.0.0.0:8766`) serves only `POST /api/reclinarr/webhook`, only with `MEH_WEBHOOK_TOKEN` (box env) as the Basic auth password or an `X-MEH-Token` header; everything else is a bare 401/404. Radarr and Sonarr each have a Webhook connection "MEH." (On Import and On Upgrade only) pointing at the box's LAN address; both Tests arrived (204). Their Plex connections are unchanged. ufw is inactive on the box, so 8766 is LAN-reachable behind the token.
- **2026-12-16, motion:** focus moves slide instead of popping (the shell's QtWebEngine has smooth scrolling off, so scrollIntoView jumped). Rows and pages sit in a `Slide` (components/Slide.tsx, nav/slide.ts): the content moves by translate3d, 180 ms ease-out; held keys glide (90 ms linear) and retarget from where the slide is. Spatial navigation measures with getBoundingClientRect. Settings → Animations (default On). Focused card zoom 1.13. A frame probe (nav/frames.ts → `frames:` lines in mehd's log, GET /api/debug/frames) times every burst of arrow presses on the real shell.
- **2026-12-16, Trailer Park tiles:** each shows a trailer from the channel's own search (hq720), found two at a time when the YouTube tab opens and kept 6 h; no trailer picture means a library backdrop. Never a coloured square (James).
- **2026-12-19, each screen's own Search** (James: "library-scoped search on each screen, movies, tv, youtube, etc."): Movies and TV Shows have Search in their Sort/Group/Unwatched row; YouTube and Games have a Search button top right, under the menu, which Up from the first row reaches (like a library's Sort row). It opens Search stacked on that screen (`{name: "search", scope}`), with no menu: a library searches only itself (`/api/search?section=&kind=`; Plex's `/hubs/search` ignores `sectionId`, so mehd keeps results whose `librarySectionID` matches) and Can get it only from Radarr (Movies) or Sonarr (TV); YouTube shows its results and a Newest row; Games filters his games and the other PCs' as he types. Back goes back to the screen. Search in the menu still searches everything.

### Phase 5: YouTube *(built 2026-12-16)*
- **YouTube is a first-class source, not a sidebar** (James, 2026-12-15): everything you'd do on youtube.com, from the couch. Search, browse, home feed, subscriptions, watch history, playlists, channels, and the write actions too: **like, subscribe/unsubscribe, save to playlist / Watch later**. Watch progress syncs back to his account.
- James has **YouTube Premium**, so MEH. signs in with his Google account (TV-style device code: "go to google.com/device and enter ABCD-EFGH") and gets the real thing. Premium means no ads and the higher-bitrate 1080p streams.
- Trailers, reviews and related videos on title pages; **YouTube clips on person pages** (interviews, talk-show spots) next to their library titles; SponsorBlock as an option
- **Trailer Park** (James, 2026-12-15): a lean-back mode that just plays trailers, one after another. Channels: **Coming soon** (latest trailers for upcoming releases), **genre** (horror, sci-fi…), **time period** (80s, 90s…), and more of the same kind. The title of each trailer is on screen with one button to act on it: Get It (Reclinarr), Play if it's in the library, Watch later. Skip moves on; it never plays the same trailer twice in a session.

- Built 2026-12-16 (`mehd/youtube/`, `screens/YouTube.tsx`): a YouTube tab (your feeds when signed in, else trending-style rows), a YouTube row on Home, title pages ("On YouTube": trailers, reviews), person pages (interviews) and search; channels and playlists; plays through mpv's ytdl hook with the vendored yt-dlp + deno (AV1 avoided: the Ryzen iGPU can't decode it). Sign-in: Google's TV device code (like, subscribe, your playlists, save to playlist) once James makes an OAuth client; his feeds (home, subscriptions, Watch later, history) and Premium streams need a cookies file instead, since Google closes those to apps. SponsorBlock: off / skip button / skip automatically. **Trailer Park** with ten channels, the trailer's title matched to Radarr/Plex for Play the movie / Get It / On its way, Watch later, Next; never repeats a trailer in a session.
- **Hand-picked lists (2026-12-19, James):** "a curated list of videos like these ... Put it on the homepage, and on the youtube page." Lists live on the box, not in the repo: `~/.config/meh/youtube-lists.json` (`mehd/youtube/lists.py`, read again when it changes), each a row with its videos' titles, channels and lengths kept in the file, so it shows at once with no YouTube call. Home puts them under Plex's first row; YouTube's tab under his first row, above Trailer Park (`show` picks which). The first: 43 long cozy-fireplace videos (cabins in snow and rain, oceanfront cottages, mountain lakes), the 10 James sent and 33 like them, at most three a channel.

### Phase 6: Reclinarr *(built 2026-12-16; live on the box with Radarr; Sonarr waits for its key)*
- Radarr/Sonarr lookup feeding title pages for things you don't have
- Get It (with Undo), the TV monitor choices, Acquiring… progress, Wanted/release dates
- Import webhooks → **It's here.** notification; Lidarr later
- Built (`backend/mehd/reclinarr/`, `screens/RemoteTitle.tsx`): title states play / get / wanted (with the next home release date, or "In cinemas") / acquiring (queue progress, ETA) / almost (Plex nudged to scan); Get It with a 10 s Undo button; shows get "Choose seasons" (Everything / Latest season / Just new episodes); defaults in Settings → Reclinarr (quality and folder per service, worked out as the library's most-used profile and the MorMedia folder until changed); what you Get is tracked across restarts and polled every 30 s until Plex has it, then **It's here.**; `POST /api/reclinarr/webhook` takes Radarr/Sonarr's Connect → Webhook (On Import) to make that immediate. Checked read-only against the real Radarr (lookups, queue, profiles, folders); Get It itself only in tests and `?demo=1`.
- To switch it on: `MEH_RADARR_URL`/`MEH_RADARR_KEY` and `MEH_SONARR_URL`/`MEH_SONARR_KEY` in `~/.config/meh/env` on the box (James), then optionally the webhooks.

### Phase 7: voice *(built 2026-12-16; waits for the voice remote)*
- Push-to-talk from the voice remote's USB mic → Granite STT on daedalus (home LLM box, over the tailnet) → intent through the local LLM gateway → actions: play, get, search, transport, TV volume and power
- Built (`mehd/voice/`, `components/VoiceBubble.tsx`): hold the talk button (learned in Settings → Voice like the switch button) or tap it and speak, or press Talk on the search keyboard. mehd records 16 kHz mono through `pw-record` (`MEH_VOICE_MIC` picks the mic), ends on release or after 0.9 s of quiet, and sends it to Granite (`MEH_STT_URL`). Everyday commands (pause, louder, skip ahead five minutes, next episode, turn off the TV, go home) are matched on the spot; anything naming a title goes to the LLM with the library titles that sound closest, so it fixes mishearings toward what's here ("the bare" → The Bear). Play uses Plex's On Deck for a show, or the season and episode said; **Get never adds by voice**: it opens the page with Get It in focus. A bubble over everything (video too) shows Listening, what it heard and what it did.
- Measured 2026-12-16: Granite with a plain prompt transcribes a command in 0.1–0.3 s; the LLM step takes ~0.6 s; "get me doon part 3" → Dune: Part Three's page in 0.9 s end to end. **Granite's keyword list hurts:** past ~250 library titles it loops ("all at once all at once…") and invents words, a slot holds only 8,192 tokens, and even three keywords leaked into "pause". So no keyword list; names are fixed after transcription.
- Names match loosely (accents, punctuation, "the", number words, Roman numerals) but never across sequel numbers ("Dune Part 3" is not Part Two), short names ("Alien" is not "Aliens") or word shapes ("severence" is not "Deliverance"). With no kind said, the newer of a same-named movie and show wins.
- **TV picture (2026-12-16, James):** Roku has no API for picture settings, so mehd works the TV's own menu over ECP (`mehd/tv/picture.py`; path mapped with James on the 65R6+: * > Picture settings > Advanced > Backlight, Brightness). By voice ("backlight to 40", "brightness down a bit", "dim the TV", "remember this as night"), Settings > TV picture (Night / Day), the player's Dim / Brighten button, and `deploy/tv-picture.sh`. Exact numbers by running a slider to an end and counting back (checked on the TV: landed on 40); from a value MEH. set itself, only the difference. Only while the TV shows MEH.'s input; the menu is on screen for the few seconds it takes.
- **TV sleep and night dimming (2026-12-17, James):** `mehd/tv/auto.py`, Settings > TV sleep (Off / 30 min / 1 hr / 2 hr; default 1 hr) and Night dimming (Off / 10 PM / 11 PM / midnight / 1 AM; default midnight). Sleep: nothing playing or paused, no press, no playback and no TV power-on for that long, the TV on MEH.'s input, Steam not in front: ECP PowerOff, with a toast a minute before. Dimming: a movie or show live in the window (that time until 6 AM) gets the Night preset once a night; the first time the TV is on MEH. after 6 AM the picture goes back to what it was, unless he changed it since.
- The remote (2026-12-19, a "W3" 2.4 GHz voice remote, USB dongle 1915:1025 "XING WEI 2.4G USB"): its dongle is a USB Audio Class mic (16 kHz mono), pinned with `MEH_VOICE_MIC` to its PipeWire node. The mic button sends KEY_SEARCH (217) once, down and up together, the moment it's pressed, so it's a "tap" to MEH. (listen until quiet). A press is enough: the sound keeps coming without holding it (James, 2026-12-21; it was first thought to stop when let go). Talk button learned as "Search". Works from the couch: "pause the movie" → Paused, "go home" → Home, both 0.00 s after the words. Its air mouse (on out of the box: OK sends BTN_LEFT, Back/Home BTN_RIGHT) goes off by **holding** the pointer button; then OK is Enter and Back/Home is KEY_BACK. Spoken replies (TTS) are not built.

### Phase 8: hardening *(built 2026-12-16)*
- Packaging for a fresh mini PC; crash recovery, structured logs, health endpoint, deploy-by-git, the nightly restart folded into mehd
- **Fresh mini PC:** `git clone https://github.com/jamesreader/meh ~/meh-src && ~/meh-src/deploy/install.sh --kiosk` installs the packages (sudo), builds everything into `~/meh`, starts mehd, enables lingering and the input group, and with `--kiosk` sets up the tty1 autologin X session with the MEH. UI (`deploy/kiosk/meh-x.sh`, lilfucker's proven Xorg + matchbox recipe with the HDMI watcher). **Run on a clean Ubuntu 26.04.1 VM 2026-12-16:** the two lines above went through first time (packages, UI, shell built, mehd up), a second run changed nothing, and after a reboot tty1 logged in by itself, started X and the MEH. UI, and the UI showed Plex's link code. It caught one bug: the AMD check matched every GPU ("VGA compATIble"), which would have forced the amdgpu driver on an Intel or NVIDIA box; it now goes by PCI vendor id (43eb391).
- **Deploy-by-git:** `deploy/update.sh` on the box pulls main and runs `make install` (build on the box, copy into `~/meh`, restart); `--check` only lists what's new. `make deploy` from a dev machine still works; both end in `deploy/finish.sh`.
- **Crash recovery:** mehd is `Restart=on-failure`; the display's original mode is saved when a film switches the rate and put back on the next start, so a crash mid-film doesn't leave the TV at 23.98 Hz.
- **Health:** `/api/health` stays the quick check; `/api/health/full` checks Plex, Radarr/Sonarr, speech-to-text, the LLM and the TV in parallel, with the player, memory, disk, the deployed commit and the last 20 warnings. Settings → System shows it.
- **Logs:** journald as before; `MEH_LOG_FORMAT=json` for one JSON object per line.
- **Nightly refresh** (in mehd, 04:10, `MEH_NIGHTLY=off|HH:MM`): when nothing has played for 30 minutes and the TV is off, quit the standalone mpv and restart the shell, only when MEH. has the screen. Plex HTPC's own 04:00 restart stays with its timer while Plex HTPC is on the box.
- **Screensaver (2026-12-16, James):** after N minutes (Settings, default 5) with no press on any screen, or a video paused that long; never while something plays. Backdrops from the library (`/api/screensaver`: recently added and unwatched, one in four from anywhere, Plex asked every half hour) crossfade with a slow push in or out, title and year in one corner and the clock in another, both drifting a little; a tagline now and then when Taglines is on. Only transform and opacity animate, pictures are decoded before they show, and the page under it stops drawing. The first press only wakes it (Back too); OK opens the title on screen; a paused film is still paused where it was. Settings → Screensaver (On/Off, the wait, Preview now) and "start the screensaver" by voice. It never turns the TV off or dims it.

## Development workflow

- Develop on **lostandfound**, where FuturePlex and the *arr stack are local (Docker, host network).
- `make dev` runs mehd and the Vite dev server; open the UI in a browser at 1920×1080 (`?demo=1` needs no daemon).
- `make test` runs the backend tests (pytest) and the UI typecheck.
- `make deploy` builds the UI and the Python dependencies, rsyncs to `~/meh` on the box named in `deploy.local`, and restarts `mehd`. It never starts the UI on the TV.
- On the box itself (deploy-by-git): `deploy/update.sh` in the `~/meh-src` clone pulls main and runs `make install`.
- CPU budget on lostandfound: 4 cores for builds and tests, one heavy job at a time.

## Open questions for James

None right now. Decided 2026-12-15: YouTube Premium with a Google sign-in; Reclinarr defaults are settings (MorMedia as the root folder); "It's here." is TV-only and MEH. has no mobile component; taglines can be switched off.

## Needs James (when we get there)

- Phase 7: the voice remote came 2026-12-19 and works (see Phase 7 above).
- Phase 5: his YouTube feeds (Recommended, Subscriptions, Watch later, History) read `~/.config/meh/youtube-cookies.txt` on the box (0600), youtube.com cookies only, from Chrome on the dev machine. The 2026-12-16 copy turned out logged out (Chrome there wasn't signed in to youtube.com), so those feeds never worked. Since 2026-12-18 a user timer on the dev machine (`meh-youtube-cookies.timer`, script outside the repo) copies them, but only a signed-in set, so a logged-out Chrome never overwrites a working file. 2026-12-19: Chrome rotates the session and the box's copy stopped working about 20 minutes later, so the timer runs every 10 minutes (sending nothing when Chrome's cookies haven't changed), and mehd no longer caches an empty feed (a stale session's), so fresh cookies show at once. If the tab has no Recommended row and mehd logs "the cookies may have gone stale", check that timer's journal. Since 2026-12-18 the tab doesn't lean on them: Subscriptions comes from his channels' own public feeds (`mehd/youtube/rss.py`; channels from Google sign-in, Shorts and live streams left out), plus a row each for his four most-watched channels posting this month and for his playlists, and New trailers. Cookie Subscriptions, when they work, take the place of the feed-made one.
- Games page (2026-12-16): installed Steam games launch straight from MEH. and quitting one comes back to MEH.; the Big Picture tile is for everything else. Bluetooth on lilfucker: BlueZ with Bazzite-style settings for Xbox pads (FastConnectable, JustWorksRepairing=always, UserspaceHID, uhid); the Xbox pad is paired, bonded and trusted. Pairing from MEH.'s own Settings is still to come (for now it's a script on the box).
- Steam's library and store stay in Steam (James, 2026-12-16: "Maybe some day... But not today."). The controller as MEH.'s remote while MEH. has the screen, and turning the TV on when it connects: built 2026-12-17 (`mehd/pad.py`). The shoulder buttons move to the menu's previous and next screen, and a top tab opens its screen as soon as it's highlighted (a quarter second, so passing over tabs doesn't open each): 2026-12-18. Y opens the screen's own Search ("/" on the virtual keyboard; Home and Settings get the menu's Search, other screens stack Search for everything): 2026-12-19.
- **Games on his other PCs (2026-12-18, James: "show games available to stream from other PCs on my network"):** `mehd/remoteplay.py`. What each PC has installed comes from this box's Steam (`config/remoteclients.vdf`, RemoteClientCache); which PCs are up, from Steam's own LAN discovery (a UDP 27036 broadcast every running Steam answers with its client id and hostname); names from the Steam store's appdetails (tools aren't games there, so they drop out), kept. A row per PC on the Games page, games already installed here left out; OK is `steam://rungameid/<appid>`, which streams from the PC that has it.
- Games: sign in to Steam on the TV the first time (its QR code and the Steam app on his phone). Steam is Flathub's (user install, first-run update done 2026-12-16); Big Picture's Exit to desktop comes back to MEH.
- Plex HTPC retired on lilfucker 2026-12-16 (James: "I don't think we need Plex htpc running any more"): not running, its black box and 04:00 restart timers off, the tty1 kiosk now starts MEH.'s own X session (`deploy/kiosk/meh-x.sh`, old block in `~/.profile.bak-plexhtpc`). The Flatpak is still installed.
- Send a movie to someone's Google Drive folder (2026-12-20, `mehd/drive.py`, `components/Send.tsx`): a "Send to ..." button in the player and on movie title pages, there when `MEH_SEND_TO` is set and Drive is connected in Settings (same OAuth client as YouTube, its own sign-in). A TV sign-in only gets the `drive.file` scope, which sees nothing but what MEH. made, so MEH. makes its own folder, to be moved once into the shared one. Plex to Drive in resumable chunks, one movie at a time, carrying on after a restart; `MEH_SEND_MBPS` caps it.
- Done: Match frame rate (on since 2026-12-16), Plex linked, the switch button (Key 150), the TV, Radarr/Sonarr keys and webhooks, Google sign-in.
