"""HTTP + WebSocket API for the UI, and the static UI itself."""

import asyncio
import collections
import contextlib
import json
import re
import logging
import time
from collections.abc import Callable
from contextlib import asynccontextmanager
from typing import Any, Literal

import httpx
from fastapi import FastAPI, HTTPException, Query, Request, WebSocket, WebSocketDisconnect
from fastapi import Path as PathParam
from fastapi.responses import FileResponse, JSONResponse, RedirectResponse, Response
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from . import __version__
from .config import Settings
from .display import RefreshMatcher
from .drive import Drive, Sender, SendError
from .google import GoogleSignIn
from .player import Mpv, MpvError
from .playback import Cancelled, PlaybackSession
from .plex import (
    ClientIdentity,
    Pin,
    PlexAccount,
    PlexServer,
    is_allowed_image_path,
    poll_pin,
)
from .plex.live import PlexLive
from .reclinarr import ArrError, Radarr, Reclinarr, Sonarr
from .reclinarr.service import identify as identify_title
from .franchise import Franchises
from .health import full_health
from .matchcheck import MatchCheck, llm_asker
from .quality import assess
from .nightly import Nightly
from . import fuzzy, screensaver
from .remote import SwitchButton, TalkButton, is_reserved, key_label
from .scenes import Bazarr, Moments, Scenes
from .subfiles import SubtitleFiles
from .voice.tts import Speaker
from .tvmaze import TVmaze
from .voice.actions import VoiceActions
from .voice.service import Voice
from .state import Prefs, StateStore
from . import remoteplay, steamlib
from .pad import PadRemote
from .steam import Steam
from .titles import PlexIndex, TitleKey
from .tv import NotOnInput, RokuTV, TvAuto, TvPicture
from .windows import Switcher
from .youtube import (TRAILER_CHANNELS, GoogleAccount, NotSignedIn, ParkThumbs, TrailerPark, WatchLater, YouTube,
                      YouTubeSession, is_trailer)
from .youtube.lists import Lists
from .youtube.discover import CLIP_MIN_S, Discover
from .youtube.posted import Posted
from .youtube.resume import ResumePoints
from .youtube.queue import RowQueue
from .youtube.rss import ChannelFeeds, channel_rows
from .youtube.rss import warm as youtube_warm

DUCK = 0.7  # mpv volume while MEH. talks over what's playing (cubic: about 9 dB down)

log = logging.getLogger(__name__)

# Library views: Plex sort keys look like titleSort, addedAt, episode.addedAt.
SORT_PATTERN = r"^[A-Za-z.]{1,40}$"
IDLE_S = 300  # no press this long counts as idle (James, 2026-12-16: a deploy kicked him out of a search)
# What a library can be grouped by (each one a Plex filter with a list of values).
ArtKind = Literal["poster", "art"]


class ArtworkChoice(BaseModel):
    kind: ArtKind
    id: str = Field(min_length=1, max_length=2000)


class MatchChoice(BaseModel):
    guid: str = Field(pattern=r"^[a-z][a-z0-9.+-]*://\S+$", max_length=300)
    title: str = Field(max_length=300)
    year: int | None = Field(default=None, ge=1870, le=2200)


Group = Literal["genre", "decade", "year", "contentRating", "resolution", "network", "studio", "collection", "country"]


class PlayRequest(BaseModel):
    source: str = "plex"
    id: str
    resume: bool = True


class SeekRequest(BaseModel):
    position_ms: int = Field(ge=0)


class TrackRequest(BaseModel):
    kind: str  # "audio" or "subtitle"
    id: int | None  # mpv track id; None turns subtitles off


class GetRequest(BaseModel):
    monitor: Literal["all", "latest", "future"] | None = None  # shows: Everything / Latest season / Just new episodes


class PictureChange(BaseModel):
    """One change to the TV's picture: exact numbers, a preset, a step, or saving what's set as a preset."""
    backlight: int | None = Field(None, ge=0, le=100)
    brightness: int | None = Field(None, ge=0, le=100)
    screen: Literal["darkest", "brightest"] | None = None
    preset: str | None = Field(None, pattern=r"^[a-z]{1,20}$")
    step: Literal["backlight", "brightness"] | None = None
    delta: int = Field(0, ge=-100, le=100)
    save_as: str | None = Field(None, pattern=r"^[a-z]{1,20}$")


class ReclinarrPatch(BaseModel):
    """Only the fields sent change. null on a profile or folder goes back to automatic."""
    movie_profile: int | None = None
    movie_root: str | None = None
    show_profile: int | None = None
    show_root: str | None = None
    tv_monitor: Literal["all", "latest", "future"] | None = None


class Activity(BaseModel):
    """From the UI: how long since the last press, and whether the screensaver is up."""
    input_age_ms: int = Field(ge=0)
    screensaver: bool = False


class YouTubePlay(BaseModel):
    id: str = Field(pattern=r"^[A-Za-z0-9_-]{11}$")
    video: dict[str, Any] | None = None  # the card's item, so the player has a title before yt-dlp does
    queue: list[dict[str, Any]] | None = Field(None, max_length=400)  # the row it was in: Next, Previous, autoplay


class YouTubeRate(BaseModel):
    rating: Literal["like", "dislike", "none"]


class YouTubeStar(BaseModel):
    on: bool


class YouTubeSubscribe(BaseModel):
    on: bool


class VoiceSay(BaseModel):
    text: str = Field(min_length=1, max_length=300)


class Frames(BaseModel):
    """From the UI: one burst of arrow presses, frame by frame (nav/frames.ts)."""
    keys: int = Field(ge=0)
    repeats: int = Field(ge=0)
    frames: int = Field(ge=0)
    ms: int = Field(ge=0)
    worst_ms: float = Field(ge=0)
    dropped: int = Field(ge=0)
    animations: bool = True
    screen: str | None = Field(default=None, max_length=40)


class ParkStart(BaseModel):
    channel: str


class SettingsPatch(BaseModel):
    taglines: bool | None = None
    switch_key: int | None = None
    menu: Literal["side", "top"] | None = None
    match_frame_rate: bool | None = None
    audio_passthrough: Literal["off", "dd", "ddp"] | None = None
    audio_channels: Literal["auto", "stereo", "5.1", "7.1"] | None = None
    sponsorblock: Literal["off", "button", "auto"] | None = None
    youtube_autoplay: bool | None = None
    screensaver: bool | None = None
    screensaver_minutes: int | None = Field(None, ge=1, le=120)
    screensaver_opens: bool | None = None
    animations: bool | None = None
    held_pace: Literal["slow", "steady", "quick", "speedup"] | None = None
    games: bool | None = None
    pad_remote: bool | None = None
    spoken_replies: bool | None = None
    tv_sleep_minutes: Literal[0, 30, 60, 120] | None = None
    night_dim: Literal["off", "22:00", "23:00", "00:00", "01:00"] | None = None


class Hub:
    """Fans out daemon events (player state, link state) to every connected UI socket."""

    def __init__(self) -> None:
        self.sockets: set[WebSocket] = set()

    async def broadcast(self, event: dict[str, Any]) -> None:
        dead = []
        for ws in self.sockets:
            try:
                await ws.send_json(event)
            except Exception:
                dead.append(ws)
        for ws in dead:
            self.sockets.discard(ws)


async def reboot_box() -> None:
    """systemctl reboot (logind lets the user on the TV's seat), sudo -n if it won't."""
    await asyncio.sleep(1.5)  # the UI gets its "Rebooting" on screen first
    for argv in (["systemctl", "reboot"], ["sudo", "-n", "systemctl", "reboot"]):
        try:
            p = await asyncio.create_subprocess_exec(*argv, stdout=asyncio.subprocess.DEVNULL,
                                                     stderr=asyncio.subprocess.PIPE)
            _, err = await p.communicate()
            if p.returncode == 0:
                return
            log.warning("%s: %s", " ".join(argv), err.decode(errors="replace").strip()[:200])
        except OSError as e:
            log.warning("%s: %s", " ".join(argv), e)


class Daemon:
    """Everything the routes share. Built in the app lifespan."""

    def __init__(self, settings: Settings, transport: httpx.AsyncBaseTransport | None = None,
                 switcher: Switcher | None = None, listener_factory: Any = None):
        self.settings = settings
        self.state = StateStore(settings.state_dir)
        self.http = httpx.AsyncClient(transport=transport, timeout=10, follow_redirects=True)
        self.real_network = transport is None  # tests hand in a fake transport: no sockets of our own then
        self.identity = ClientIdentity(client_id=self.state.client_id(), device_name=settings.device_name)
        self.account = PlexAccount(self.http, self.identity)
        self.server: PlexServer | None = None
        self.server_name: str | None = None
        self.pending_pin: Pin | None = None
        self.link_task: asyncio.Task | None = None
        self.events = Hub()
        self.mpv = Mpv(settings.mpv_socket, settings.mpv_bin, settings.mpv_args, shell_socket=settings.shell_socket)
        self.session: PlaybackSession | None = None
        self._next_play: asyncio.Task | None = None
        self.tv = RokuTV(self.http, settings.tv_host) if settings.tv_host else None
        self.prefs = Prefs(settings.state_dir)
        self.picture = TvPicture(self.tv, load=lambda: self.state.get("tv_picture"),
                                 save=lambda v: self.state.update(tv_picture=v),
                                 presets=lambda: self.prefs.get("tv_picture_presets")) if self.tv else None
        self.display = RefreshMatcher(save=lambda m: self.state.update(display_original=m),
                                      load=lambda: self.state.get("display_original"))
        self.index: PlexIndex | None = None
        self.franchises: Franchises | None = None
        self.live: PlexLive | None = None  # Plex's notification socket
        self.tasks: set[asyncio.Task] = set()  # fire-and-forget work (webhooks), kept from the GC
        self.reclinarr: Reclinarr | None = None
        self.matchcheck: MatchCheck | None = None
        self.run_background = True  # tests turn the timed jobs off
        self.last_played = 0.0  # loop time of the last playback event (the nightly refresh waits for quiet)
        # Real idle, for deploys and the UI's reload after one (deploy/wait-idle.sh, /api/idle): the UI
        # reports how long since the last press and whether the screensaver is up. Until it does,
        # assume someone just pressed something.
        self.input_at = time.monotonic()
        self.saver_up = False
        self.nightly = Nightly(self)
        self.subfiles = SubtitleFiles(self, settings.state_dir / "subtitle-files.json") if settings.subtitle_files else None
        self.tv_auto = TvAuto(self)  # the TV off when nothing plays, dimmed late at night when something does
        self.youtube = YouTube()
        self.park_thumbs = ParkThumbs(self.youtube.search, self._url_exists)
        self.google = GoogleAccount(self.http, settings.google_client_id, settings.google_client_secret,
                                    load=lambda: self.state.get("google"), save=lambda t: self.state.update(google=t))
        self.sender = Sender(self, Drive(self.http, settings.google_client_id, settings.google_client_secret,
                                         load=lambda: self.state.get("google_drive"),
                                         save=lambda t: self.state.update(google_drive=t)),
                             settings.state_dir, settings.send_to, settings.send_folder, settings.send_mbps,
                             ) if settings.send_to else None
        self.channel_feeds = ChannelFeeds(self.http)
        self.discover = Discover(self.http, self.google, self.channel_feeds.no_shorts)
        self.yt_lists = Lists(stars=settings.state_dir / "youtube-stars.json")
        self.posted = Posted(settings.state_dir / "youtube-posted.json", self.google.posted, lambda: self.google.signed_in)
        self.yt_resume = ResumePoints(settings.state_dir / "youtube-resume.json")
        self.scenes = Scenes(self.http, settings.state_dir / "dialogue", settings.llm_url, settings.llm_model,
                             Bazarr(self.http, settings.bazarr_url, settings.bazarr_key)
                             if settings.bazarr_url and settings.bazarr_key else None,
                             moments=Moments(settings.state_dir / "moments.json"),
                             tvmaze=TVmaze(self.http, settings.state_dir / "tvmaze") if settings.tvmaze else None)
        self.google_links: dict[str, asyncio.Task] = {}  # sign-ins waiting for their code, by event name
        self.park: TrailerPark | None = None  # Trailer Park, while it's on
        self.row_queue: RowQueue | None = None  # the row the playing YouTube video was started from
        self.later = WatchLater(self.state)
        self.switcher = switcher if switcher is not None else Switcher.from_env()
        self.steam = Steam(self.switcher, self._steam_front, list(settings.steam_cmd) or None)
        self.steam_names = remoteplay.Names(settings.state_dir / "steam-names.json")  # games on his other PCs
        self.steam_installing: str | None = None  # the step Steam's install is on
        self.pad = PadRemote(self._pad_gate, self._pad_switch, self._pad_connected)
        self.switch_button = SwitchButton(self.flip, self._learned, settings.remote_name,
                                          **({"listener_factory": listener_factory} if listener_factory else {}))
        self.speaker = Speaker(self.http, settings.tts_url, settings.tts_model, settings.tts_style,
                               voice=settings.tts_voice) if settings.tts_url else None
        self.voice = Voice(self.http, settings.stt_url, VoiceActions(self), self.events.broadcast,
                           llm_url=settings.llm_url, llm_model=settings.llm_model, mic=settings.voice_mic,
                           household=settings.voice_household, speak=self.speak, hush=self.hush,
                           duck=self._duck)
        self._ducked_from: float | None = None
        self._ducks = 0  # how many want it down (listening and talking can overlap)
        self.talk_button = TalkButton(lambda: self.voice.press(), self.voice.release, self._talk_learned, settings.remote_name,
                                      taken=lambda: {self.prefs.get("switch_key")} - {None},
                                      **({"listener_factory": listener_factory} if listener_factory else {}))

    async def restore(self) -> None:
        token = self.state.get("plex_token")
        url = self.settings.plex_server_url or self.state.get("plex_server_url")
        server_token = self.state.get("plex_server_token") or token
        if token and url:
            self.server = PlexServer(self.http, url, server_token, self.identity)
            self.server_name = self.state.get("plex_server_name")
            self._make_reclinarr()
        elif token:
            # Linked, but this box hasn't picked a server connection yet (e.g. a copied link).
            try:
                await self.finish_link(token)
            except Exception as e:
                log.warning("Plex token present but no server reachable yet: %s", e)
        self.switch_button.bind(self.prefs.get("switch_key"))
        if self.run_background:
            self.nightly.start()
            self.tv_auto.start()
            if self.subfiles:
                self.subfiles.start()
            if self.prefs.get("pad_remote"):
                self.pad.start()
            if self.sender:
                self.sender.start()
            self.spawn(youtube_warm(self.google, self.channel_feeds), "youtube-warm")
        with contextlib.suppress(Exception):
            if await self.display.recover():
                log.info("display put back to its rate from before the last run stopped mid-play")
        if self.voice.available:
            self.talk_button.bind(self.prefs.get("talk_key"))

    # ---- a game controller as the remote --------------------------------------------------------

    async def _pad_gate(self) -> bool:
        """The controller is MEH.'s remote only while MEH. (or its video) has the screen."""
        try:
            front = await asyncio.to_thread(self.switcher.front)
        except Exception:
            front = None
        return front in ("meh", "mpv") or (front is None and not self.steam.active)

    async def _pad_switch(self) -> None:
        """The Xbox button in MEH.: over to Steam (when Games is on)."""
        if self.steam.installed and self.prefs.get("games"):
            await self.flip()

    async def _pad_connected(self, name: str) -> None:
        """A controller turned on: the TV wakes to the box (James: "waking the box/TV when a
        controller is turned on and reconnects")."""
        await self.events.broadcast({"type": "pad", "state": "connected", "name": name})
        if self.tv:
            try:
                await self.tv.wake_to_input()
                log.info("pad: %s connected: TV on, to the box's input", name)
            except Exception as e:
                log.warning("pad: couldn't wake the TV: %s", e)

    async def _talk_learned(self, code: int | None, error: str | None) -> None:
        if code is not None:
            self.prefs.update(talk_key=code)
        await self.events.broadcast({"type": "talk-learn", "key": code, "label": key_label(code), "error": error})

    # ---- the Plex HTPC <-> MEH. test switch -----------------------------------------------------

    async def show(self, app: str) -> bool:
        if app == "mpv" and self.mpv.embedded:
            # One window in the shell: "the video" is MEH. with its player controls put away.
            await self.events.broadcast({"type": "ui", "show": "video"})
            app = "meh"
        try:
            return await asyncio.to_thread(self.switcher.show, app)
        except Exception as e:
            log.warning("can't bring %s to the front: %s", app, e)
            return False

    async def _steam_front(self, front: str) -> None:
        log.info("switch: %s has the screen", front)
        if front == "meh":
            await self._back_from_steam()
        await self.events.broadcast({"type": "switch", "front": front})

    async def _to_steam(self) -> None:
        """Before Steam takes the screen: MEH.'s video paused, the TV at its own rate (a film's
        23.98 Hz capped TEKKEN's stream at 24 fps)."""
        if self.session is not None and not self.session.ended and not self.session.paused:
            with contextlib.suppress(Exception):
                await self.mpv.set("pause", True)
        try:
            await self.display.reset()
        except Exception as e:
            log.warning("display: couldn't put the TV back to its own rate for Steam: %s", e)

    async def _back_from_steam(self) -> None:
        """MEH. has the screen again: a paused video gets its frame rate back."""
        if self.session is not None and not self.session.ended:
            self.spawn(self.session.match_display(), "rematch-display")

    async def open_steam(self) -> str:
        """Games: Steam's Big Picture on the TV (MEH.'s video paused first)."""
        await self._to_steam()
        return await self.steam.open()

    async def play_game(self, appid: int) -> str:
        """Games: one of his installed games, straight in (MEH.'s video paused first)."""
        await self._to_steam()
        return await self.steam.play(appid)

    async def flip(self) -> str | None:
        """The switch button. Steam (or a game, or Plex HTPC) in front: MEH. again, its video if one
        is playing. MEH. in front: pause and show Steam's Big Picture (Plex HTPC on a box without Steam)."""
        front = await asyncio.to_thread(self.switcher.front)
        playing = self.session is not None and not self.session.ended
        if front not in (None, "meh", "mpv"):
            await self.steam.back()
            target = "mpv" if playing and await self.show("mpv") else ("meh" if await self.show("meh") else None)
            await self._back_from_steam()
        elif self.steam.installed and self.prefs.get("games"):
            try:
                await self.open_steam()
                target = "steam"
            except Exception as e:
                log.warning("switch: Steam didn't open: %s", e)
                target = None
        else:
            if playing and not self.session.paused:
                with contextlib.suppress(Exception):
                    await self.mpv.set("pause", True)
            target = "plex" if await self.show("plex") else None
        log.info("switch: %s -> %s", front, target)
        await self.events.broadcast({"type": "switch", "front": target})
        return target

    async def _learned(self, code: int | None, error: str | None) -> None:
        if code is not None:
            self.prefs.update(switch_key=code)
        await self.events.broadcast({"type": "switch-learn", "key": code, "label": key_label(code), "error": error})

    # ---- Plex's library changing --------------------------------------------------------------

    async def _url_exists(self, url: str) -> bool:
        try:
            return (await self.http.head(url, timeout=5)).status_code == 200
        except httpx.HTTPError:
            return False

    def speak(self, reply: str) -> None:
        """The voice reply out loud, when Spoken replies is on."""
        if self.speaker and self.prefs.get("spoken_replies"):
            self.speaker.say(reply, self._duck)

    def hush(self) -> None:
        if self.speaker:
            self.speaker.stop()

    async def _duck(self, down: bool) -> None:
        """What's playing, turned down a little while MEH. listens or talks (both mix in PipeWire)
        and back up once neither does. mpv's volume is cubic: 70% is about 9 dB down; 30% was near
        silence. Counted: pressing the mic over a reply ends the reply's duck while listening's
        starts, and the volume must come back once, to where it was before either."""
        if down:
            self._ducks += 1
            if self._ducks > 1 or self.session is None or self.session.ended:
                return
            with contextlib.suppress(Exception):
                vol = float(await self.mpv.get("volume"))
                await self.mpv.set("volume", round(vol * DUCK))
                self._ducked_from = vol
            return
        self._ducks = max(0, self._ducks - 1)
        if self._ducks == 0 and self._ducked_from is not None:
            vol, self._ducked_from = self._ducked_from, None
            with contextlib.suppress(Exception):
                await self.mpv.set("volume", vol)

    def spawn(self, work: Any, name: str) -> None:
        """Fire-and-forget work, kept from the GC until it's done."""
        task = asyncio.create_task(work, name=name)
        self.tasks.add(task)
        task.add_done_callback(self.tasks.discard)

    def webhook(self, payload: dict[str, Any]) -> None:
        """Radarr or Sonarr says something imported: Plex scans, and the arrival is looked for."""
        if self.reclinarr is None:
            return
        self.spawn(self.reclinarr.on_webhook(payload), "reclinarr-webhook")

    async def on_library_change(self) -> None:
        """Plex got (or lost) something: the title index catches up, a tracked Get It that's in
        Plex now gets its "It's here.", and the UI reloads what it shows, quietly."""
        try:
            if self.reclinarr is not None and self.reclinarr.tracked:
                await self.reclinarr.check_arrivals()  # refreshes the index itself
            elif self.index is not None:
                await self.index.refresh()
        except Exception as e:
            log.info("library change: %s", e)
        if self.franchises is not None:
            self.franchises.invalidate()
        if self.session is not None and not self.session.ended:
            # the file playing may be the one that changed: an upgrade landing mid-movie
            self.spawn(self.session.swap_if_replaced(), "upgrade-swap")
        await self.events.broadcast({"type": "library"})

    # ---- real idle ----------------------------------------------------------------------------

    async def idle(self) -> dict[str, Any]:
        """Whether a restart (a deploy) or the UI reloading itself would interrupt anyone: nothing
        playing, and no press for IDLE_S, or the screensaver up, or the TV off, or no UI open."""
        playing = self.session is not None and not self.session.ended
        input_s = round(time.monotonic() - self.input_at, 1)
        ui = len(self.events.sockets)
        tv: str | None = None
        why = ""
        if self.steam.active:  # a game: no deploy, no nightly refresh (MEH.'s screensaver stays off too)
            return {"idle": False, "why": "Steam has the screen", "input_s": input_s, "playing": playing,
                    "screensaver": self.saver_up, "tv": tv, "ui": ui, "steam": True}
        if playing:
            why = "playing"
        elif ui == 0:
            why = "no UI open"
        elif self.saver_up:
            why = "screensaver up"
        elif input_s >= IDLE_S:
            why = f"no press for {int(input_s // 60)} min"
        elif self.tv:
            with contextlib.suppress(Exception):
                tv = "on" if await asyncio.wait_for(self.tv.power_mode(), 2) == "PowerOn" else "off"
            if tv == "off":
                why = "TV off"
        idle = not playing and bool(why)
        return {"idle": idle, "why": why or f"a press {int(input_s)} s ago", "input_s": input_s, "playing": playing,
                "screensaver": self.saver_up, "tv": tv, "ui": ui}

    async def closest_title(self, typed: str) -> str | None:
        """Search's typo fallback: the Plex library's titles and Radarr's and Sonarr's."""
        titles: list[str] = []
        try:
            if self.index is not None:
                await self.index.ensure()
                titles += [t["title"] for t in self.index.titles]
            if self.reclinarr is not None and self.reclinarr.enabled:
                titles += await self.reclinarr.known_titles()
        except Exception as e:
            log.info("no titles for the typo fallback: %s", e)
        return fuzzy.closest(typed, titles)

    def activity(self, input_age_ms: int, screensaver: bool) -> None:
        self.input_at = min(time.monotonic(), time.monotonic() - input_age_ms / 1000)
        self.saver_up = screensaver

    # ---- playback events ----------------------------------------------------------------------

    async def play(self, rating_key: str, resume: bool = True, at_ms: int | None = None,
                   keep: dict[str, Any] | None = None) -> PlaybackSession:
        """Play a Plex item, ending whatever plays now (from `at_ms`, with `keep`'s tracks: see
        PlaybackSession.start). LookupError: nothing playable; MpvError or OSError: no player."""
        if self.server is None:
            raise LookupError("Plex is not linked")
        self.park = None
        if self.session:
            await self.session.end()
        with contextlib.suppress(MpvError, OSError):
            await self.mpv.use_shell_if_up()
        session = PlaybackSession(self.mpv, self.server, self.on_playback, self.on_player_message,
                                  tuple(self.prefs.get("subtitle_languages")),
                                  display=self.display if self.prefs.get("match_frame_rate") else None,
                                  passthrough=self.prefs.get("audio_passthrough"),
                                  channels=self.prefs.get("audio_channels"))
        self.session = session
        try:
            await session.start(rating_key, resume=resume, at_ms=at_ms, keep=keep)
        except BaseException as e:
            await self._failed(session, e)
            raise
        return session

    async def play_youtube(self, video_id: str, video: dict[str, Any] | None = None,
                           at_ms: int | None = None, row: RowQueue | None = None) -> PlaybackSession:
        """Play a YouTube video on the same player, from `at_ms` or where it was left. MpvError or
        OSError: no player. `row`: the row it was started from, for Next, Previous and autoplay.
        Trailers and the hand-picked ambience start from the top: a 12-hour snowstorm put on for the
        night that picks up at hour 10 runs out at midnight."""
        if self.session:
            await self.session.end()
        with contextlib.suppress(MpvError, OSError):
            await self.mpv.use_shell_if_up()
        self.row_queue = row
        points = self.yt_resume if self.park is None and self.yt_lists.list_of(video_id) is None else None
        if at_ms is None and points is not None:
            at_ms = points.at(video_id)
        session = YouTubeSession(self.mpv, self.server, self.on_playback, self.on_player_message,
                                 http=self.http, sponsorblock=self.prefs.get("sponsorblock"),
                                 queue=self.park if self.park is not None else row, resume_points=points)
        session.auto_next = self.park is not None or bool(self.prefs.get("youtube_autoplay"))
        self.session = session
        try:
            await session.start(video_id, video=video, at_ms=at_ms)
        except BaseException as e:
            await self._failed(session, e)
            raise
        return session

    async def dress(self, *rows: list[dict[str, Any]]) -> None:
        """What every YouTube card shows of its own: when it was posted, and how far in it was left."""
        await self.posted.fill(*rows)
        self.yt_resume.mark(*rows)

    async def _failed(self, session: PlaybackSession, e: BaseException) -> None:
        """A play that didn't start. Cancelled: Back or another play already ended it; the player
        went away (MpvError, OSError) or our task was cancelled: end it here, so the UI leaves the
        loading screen. Anything else (nothing playable) failed before mpv was touched."""
        if self.session is session:  # not a newer play's session
            self.session = None
        if session.ended or isinstance(e, Cancelled):
            return
        if isinstance(e, (MpvError, OSError)):
            session.error = "the player isn't available"
        if isinstance(e, (MpvError, OSError, asyncio.CancelledError)):
            with contextlib.suppress(Exception):
                await session.end(stop_player=isinstance(e, asyncio.CancelledError))

    async def start_park(self, channel: str) -> PlaybackSession:
        """Trailer Park: trailers one after another until Back."""
        park = TrailerPark(channel, self.youtube.search, self.identify)
        first = await park.advance()
        if first is None:
            raise LookupError("no trailers found")
        self.park = park
        return await self.play_youtube(first["id"], first)

    async def identify(self, name: str, year: int | None) -> dict[str, Any] | None:
        return await identify_title(self.reclinarr if self.reclinarr and self.reclinarr.enabled else None,
                                    self.server, name, year)

    async def _park_next(self) -> None:
        """A YouTube video ended with autoplay on: Trailer Park's next trailer, or the row's next video."""
        row = self.row_queue if self.park is None else None
        try:
            q = self.park if self.park is not None else row
            nxt = await q.advance() if q is not None else None
            if nxt is None:
                raise LookupError("nothing left to play")
            await self.play_youtube(nxt["id"], nxt, row=row)
        except Exception as e:
            log.warning("YouTube autoplay couldn't go on: %s", e)
            self.park = None
            await self.events.broadcast({"type": "playback", "state": "ended", "id": "", "continuing": False})
            await self.show("meh")

    async def _play_next(self, rating_key: str) -> None:
        """Auto-play: the episode that just finished has a next one."""
        try:
            await self.play(rating_key, resume=True)
        except Exception as e:
            log.warning("couldn't start the next episode: %s", e)
            # the UI kept the player up waiting for it: let it go back
            await self.events.broadcast({"type": "playback", "state": "ended", "id": rating_key, "continuing": False})
            await self.show("meh")

    async def on_playback(self, event: dict[str, Any]) -> None:
        if event.get("type") == "playback":
            self.last_played = asyncio.get_running_loop().time()
        await self.events.broadcast(event)
        if event.get("type") == "playback" and event.get("state") == "ended" and event.get("continuing"):
            if event.get("handed_on"):  # Next or Previous: skip_to is starting the other one
                return
            # In a task: this runs inside the old session's end(), on mpv's event reader.
            nxt = event.get("next") or {}
            if nxt.get("source") == "youtube":
                self._next_play = asyncio.create_task(self._park_next(), name="park-next")
            else:
                self._next_play = asyncio.create_task(self._play_next(str(nxt.get("id"))), name="play-next")
            return
        if event.get("type") == "playback" and event.get("state") == "ended":
            # back to the TV's own refresh rate (auto-play keeps the video's: it's the same show)
            with contextlib.suppress(Exception):
                await self.display.restore()
            # mpv's window is gone; make sure the TV lands on MEH., not on whatever was under it.
            front = await asyncio.to_thread(self.switcher.front)
            if front != "plex":
                await self.show("meh")

    async def skip_to(self, step: int) -> dict[str, Any] | None:
        """The player's Next (+1) and Previous (-1): the episode either side in the show, or the
        video either side in the row a YouTube video was started from; Trailer Park, on to the next
        trailer. What's starting now; None: there's nothing that way."""
        s = self.session
        if s is None or s.ended:
            return None
        if self.park is not None:
            if step < 0:
                return None
            nxt = self.park.peek()
            await self.mpv.seek(100, "absolute-percent")  # ends it: Trailer Park goes on as at a trailer's end
            return nxt
        if isinstance(s, YouTubeSession):
            row = self.row_queue
            item = row.move(step) if row is not None else None
            if item is not None:
                s.handed_on = True  # the UI keeps the player up for the next one
                await self.play_youtube(item["id"], item, row=row)
            return item
        item = s.next if step > 0 else s.previous
        if item:
            s.handed_on = True
            await self.play(str(item["id"]), resume=True)
        return item

    async def stop_playback(self) -> bool:
        """Stop the video now. Plex gets the stopped timeline (so Resume picks up here), mpv's window
        closes, and the UI goes back to the screen playback started from."""
        session, self.session = self.session, None
        self.park = None  # Back leaves Trailer Park too
        self.row_queue = None
        if self._next_play and not self._next_play.done():
            self._next_play.cancel()  # Back on "Next episode": it doesn't start after all
        if not session:
            return False
        session.auto_next = False  # Back in the last seconds of an episode: not on to the next one
        await session.end()
        return True

    # ---- a deploy in the middle of a video (deploy/push.sh) ------------------------------------
    # James, 2026-12-19: "pauses whatever I'm watching, deploys, reloads, and restarts whatever I'm
    # watching from where I was at". The restart takes the player with it, so: stop, note it, play again.

    HOLD_FOR = 15 * 60  # a hold older than this is a deploy that went wrong: no surprise video later
    BACK_UP_MS = 5_000  # start a little before where it stopped, so nothing's missed

    @property
    def _hold_file(self):
        return self.settings.state_dir / "deploy-hold.json"

    async def hold_for_deploy(self) -> dict[str, Any] | None:
        """Stop what's playing (Plex keeps its resume point) and note it, with where, which tracks and
        (YouTube) the row it was played from, for resume_after_deploy. Trailer Park doesn't come back.
        None: nothing to hold."""
        s = self.session
        if s is None or s.ended or self.park is not None or not s.rating_key:
            return None
        held = {"source": "youtube" if isinstance(s, YouTubeSession) else "plex", "id": s.rating_key,
                "title": s.title, "video": s.item if isinstance(s, YouTubeSession) else None,
                "position_ms": max(0, int(s.position_ms or 0) - self.BACK_UP_MS), "paused": s.paused,
                "keep": None if isinstance(s, YouTubeSession) else await s.kept_tracks(), "at": time.time(),
                "row": self.row_queue.items if isinstance(s, YouTubeSession) and self.row_queue else None}
        self.settings.state_dir.mkdir(parents=True, exist_ok=True)
        tmp = self._hold_file.with_suffix(".tmp")
        tmp.write_text(json.dumps(held))
        tmp.replace(self._hold_file)
        await self.stop_playback()
        log.info("held for a deploy: %s at %d s", held["title"], held["position_ms"] // 1000)
        return held

    async def resume_after_deploy(self, wait: float = 60) -> dict[str, Any] | None:
        """Play what hold_for_deploy stopped, from where it was, once the restarted UI is up (its
        shell's player and the page), so it plays under the UI as before. None: nothing held."""
        try:
            held = json.loads(self._hold_file.read_text())
        except (OSError, ValueError):
            return None
        self._hold_file.unlink(missing_ok=True)
        if time.time() - float(held.get("at") or 0) > self.HOLD_FOR:
            return None
        until = time.monotonic() + wait
        while time.monotonic() < until and not (self.events.sockets and (
                not self.mpv.shell_socket or await self.mpv.shell_up())):
            await asyncio.sleep(0.5)
        if held["source"] == "youtube":  # with its row: Next, Previous and autoplay still go along it
            row = RowQueue(held["row"], held["id"]) if held.get("row") else None
            await self.play_youtube(held["id"], held.get("video"), at_ms=held["position_ms"], row=row)
        else:
            await self.play(held["id"], at_ms=held["position_ms"], keep=held.get("keep"))
        if held.get("paused"):
            with contextlib.suppress(MpvError, OSError):
                await self.mpv.set("pause", True)
        log.info("back after the deploy: %s", held["title"])
        return held

    async def on_player_message(self, args: list[str]) -> None:
        """script-message meh <what> from mpv's key bindings (player/input.conf)."""
        if args[:1] == ["back"]:  # Back stops, like Plex: no player screen in between
            await self.stop_playback()
        elif args[:1] == ["controls"]:  # Menu: MEH.'s player screen (audio, subtitles) over the video
            if await self.show("meh"):
                await self.events.broadcast({"type": "ui", "show": "player"})
            else:  # no UI window to show: never leave the remote stuck in the video
                await self.stop_playback()

    async def finish_link(self, token: str) -> None:
        """Pick the owned server (or the first) and the best reachable connection."""
        servers = await self.account.servers(token)
        if not servers:
            raise RuntimeError("this Plex account has no servers")
        server = next((s for s in servers if s.owned), servers[0])
        url = self.settings.plex_server_url or await self.account.pick_connection(server)
        if not url:
            raise RuntimeError(f"no reachable connection to {server.name}")
        self.state.update(
            plex_token=token,
            plex_server_url=url,
            plex_server_token=server.access_token,
            plex_server_name=server.name,
        )
        self.server = PlexServer(self.http, url, server.access_token, self.identity)
        self.server_name = server.name
        self._make_reclinarr()

    def _make_reclinarr(self) -> None:
        """The title index over this Plex server, Reclinarr if Radarr/Sonarr are configured, and
        Plex's notification socket (the library changing reaches the UI and Reclinarr at once)."""
        if self.server is None:
            return
        s = self.settings
        self.index = PlexIndex(self.server)
        radarr = Radarr(self.http, s.radarr_url, s.radarr_key) if s.radarr_url and s.radarr_key else None
        sonarr = Sonarr(self.http, s.sonarr_url, s.sonarr_key) if s.sonarr_url and s.sonarr_key else None
        self.reclinarr = Reclinarr(radarr, sonarr, self.index, self.state, self.prefs, self.events.broadcast, self.server)
        self.franchises = Franchises(radarr, self.server, self.index) if radarr else None
        if self.live:
            asyncio.create_task(self.live.close())
        self.live = PlexLive(self.server.base_url, self.identity.headers(self.server.token), self.on_library_change)
        self.reclinarr.live_ok = lambda: self.live is not None and self.live.connected
        if self.run_background and self.real_network:
            self.live.start()
        self.reclinarr.start()
        if self.matchcheck:
            asyncio.create_task(self.matchcheck.close())
        ask = llm_asker(self.http, s.llm_url, s.llm_model) if s.llm_url else None
        self.matchcheck = MatchCheck(self.server, self.state, self.prefs, radarr=radarr, ask=ask, emit=self.events.broadcast)
        if self.run_background:
            self.matchcheck.start()

    async def run_link(self, pin: Pin, renewals: int = 8) -> None:
        """Wait for the code to be entered. When it expires, get a fresh one (up to ~2 h of codes)."""
        try:
            log.info("Plex link code %s (enter it at plex.tv/link)", pin.code)
            token = await poll_pin(self.account, pin)
            while not token and renewals > 0:
                renewals -= 1
                pin = self.pending_pin = await self.account.create_pin()
                log.info("Plex link code expired; new code %s", pin.code)
                await self.events.broadcast({"type": "link", "state": "pending", "code": pin.code})
                token = await poll_pin(self.account, pin)
            if not token:
                await self.events.broadcast({"type": "link", "state": "expired"})
                return
            await self.finish_link(token)
            await self.events.broadcast({"type": "link", "state": "linked", "server": self.server_name})
        except Exception as e:
            log.exception("Plex link failed")
            await self.events.broadcast({"type": "link", "state": "error", "error": str(e)})
        finally:
            self.pending_pin = None

    async def close(self) -> None:
        await self.nightly.close()
        if self.subfiles:
            await self.subfiles.close()
        if self.speaker:
            await self.speaker.close()
        await self.tv_auto.close()
        if self.live:
            await self.live.close()
        if self.matchcheck:
            await self.matchcheck.close()
        for t in self.google_links.values():
            t.cancel()
        if self.sender:
            await self.sender.close()
        if self.reclinarr:
            await self.reclinarr.close()
        await self.switch_button.close()
        await self.talk_button.close()
        await self.pad.stop()
        await self.voice.close()
        if self.link_task:
            self.link_task.cancel()
        if self.session:
            await self.session.end()
        await self.mpv.close()
        await self.http.aclose()


def create_app(settings: Settings, transport: httpx.AsyncBaseTransport | None = None,
               switcher: Switcher | None = None, listener_factory: Any = None) -> FastAPI:
    @asynccontextmanager
    async def lifespan(app: FastAPI):
        d = Daemon(settings, transport, switcher, listener_factory)
        await d.restore()
        app.state.d = d
        yield
        await d.close()

    app = FastAPI(title="mehd", version=__version__, lifespan=lifespan)
    background: set[asyncio.Task] = set()  # fire-and-forget work started by a request

    @app.exception_handler(httpx.HTTPStatusError)
    async def plex_status_error(_, e: httpx.HTTPStatusError):
        code = 404 if e.response.status_code == 404 else 502
        return JSONResponse({"detail": f"Plex answered {e.response.status_code}"}, status_code=code)

    @app.exception_handler(httpx.TransportError)
    async def plex_unreachable(_, e: httpx.TransportError):
        return JSONResponse({"detail": "can't reach Plex"}, status_code=502)

    def daemon() -> Daemon:
        return app.state.d

    def server() -> PlexServer:
        s = daemon().server
        if s is None:
            raise HTTPException(409, "Plex is not linked")
        return s

    # ---- status ------------------------------------------------------------------------------

    @app.get("/api/health")
    async def health() -> dict[str, Any]:
        d = daemon()
        return {
            "ok": True,
            "version": __version__,
            "plex": {"linked": d.server is not None, "server": d.server_name},
            "playing": d.session.snapshot() if d.session else None,
        }

    @app.get("/api/subtitle-files")
    async def subtitle_files() -> dict[str, Any]:
        """How copying built-in subtitles out to files is going (MEH_SUBTITLE_FILES=1 only)."""
        d = daemon()
        return d.subfiles.status() if d.subfiles else {"off": True}

    @app.get("/api/idle")
    async def idle() -> dict[str, Any]:
        """deploy/wait-idle.sh and the UI's reload after a deploy wait for this to say idle."""
        return await daemon().idle()

    @app.post("/api/activity")
    async def activity(req: Activity) -> dict[str, Any]:
        daemon().activity(req.input_age_ms, req.screensaver)
        return {"ok": True}

    @app.get("/api/health/full")
    async def health_full() -> dict[str, Any]:
        """Every part and what it depends on: Plex, Radarr/Sonarr, speech-to-text, the LLM, the TV,
        the player, disk, and the last problems logged."""
        return {"version": __version__, **await full_health(daemon())}

    # ---- Plex linking (plex.tv/link code flow) ----------------------------------------------

    @app.get("/api/plex/link")
    async def link_status() -> dict[str, Any]:
        d = daemon()
        if d.server:
            return {"state": "linked", "server": d.server_name}
        if d.pending_pin:
            return {"state": "pending", "code": d.pending_pin.code, "url": "https://plex.tv/link"}
        return {"state": "unlinked"}

    @app.post("/api/plex/link")
    async def link_start() -> dict[str, Any]:
        d = daemon()
        if d.server:
            return {"state": "linked", "server": d.server_name}
        if not d.pending_pin:
            d.pending_pin = await d.account.create_pin()
            d.link_task = asyncio.create_task(d.run_link(d.pending_pin), name="plex-link")
        return {"state": "pending", "code": d.pending_pin.code, "url": "https://plex.tv/link"}

    # ---- Plex library ------------------------------------------------------------------------

    @app.get("/api/plex/home")
    async def plex_home() -> dict[str, Any]:
        return {"hubs": await server().home_hubs()}

    @app.get("/api/plex/home/{row_id}")
    async def plex_home_row(row_id: str, start: int = Query(0, ge=0), size: int = Query(40, ge=1, le=100)) -> dict[str, Any]:
        row = await server().home_row(row_id, start, size)
        if row is None:
            raise HTTPException(404, "no such row")
        return row

    @app.get("/api/plex/sections")
    async def plex_sections() -> dict[str, Any]:
        return {"sections": await server().sections()}

    @app.get("/api/plex/sections/{section_id}/items")
    async def plex_section_items(section_id: str, start: int = 0, size: int = Query(60, le=200),
                                 sort: str = Query("titleSort", pattern=SORT_PATTERN), desc: bool = False,
                                 unwatched: bool = False, group: Group | None = None, value: str | None = None):
        return await server().section_items(section_id, start, size, sort=sort, desc=desc, unwatched=unwatched,
                                            group=group, value=value)

    @app.get("/api/plex/sections/{section_id}/sorts")
    async def plex_section_sorts(section_id: str) -> dict[str, Any]:
        return {"sorts": await server().section_sorts(section_id)}

    @app.get("/api/plex/sections/{section_id}/letters")
    async def plex_section_letters(section_id: str, unwatched: bool = False) -> dict[str, Any]:
        return {"letters": await server().section_letters(section_id, unwatched)}

    @app.get("/api/plex/sections/{section_id}/groups/{attr}")
    async def plex_section_groups(section_id: str, attr: Group) -> dict[str, Any]:
        return {"groups": await server().section_groups(section_id, attr)}

    @app.get("/api/plex/items/{rating_key}")
    async def plex_item(rating_key: str) -> dict[str, Any]:
        item = await server().detail(rating_key)
        if not item:
            raise HTTPException(404, "not found")
        item["franchise"] = None
        f = daemon().franchises
        r = daemon().reclinarr
        key = title_key(item["key"]) if item.get("key") else None

        async def franchise() -> None:
            if f is not None and item["type"] == "movie" and key and key.scheme == "tmdb":
                try:  # the series it's part of: a button to the franchise page (never holds the page up)
                    item["franchise"] = await asyncio.wait_for(f.for_movie(key.id), 2)
                except Exception as e:
                    log.info("no franchise for %s: %s", rating_key, e)

        async def quality() -> None:
            # a cam, a telesync or an SD copy, and whether Upgrade can fix it (Radarr's word, when it
            # answers within 2 s; Plex's alone otherwise)
            item["quality"] = assess(item.get("media"))
            if r is not None and r.enabled:
                try:
                    item["quality"] = await asyncio.wait_for(r.quality(key, item.get("media")), 2)
                except Exception as e:
                    log.info("quality of %s from Plex alone: %s", rating_key, e)

        await asyncio.gather(franchise(), quality())
        return item

    @app.get("/api/franchises")
    async def franchises() -> dict[str, Any]:
        f = daemon().franchises
        return {"items": await f.list() if f is not None else []}

    @app.get("/api/franchises/{cid}")
    async def franchise(cid: str = PathParam(pattern=r"^[0-9]{1,10}$")) -> dict[str, Any]:
        """A film series on one screen: every film in release order, the one to play next, the extras."""
        f = daemon().franchises
        if f is None:
            raise HTTPException(409, "Radarr isn't set up")
        page = await f.page(cid)
        if not page:
            raise HTTPException(404, "not found")
        return page

    @app.get("/api/plex/items/{rating_key}/related")
    async def plex_related(rating_key: str) -> dict[str, Any]:
        return {"hubs": await server().related(rating_key)}

    @app.get("/api/plex/people/{person_id}")
    async def plex_person(person_id: str, name: str = "") -> dict[str, Any]:
        """A cast member's page: who they are (bio from Plex Discover) and what of theirs is in the library."""
        d, s = daemon(), server()
        who, items = await asyncio.gather(s.person(person_id), s.person_items(person_id))
        page: dict[str, Any] = {"id": person_id, "name": (who or {}).get("name") or name,
                                "photo": (who or {}).get("photo"), "bio": None, "born": None,
                                "birthplace": None, "died": None, "items": items}
        token = d.state.get("plex_token")
        if who and who.get("tag_key") and token:
            try:
                page.update(await d.account.person_bio(token, who["tag_key"]) or {})
            except httpx.HTTPError as e:
                log.info("no bio for %s: %s", person_id, e)
        page.pop("known_for", None)
        return page

    @app.post("/api/plex/items/{rating_key}/watched")
    async def plex_mark_watched(rating_key: str) -> dict[str, Any]:
        await server().set_watched(rating_key, True)
        return {"ok": True}

    @app.delete("/api/plex/items/{rating_key}/watched")
    async def plex_mark_unwatched(rating_key: str) -> dict[str, Any]:
        await server().set_watched(rating_key, False)
        return {"ok": True}

    @app.get("/api/plex/items/{rating_key}/artwork")
    async def plex_artwork(rating_key: str, kind: ArtKind = "poster") -> dict[str, Any]:
        return {"items": await server().artwork(rating_key, kind)}

    @app.put("/api/plex/items/{rating_key}/artwork")
    async def plex_set_artwork(rating_key: str, choice: ArtworkChoice) -> dict[str, Any]:
        # only one of the title's own choices: never make Plex fetch a URL the UI made up
        if not any(a["id"] == choice.id for a in await server().artwork(rating_key, choice.kind)):
            raise HTTPException(404, "not one of this title's choices")
        await server().set_artwork(rating_key, choice.kind, choice.id)
        return {"ok": True}

    @app.get("/api/plex/items/{rating_key}/matches")
    async def plex_matches(rating_key: str, title: str = Query("", max_length=200),
                           year: int | None = Query(None, ge=1870, le=2200)) -> dict[str, Any]:
        found = await server().matches(rating_key, title, year)
        if found is None:
            raise HTTPException(404, "only movies and shows can be matched")
        return found

    @app.put("/api/plex/items/{rating_key}/match")
    async def plex_fix_match(rating_key: str, choice: MatchChoice) -> dict[str, Any]:
        refreshed = await server().fix_match(rating_key, choice.guid, choice.title, choice.year)
        return {"ok": True, "refreshed": refreshed}

    @app.get("/api/plex/items/{rating_key}/children")
    async def plex_children(rating_key: str) -> dict[str, Any]:
        return {"items": await server().children(rating_key)}

    @app.get("/api/plex/search")
    async def plex_search(q: str = Query(..., min_length=1)) -> dict[str, Any]:
        return await server().search(q)

    # ---- titles and Reclinarr ----------------------------------------------------------------

    def title_key(key: str) -> TitleKey:
        try:
            return TitleKey.parse(key)
        except ValueError as e:
            raise HTTPException(400, str(e))

    def reclinarr() -> Reclinarr:
        server()
        r = daemon().reclinarr
        if r is None:
            raise HTTPException(409, "Plex is not linked")
        return r

    @app.get("/api/search")
    async def search_all(q: str = Query(..., min_length=1), section: str | None = Query(None, max_length=20),
                         kind: Literal["movie", "show"] | None = None) -> dict[str, Any]:
        """One box for everything: what Plex has, and what Radarr/Sonarr could get. Nothing in
        Plex for what was typed: the closest title MEH. knows is searched too ("spacdball" finds
        Spaceballs), and `corrected` says which. `section` and `kind`: a library's own Search
        (2026-12-19), only that library and only movies (Radarr) or shows (Sonarr) to get."""
        r = reclinarr()

        async def both(term: str) -> tuple[dict[str, Any], list[dict[str, Any]]]:
            plex, get = await asyncio.gather(server().search(term, 20 if section else 12, section=section),
                                             r.search(term) if r.enabled else asyncio.sleep(0, []))
            return plex, [g for g in get or [] if kind is None or g.get("kind") == kind]

        plex, get = await both(q)
        corrected = None
        if not any(h.get("id") in ("movie", "show") for h in plex.get("hubs", [])):
            better = await daemon().closest_title(q)
            if better:
                plex2, get2 = await both(better)
                corrected = better
                if plex2.get("hubs"):
                    plex = {"hubs": plex2["hubs"], "people": plex.get("people") or plex2.get("people", [])}
                keys = {g["key"] for g in get2}
                get = get2 + [g for g in get if g["key"] not in keys]
        return {**plex, "get": get, "corrected": corrected}

    @app.get("/api/titles/{key}")
    async def title_state(key: str) -> dict[str, Any]:
        try:
            return await reclinarr().state(title_key(key))
        except ArrError as e:
            raise HTTPException(502, str(e))

    @app.post("/api/titles/{key}/get")
    async def title_get(key: str, req: GetRequest | None = None) -> dict[str, Any]:
        try:
            return await reclinarr().get_it(title_key(key), req.monitor if req else None)
        except LookupError as e:
            raise HTTPException(404, str(e))
        except ArrError as e:
            raise HTTPException(502, str(e))

    @app.post("/api/titles/{key}/retry")
    async def title_retry(key: str) -> dict[str, Any]:
        """Try another copy, when Radarr or Sonarr won't file the one that came."""
        try:
            return await reclinarr().retry(title_key(key))
        except LookupError as e:
            raise HTTPException(409, str(e))
        except ArrError as e:
            raise HTTPException(502, str(e))

    @app.post("/api/titles/{key}/upgrade")
    async def title_upgrade(key: str) -> dict[str, Any]:
        """Upgrade on the title page: Radarr looks for a better copy, and replaces this one with it."""
        try:
            return await reclinarr().upgrade(title_key(key))
        except LookupError as e:
            raise HTTPException(409, str(e))
        except ArrError as e:
            raise HTTPException(502, str(e))

    @app.delete("/api/titles/{key}/get")
    async def title_undo(key: str) -> dict[str, Any]:
        try:
            await reclinarr().undo(title_key(key))
        except LookupError as e:
            raise HTTPException(404, str(e))
        except ArrError as e:
            raise HTTPException(502, str(e))
        return {"ok": True}

    @app.post("/api/reclinarr/webhook")
    async def reclinarr_webhook(payload: dict[str, Any]) -> dict[str, Any]:
        """The same webhook, from this box only. Radarr and Sonarr elsewhere reach it through the
        webhook listener (mehd/webhook.py), which wants the token."""
        reclinarr()
        daemon().webhook(payload)
        return {"ok": True}

    @app.get("/api/reclinarr")
    async def reclinarr_settings() -> dict[str, Any]:
        r = reclinarr()
        out: dict[str, Any] = {"enabled": r.enabled, "tv_monitor": daemon().prefs.get("reclinarr_tv_monitor")}
        for kind in ("movie", "show"):
            if kind in r.arrs:
                with contextlib.suppress(ArrError, httpx.HTTPError):
                    out[kind] = await r.defaults(kind)
        return out

    @app.patch("/api/reclinarr")
    async def reclinarr_patch(patch: ReclinarrPatch) -> dict[str, Any]:
        d = daemon()
        values = {k: v for k, v in patch.model_dump(exclude_unset=True).items() if v is not None or k != "tv_monitor"}
        if values:
            d.prefs.update(**{f"reclinarr_{k}": v for k, v in values.items()})
            reclinarr().forget_defaults()
        return await reclinarr_settings()

    @app.get("/api/plex/image")
    async def plex_image(path: str, w: int = Query(300, le=3840), h: int = Query(450, le=2160)):
        if not is_allowed_image_path(path):
            raise HTTPException(400, "image path not allowed")
        r = await server().image(path, w, h)
        return Response(
            r.content,
            media_type=r.headers.get("content-type", "image/jpeg"),
            headers={"Cache-Control": "public, max-age=86400"},
        )

    # ---- YouTube -----------------------------------------------------------------------------

    def yt_view() -> dict[str, Any]:
        d = daemon()
        return {"available": True, "signed_in": d.google.signed_in, "can_sign_in": d.google.configured,
                "account": d.google.profile(), "feeds": d.youtube.signed_in,
                "linking": d.google.pending is not None, "sponsorblock": d.prefs.get("sponsorblock")}

    async def yt(coro: Any) -> Any:
        try:
            got = await coro
            if isinstance(got, list):
                await daemon().dress(got)
            return got
        except PermissionError as e:
            raise HTTPException(403, str(e))
        except RuntimeError as e:
            log.warning("yt-dlp: %s", e)
            raise HTTPException(502, "YouTube didn't answer")

    async def google(coro: Any) -> Any:
        try:
            return await coro
        except NotSignedIn:
            raise HTTPException(401, "YouTube isn't signed in")
        except httpx.HTTPStatusError as e:
            raise HTTPException(502, f"YouTube said {e.response.status_code}")

    @app.get("/api/youtube")
    async def youtube_status() -> dict[str, Any]:
        return yt_view()

    @app.get("/api/youtube/home")
    async def youtube_home() -> dict[str, Any]:
        """YouTube's tab, a row deep in Plex's style: his own feeds when the cookies work; what's
        new on his channels (their public feeds, so it never needs the cookies); Saved for later;
        a row each for his favourite channels and his playlists; new trailers; then the Trailer
        Park, channel and playlist tiles (James, 2026-12-18: "We can do better than that")."""
        d = daemon()

        async def cookie_feeds() -> list[dict[str, Any]]:
            if not d.youtube.signed_in:
                return []
            # Recommended: his home feed is mostly Shorts, so three pages of it for one row without
            names = [("home", "Recommended", 90), ("subscriptions", "Subscriptions", 30), ("later", "Watch later", 30),
                     ("history", "History", 30)]
            got = await asyncio.gather(*(d.youtube.feed(n, k) for n, _, k in names), return_exceptions=True)
            out = []
            for (n, title, _), items in zip(names, got):
                if isinstance(items, BaseException):
                    log.warning("YouTube %s feed failed: %s", n, items)
                    continue
                if n == "home":
                    items = [dict(v) for v in items if not 0 < v["duration_ms"] < CLIP_MIN_S * 1000]
                    items = (await d.channel_feeds.no_shorts(items))[:40]
                if items:
                    out.append({"id": f"yt.{n}", "title": title, "items": items})
            if not out:
                log.warning("YouTube: none of his feeds came back; the cookies may have gone stale "
                            "(~/.config/meh/youtube-cookies.txt)")
            return out

        async def account() -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
            """His subscriptions (most watched first) and playlists, from Google sign-in."""
            if not d.google.signed_in:
                return [], []
            got = await asyncio.gather(d.google.subscriptions(), d.google.playlists(), return_exceptions=True)
            for what, g in zip(("subscriptions", "playlists"), got):
                if isinstance(g, BaseException):
                    log.warning("Google %s failed: %s", what, g)
            return ([] if isinstance(got[0], BaseException) else got[0][:60],
                    [] if isinstance(got[1], BaseException) else got[1])

        async def trailers() -> list[dict[str, Any]] | BaseException:
            try:
                return await d.youtube.search("official trailer", 30, newest=True)
            except Exception as e:  # noqa: BLE001 - one row missing, not the tab
                return e

        # yt-dlp is the slow part: his channels' rows are made while it runs
        slow = asyncio.gather(cookie_feeds(), trailers())
        try:
            channels, playlists = await account()
            mine = await channel_rows(d.google, d.channel_feeds, channels, playlists)
        finally:
            rows, new = await slow
        if any(r["id"] == "yt.subscriptions" for r in rows):  # the cookie Subscriptions came back: it's better
            mine = [r for r in mine if r["id"] != "yt.subs"]
        history = next((r for r in rows if r["id"] == "yt.history"), None)
        rows = [r for r in rows if r is not history]
        rows += mine
        if isinstance(new, BaseException):
            log.warning("YouTube new trailers failed: %s", new)
        elif found := [v for v in new if is_trailer(v)]:
            rows.append({"id": "yt.trailers", "title": "New trailers", "items": found})
        saved = d.later.items()
        if saved:
            rows.insert(1 if rows else 0, {"id": "yt.meh-later", "title": "Saved for later", "items": saved})
        # "Because you watched" and "Popular in" rows go under his own feeds, before his channels'
        listed = d.yt_lists.rows("youtube")
        shown = {v["id"] for r in rows + listed for v in r["items"]}
        later = next((r["items"] for r in rows if r["id"] == "yt.later"), [])
        more = await d.discover.rows(history["items"] if history else [], later, shown)
        at = next((i for i, r in enumerate(rows) if r["id"].startswith(("yt.ch.", "yt.pl.", "yt.trailers"))), len(rows))
        rows[at:at] = more
        if history:  # what he's watched goes last
            rows.append(history)
        # the hand-picked lists come second, under his first row (2026-12-19)
        at = 1 if rows else 0
        rows[at:at] = listed
        d.spawn(d.park_thumbs.warm(), "park-thumbs")  # the tiles' pictures, found while he looks
        park = [{"id": c["id"], "title": c["title"], "thumb": f"/api/youtube/park/{c['id']}/thumb"} for c in TRAILER_CHANNELS]
        if left := d.yt_resume.items():
            rows.insert(0, {"id": "yt.continue", "title": "Continue watching", "items": left[:20]})
        await d.dress(*(r["items"] for r in rows))
        return {**yt_view(), "rows": rows, "trailer_park": park, "channels": channels, "playlists": playlists}

    @app.get("/api/youtube/lists")
    async def youtube_lists(place: Literal["home", "youtube"] = "home") -> dict[str, Any]:
        """The hand-picked lists for Home (or YouTube's tab): read from the box, no YouTube call."""
        rows = daemon().yt_lists.rows(place)
        await daemon().dress(*(r["items"] for r in rows))
        return {"rows": rows}

    @app.get("/api/youtube/park/{cid}/thumb")
    async def park_thumb(cid: str) -> Response:
        """A Trailer Park tile's picture: a trailer from the channel's own search (a redirect to it)."""
        if cid not in {c["id"] for c in TRAILER_CHANNELS}:
            raise HTTPException(404, "no such channel")
        thumb = await daemon().park_thumbs.find(cid)
        keep = 3600
        if not thumb:  # no trailer picture: a backdrop from the library, never a bare tile (James)
            with contextlib.suppress(Exception):
                await saver_pool()
                art = [x["backdrop"] for x in pool["lean"] + pool["rest"]]
                ids = [c["id"] for c in TRAILER_CHANNELS]
                thumb, keep = (art[ids.index(cid) * 7 % len(art)], 300) if art else (None, keep)
        if not thumb:
            return Response(status_code=404)
        return RedirectResponse(thumb, status_code=302, headers={"Cache-Control": f"max-age={keep}"})

    @app.get("/api/youtube/search")
    async def youtube_search(q: str = Query(..., min_length=2, max_length=200), newest: bool = False) -> dict[str, Any]:
        return {"items": await yt(daemon().youtube.search(q, 20, newest=newest))}

    @app.get("/api/youtube/about")
    async def youtube_about(title: str = Query(..., max_length=300), year: int | None = None,
                            kind: Literal["movie", "show"] = "movie") -> dict[str, Any]:
        """Trailers and reviews for a title page."""
        return {"items": await yt(daemon().youtube.for_title(title, year, kind))}

    @app.get("/api/youtube/person")
    async def youtube_person(name: str = Query(..., max_length=200)) -> dict[str, Any]:
        """Interviews and talk-show spots for a person page."""
        return {"items": await yt(daemon().youtube.for_person(name))}

    @app.get("/api/youtube/channel/{channel_id}")
    async def youtube_channel(channel_id: str = PathParam(pattern=r"^UC[A-Za-z0-9_-]{22}$")) -> dict[str, Any]:
        return {"items": await yt(daemon().youtube.channel(channel_id))}

    @app.get("/api/youtube/playlist/{playlist_id}")
    async def youtube_playlist(playlist_id: str = PathParam(pattern=r"^[A-Za-z0-9_-]{10,64}$")) -> dict[str, Any]:
        return {"items": await yt(daemon().youtube.playlist(playlist_id))}

    @app.post("/api/youtube/play")
    async def youtube_play(req: YouTubePlay) -> dict[str, Any]:
        d = daemon()
        d.park = None
        try:
            session = await d.play_youtube(req.id, req.video, row=RowQueue(req.queue, req.id) if req.queue else None)
        except Cancelled:
            raise HTTPException(409, "stopped before it started")
        except (MpvError, OSError) as e:
            log.warning("mpv didn't start: %s", e)
            raise HTTPException(503, "the player isn't available")
        return {"ok": True, "playing": session.snapshot()}

    @app.get("/api/youtube/later")
    async def youtube_later() -> dict[str, Any]:
        items = daemon().later.items()
        await daemon().dress(items)
        return {"items": items}

    @app.post("/api/youtube/later")
    async def youtube_later_add(req: YouTubePlay) -> dict[str, Any]:
        """MEH.'s own Watch later (Google lets no app add to YouTube's)."""
        d = daemon()
        d.later.add(req.video or {"source": "youtube", "id": req.id, "type": "video", "title": req.id})
        return {"ok": True, "saved": True}

    @app.delete("/api/youtube/later/{video_id}")
    async def youtube_later_remove(video_id: str) -> dict[str, Any]:
        daemon().later.remove(video_id)
        return {"ok": True, "saved": False}

    @app.get("/api/youtube/video/{video_id}")
    async def youtube_video_state(video_id: str) -> dict[str, Any]:
        """The player's YouTube buttons: liked? subscribed? saved?"""
        d = daemon()
        out: dict[str, Any] = {"saved": d.later.has(video_id), "signed_in": d.google.signed_in}
        picked = d.yt_lists.list_of(video_id)  # in a hand-picked row: the Star button
        out["list"] = str(picked.get("title") or picked["id"]) if picked else None
        out["starred"] = d.yt_lists.starred(video_id)
        s = d.session
        channel = (s.item.get("channel_id") if s and s.rating_key == video_id else None)
        if d.google.signed_in:
            with contextlib.suppress(NotSignedIn, httpx.HTTPError):
                out["rating"] = await d.google.rating(video_id)
                if channel:
                    out["subscribed"] = await d.google.subscription(channel) is not None
        return out

    @app.post("/api/youtube/video/{video_id}/star")
    async def youtube_star(video_id: str, req: YouTubeStar) -> dict[str, Any]:
        """Star a video in a hand-picked row: it leads that row (the latest starred first)."""
        d = daemon()
        picked = d.yt_lists.list_of(video_id)
        if not picked:
            raise HTTPException(404, "not in a hand-picked list")
        d.yt_lists.star(video_id, req.on)
        await d.events.broadcast({"type": "library"})  # Home and YouTube's tab show the new order
        return {"ok": True, "starred": req.on, "list": str(picked.get("title") or picked["id"])}

    @app.post("/api/youtube/video/{video_id}/rate")
    async def youtube_rate(video_id: str, req: YouTubeRate) -> dict[str, Any]:
        await google(daemon().google.rate(video_id, req.rating))
        return {"ok": True, "rating": req.rating}

    @app.post("/api/youtube/channel/{channel_id}/subscribe")
    async def youtube_subscribe(channel_id: str, req: YouTubeSubscribe) -> dict[str, Any]:
        await google(daemon().google.subscribe(channel_id, req.on))
        return {"ok": True, "subscribed": req.on}

    @app.get("/api/youtube/playlists")
    async def youtube_playlists() -> dict[str, Any]:
        return {"items": await google(daemon().google.playlists())}

    @app.post("/api/youtube/playlists/{playlist_id}")
    async def youtube_save_to(playlist_id: str, req: YouTubePlay) -> dict[str, Any]:
        await google(daemon().google.save_to(playlist_id, req.id))
        return {"ok": True}

    @app.get("/api/youtube/subscriptions")
    async def youtube_subscriptions() -> dict[str, Any]:
        return {"items": await google(daemon().google.subscriptions())}

    async def google_link(account: GoogleSignIn, event: str, view: Callable[[], dict[str, Any]]) -> dict[str, Any]:
        """Google's TV sign-in: a code to enter at google.com/device. `event` tells the UI how it went."""
        d = daemon()
        try:
            code = await account.start_link()
        except RuntimeError as e:
            raise HTTPException(409, str(e))
        except httpx.HTTPError as e:
            raise HTTPException(502, f"Google didn't answer: {e}")

        async def done(state: str) -> None:
            await d.events.broadcast({"type": event, "state": state, **view()})

        if event in d.google_links:
            d.google_links[event].cancel()
        d.google_links[event] = asyncio.create_task(account.wait_for_link(done), name=event)
        return code

    def google_unlink(account: GoogleSignIn, event: str) -> None:
        if task := daemon().google_links.pop(event, None):
            task.cancel()
        account.sign_out()

    @app.post("/api/youtube/link")
    async def youtube_link() -> dict[str, Any]:
        return await google_link(daemon().google, "youtube-link", yt_view)

    @app.delete("/api/youtube/link")
    async def youtube_unlink() -> dict[str, Any]:
        google_unlink(daemon().google, "youtube-link")
        return yt_view()

    # ---- send a movie to someone's Google Drive folder (mehd/drive.py) ------------------------

    def sender() -> Sender:
        s = daemon().sender
        if s is None:
            raise HTTPException(404, "sending isn't set up (MEH_SEND_TO)")
        return s

    def send_view() -> dict[str, Any]:
        s = daemon().sender
        return s.view() if s else {"available": False, "connected": False, "to": None, "folder": None, "account": None,
                                   "linking": False, "items": []}

    @app.get("/api/send")
    async def sends() -> dict[str, Any]:
        return send_view()

    @app.post("/api/send/link")
    async def send_link() -> dict[str, Any]:
        s = sender()

        def view() -> dict[str, Any]:
            s.start()  # what was waiting for a sign-in goes now
            return s.view()

        return await google_link(s.drive, "send-link", view)

    @app.delete("/api/send/link")
    async def send_unlink() -> dict[str, Any]:
        s = sender()
        await s.close()
        google_unlink(s.drive, "send-link")
        return s.view()

    @app.post("/api/send/{rating_key}")
    async def send_movie(rating_key: str = PathParam(pattern=r"^\d+$")) -> dict[str, Any]:
        s = sender()
        server()
        try:
            await s.send(rating_key)
        except NotSignedIn:
            raise HTTPException(403, "Connect Google Drive in Settings first.")
        except SendError as e:
            raise HTTPException(409, str(e))
        except httpx.HTTPError as e:
            log.warning("Google Drive didn't answer: %s", e)
            raise HTTPException(502, "Google Drive didn't answer.")
        return s.view()

    @app.delete("/api/send/{rating_key}")
    async def send_cancel(rating_key: str = PathParam(pattern=r"^\d+$")) -> dict[str, Any]:
        await sender().cancel(rating_key)
        return send_view()

    # ---- voice -------------------------------------------------------------------------------

    def voice_status() -> dict[str, Any]:
        d = daemon()
        key = d.prefs.get("talk_key")
        return {"available": d.voice.available, "understands": bool(d.settings.llm_url), "busy": d.voice.busy,
                "talk": {"key": key, "label": key_label(key), "learning": d.talk_button.learning}}

    # ---- the screensaver's backdrops (mehd/screensaver.py) ------------------------------------

    pool: dict[str, Any] = {"at": 0.0, "server": None, "lean": [], "rest": []}
    POOL_TTL_S = 30 * 60

    # ---- how smooth the UI is on the TV (nav/frames.ts) --------------------------------------

    frame_log: collections.deque[dict[str, Any]] = collections.deque(maxlen=100)

    @app.post("/api/debug/frames")
    async def debug_frames(f: Frames) -> dict[str, Any]:
        frame_log.append({"t": time.time(), **f.model_dump()})
        log.info("frames: %s%d keys (%d held), %d frames in %d ms, worst %.1f ms, %d dropped%s",
                 f"{f.screen}: " if f.screen else "", f.keys, f.repeats, f.frames, f.ms, f.worst_ms, f.dropped,
                 "" if f.animations else " (animations off)")
        return {"ok": True}

    @app.get("/api/debug/frames")
    async def debug_frames_seen() -> dict[str, Any]:
        return {"bursts": list(frame_log)}

    @app.get("/api/screensaver")
    async def screensaver_slides() -> dict[str, Any]:
        """Backdrops in the order to show them: what's new or unwatched, with a little of anything.
        Plex is asked again every half hour; each call shuffles afresh."""
        await saver_pool()
        return {"slides": screensaver.mix(pool["lean"], pool["rest"])}

    async def saver_pool() -> None:
        s = server()
        if pool["server"] is not s or time.monotonic() - pool["at"] > POOL_TTL_S:
            lean, rest = await screensaver.gather(s)
            pool.update(at=time.monotonic(), server=s, lean=lean, rest=rest)

    # ---- the TV's picture (through its own menu: mehd/tv/picture.py) --------------------------

    def picture_view() -> dict[str, Any]:
        p = daemon().picture
        if p is None:
            return {"available": False, "values": {}, "presets": {}, "busy": False}
        return {"available": True, "values": p.values, "presets": p.presets(), "busy": p.busy}

    @app.get("/api/tv/picture")
    async def tv_picture() -> dict[str, Any]:
        return picture_view()

    @app.post("/api/tv/picture")
    async def tv_picture_change(c: PictureChange) -> dict[str, Any]:
        d = daemon()
        p = d.picture
        if p is None:
            raise HTTPException(409, "There's no TV set up (MEH_TV_HOST).")
        try:
            if c.save_as:
                known = {k: v for k, v in p.values.items() if k in ("backlight", "brightness")}
                if not known:
                    raise HTTPException(409, "MEH. hasn't set the picture yet, so it doesn't know what to save.")
                d.prefs.update(tv_picture_presets={**(d.prefs.get("tv_picture_presets") or {}), c.save_as: known})
            elif c.preset:
                await p.preset(c.preset)
            elif c.step:
                await p.step(c.step, c.delta)
            else:
                await p.set(backlight=c.backlight, brightness=c.brightness, screen=c.screen)
        except NotOnInput as e:
            raise HTTPException(409, "The TV isn't on MEH.'s input.") from e
        except ValueError as e:
            raise HTTPException(400, str(e)) from e
        except httpx.HTTPError as e:
            raise HTTPException(502, f"The TV didn't answer: {e}") from e
        return picture_view()

    @app.get("/api/voice")
    async def voice_get() -> dict[str, Any]:
        return voice_status()

    @app.post("/api/voice/listen")
    async def voice_listen() -> dict[str, Any]:
        """The UI's Talk: listen until the speaking stops (or Talk is pressed again)."""
        await daemon().voice.press(hands_free=True)
        return voice_status()

    @app.post("/api/voice/stop")
    async def voice_stop() -> dict[str, Any]:
        await daemon().voice.stop()
        return voice_status()

    @app.post("/api/voice/say")
    async def voice_say(req: VoiceSay) -> dict[str, Any]:
        """Act on words as if they'd been said (typed tests, and the demo)."""
        return await daemon().voice.say(req.text)

    @app.post("/api/player/who")
    async def player_who() -> dict[str, Any]:
        """Who's on screen: the picture, the cast and the lines just said, to the vision model.
        The answer shows (and is said) like a voice answer."""
        d = daemon()
        if not d.settings.llm_url:
            raise HTTPException(409, "no LLM (MEH_LLM_URL)")
        knowledge = d.voice.act.knowledge
        return await d.voice.ask("Who's on screen?", "Looking at the screen…",
                                 lambda: knowledge.on_screen(d.settings.llm_url, d.settings.llm_model))

    @app.post("/api/voice/hear")
    async def voice_hear(request: Request) -> dict[str, Any]:
        """Act on a recording (a WAV body), as if it had come from the mic."""
        d = daemon()
        if not d.voice.available:
            raise HTTPException(409, "no speech-to-text server (MEH_STT_URL)")
        body = await request.body()
        if not body.startswith(b"RIFF") or len(body) > 5_000_000:
            raise HTTPException(400, "send a WAV file")
        return await d.voice.hear(body)

    @app.post("/api/voice/learn")
    async def voice_learn() -> dict[str, Any]:
        daemon().talk_button.learn()
        return voice_status()

    @app.delete("/api/voice/learn")
    async def voice_learn_cancel() -> dict[str, Any]:
        await daemon().talk_button.cancel_learn()
        return voice_status()

    @app.delete("/api/voice/key")
    async def voice_key_clear() -> dict[str, Any]:
        d = daemon()
        d.prefs.update(talk_key=None)
        d.talk_button.bind(None)
        return voice_status()

    # ---- Match check -------------------------------------------------------------------------

    def matchcheck() -> MatchCheck:
        m = daemon().matchcheck
        if m is None:
            raise HTTPException(409, "Plex is not linked")
        return m

    @app.get("/api/matchcheck")
    async def match_report() -> dict[str, Any]:
        return {**matchcheck().report(), "autofix": daemon().prefs.get("match_autofix")}

    @app.post("/api/matchcheck/run")
    async def match_run(full: bool = False) -> dict[str, Any]:
        m = matchcheck()
        if not m.running:
            task = asyncio.create_task(m.run(full=full), name="match-check-now")
            background.add(task)
            task.add_done_callback(background.discard)
        return {"ok": True, "running": True}

    @app.post("/api/matchcheck/{item_id}/fix")
    async def match_fix(item_id: str) -> dict[str, Any]:
        m = matchcheck()
        f = next((x for x in m.report()["findings"] if x["id"] == item_id), None)
        if f is None:
            raise HTTPException(404, "no such finding")
        if not f.get("want"):
            raise HTTPException(409, "nothing to fix it to: use Fix match")
        if not await m.fix(f):
            raise HTTPException(502, "Plex didn't take the fix")
        return {"ok": True, "fixed": item_id}

    @app.post("/api/matchcheck/{item_id}/dismiss")
    async def match_dismiss(item_id: str) -> dict[str, Any]:
        matchcheck().dismiss(item_id)
        return {"ok": True}

    @app.patch("/api/matchcheck")
    async def match_settings(body: dict[str, bool]) -> dict[str, Any]:
        if "autofix" in body:
            daemon().prefs.update(match_autofix=bool(body["autofix"]))
        return await match_report()

    @app.get("/api/trailerpark")
    async def park_channels() -> dict[str, Any]:
        return {"channels": TRAILER_CHANNELS}

    @app.post("/api/trailerpark")
    async def park_start(req: ParkStart) -> dict[str, Any]:
        d = daemon()
        if req.channel not in {c["id"] for c in TRAILER_CHANNELS}:
            raise HTTPException(404, f"no Trailer Park channel {req.channel!r}")
        try:
            session = await d.start_park(req.channel)
        except Cancelled:
            raise HTTPException(409, "stopped before it started")
        except LookupError as e:
            raise HTTPException(404, str(e))
        except RuntimeError as e:
            log.warning("Trailer Park: %s", e)
            raise HTTPException(502, "YouTube didn't answer")
        except (MpvError, OSError) as e:
            log.warning("mpv didn't start: %s", e)
            raise HTTPException(503, "the player isn't available")
        return {"ok": True, "playing": session.snapshot()}

    @app.post("/api/trailerpark/skip")
    async def park_skip() -> dict[str, Any]:
        """On to the next trailer (the end of this one: the next starts as it would anyway)."""
        d = daemon()
        if not d.park or not d.session or d.session.ended:
            raise HTTPException(409, "Trailer Park isn't playing")
        await d.mpv.seek(100, "absolute-percent")
        return {"ok": True}

    # ---- playback ----------------------------------------------------------------------------

    @app.post("/api/play")
    async def play(req: PlayRequest) -> dict[str, Any]:
        d = daemon()
        if req.source != "plex":
            raise HTTPException(400, f"unknown source {req.source!r}")
        server()  # 409 when Plex isn't linked
        try:
            session = await d.play(req.id, resume=req.resume)
        except Cancelled:
            raise HTTPException(409, "stopped before it started")
        except LookupError as e:
            raise HTTPException(404, str(e))
        except (MpvError, OSError) as e:
            log.warning("mpv didn't start: %s", e)
            raise HTTPException(503, "the player isn't available")
        return {"ok": True, "playing": session.snapshot()}

    def active_session() -> PlaybackSession:
        s = daemon().session
        if s is None or s.ended:
            raise HTTPException(409, "nothing is playing")
        return s

    @app.get("/api/player")
    async def player_status() -> dict[str, Any]:
        s = daemon().session
        return {"playing": s.snapshot() if s and not s.ended else None}

    @app.get("/api/player/tracks")
    async def player_tracks() -> dict[str, Any]:
        return await active_session().tracks()

    @app.post("/api/player/tracks")
    async def player_set_track(req: TrackRequest) -> dict[str, Any]:
        s = active_session()
        try:
            await s.set_track(req.kind, req.id)
        except ValueError as e:
            raise HTTPException(400, str(e))
        except MpvError as e:
            raise HTTPException(409, f"mpv refused the track: {e}")
        return await s.tracks()

    @app.get("/api/player/thumb")
    async def player_thumb(at: int = Query(ge=0)):
        """The scrub bar's preview picture at `at` ms in the playing file."""
        s = active_session()
        if not s.thumbs or not s.part_id:
            raise HTTPException(404, "no preview thumbnails for this file")
        r = await server().preview_thumb(s.part_id, at)
        if r is None:
            raise HTTPException(404, "no preview thumbnail there")
        return Response(r.content, media_type=r.headers.get("content-type", "image/jpeg"),
                        headers={"Cache-Control": "private, max-age=3600"})

    @app.post("/api/player/seek")
    async def player_seek(req: SeekRequest) -> dict[str, Any]:
        """The scrub bar: jump to a spot."""
        active_session()
        await daemon().mpv.seek(req.position_ms / 1000, "absolute")
        return {"ok": True}

    @app.post("/api/player/{action}")
    async def player_action(action: str) -> dict[str, Any]:
        d = daemon()
        if action == "pause":
            active_session()
            await d.mpv.toggle_pause()
        elif action == "stop":
            await d.stop_playback()
        elif m := re.fullmatch(r"(back|fwd)(\d{1,3})", action):  # back5, fwd30, ...
            active_session()
            step = int(m[2])
            await d.mpv.seek(-step if m[1] == "back" else step)
        elif action == "skip":  # Skip intro / Skip credits
            return {"ok": await active_session().skip()}
        elif action in ("next", "previous"):  # the next or previous episode, or video in its row
            active_session()
            item = await d.skip_to(1 if action == "next" else -1)
            return {"ok": item is not None, "item": item}
        elif action == "front":  # back to the video from MEH.'s player screen
            active_session()
            return {"ok": await d.show("mpv")}
        else:
            raise HTTPException(404, f"unknown action {action!r}")
        return {"ok": True}

    @app.post("/api/deploy/hold")
    async def deploy_hold() -> dict[str, Any]:
        """deploy/push.sh, before it restarts anything: stop what's playing and note it."""
        return {"held": await daemon().hold_for_deploy()}

    @app.post("/api/deploy/resume")
    async def deploy_resume() -> dict[str, Any]:
        """deploy/push.sh, once the new build is up: play it again from where it was."""
        try:
            return {"resumed": await daemon().resume_after_deploy()}
        except (Cancelled, LookupError, MpvError, OSError) as e:
            log.warning("didn't play again after the deploy: %s", e)
            return {"resumed": None, "error": str(e) or type(e).__name__}

    # ---- settings and the test switch --------------------------------------------------------

    def settings_view() -> dict[str, Any]:
        d = daemon()
        prefs = d.prefs.all()
        key = prefs["switch_key"]
        return {
            "taglines": prefs["taglines"],
            "subtitle_languages": prefs["subtitle_languages"],
            "menu": prefs["menu"],
            "match_frame_rate": prefs["match_frame_rate"],
            "audio_passthrough": prefs["audio_passthrough"],
            "audio_channels": prefs["audio_channels"],
            "sponsorblock": prefs["sponsorblock"],
            "youtube_autoplay": prefs["youtube_autoplay"],
            "screensaver": prefs["screensaver"],
            "screensaver_minutes": prefs["screensaver_minutes"],
            "screensaver_opens": prefs["screensaver_opens"],
            "animations": prefs["animations"],
            "held_pace": prefs["held_pace"],
            "switch": {"key": key, "label": key_label(key), "learning": d.switch_button.learning},
            # Games in the menu: Steam installed and turned on in Settings (James)
            "games": {"enabled": prefs["games"], "installed": d.steam.installed, "installing": d.steam_installing},
            # a game controller as the remote (and turning one on wakes the TV)
            "pad": {"enabled": prefs["pad_remote"], "connected": d.pad.connected},
            # the voice reply said out loud (MEH_TTS_URL)
            "spoken_replies": {"enabled": prefs["spoken_replies"], "available": d.speaker is not None},
            # the TV on its own (mehd/tv/auto.py)
            "tv_sleep_minutes": prefs["tv_sleep_minutes"],
            "night_dim": prefs["night_dim"],
        }

    @app.get("/api/settings")
    async def get_settings() -> dict[str, Any]:
        return settings_view()

    @app.post("/api/system/reboot")
    async def system_reboot() -> dict[str, Any]:
        """Settings > System > Reboot (James: "Probably need a reboot the PC option"). Whatever is
        playing stops first, so Plex keeps its resume point; the box comes back to MEH. by itself."""
        d = daemon()
        if not d.settings.allow_reboot:
            raise HTTPException(409, "rebooting isn't allowed here")
        if d.session is not None and not d.session.ended:
            with contextlib.suppress(Exception):
                await d.session.end()
        log.warning("reboot asked for from the UI")
        await d.events.broadcast({"type": "rebooting"})
        d.spawn(reboot_box(), "reboot")
        return {"ok": True}

    @app.post("/api/steam/install")
    async def steam_install() -> dict[str, Any]:
        """Settings > Games, turned on where Steam isn't installed, once he says yes: install it
        (Flathub, a few minutes), then Games is on."""
        d = daemon()
        if d.steam.installed:
            d.prefs.update(games=True)
            await d.events.broadcast({"type": "settings", **settings_view()})
            return {"state": "installed"}
        if d.steam_installing:
            return {"state": "installing"}

        async def step(label: str) -> None:
            d.steam_installing = label
            await d.events.broadcast({"type": "steam-install", "state": "installing", "step": label})
            await d.events.broadcast({"type": "settings", **settings_view()})

        async def run() -> None:
            try:
                await d.steam.install(step)
                d.prefs.update(games=True)
                log.info("Steam installed")
                result: dict[str, Any] = {"type": "steam-install", "state": "done"}
            except Exception as e:
                log.warning("Steam install failed: %s", e)
                result = {"type": "steam-install", "state": "failed", "error": str(e)}
            d.steam_installing = None
            await d.events.broadcast(result)
            await d.events.broadcast({"type": "settings", **settings_view()})

        d.steam_installing = "Starting"
        d.spawn(run(), "steam-install")
        return {"state": "installing"}

    @app.get("/api/steam/games")
    async def steam_games() -> dict[str, Any]:
        """The Games page: his installed games, the one played last first; and the games on his
        other PCs that Steam can stream from them, the PCs that are up first (mehd/remoteplay.py)."""
        d = daemon()
        if not d.steam.installed:
            raise HTTPException(404, "Steam isn't installed")
        root = steamlib.find_root()
        games = await asyncio.to_thread(steamlib.games, root) if root else []
        hosts: list[dict[str, Any]] = []
        if root:
            try:
                hosts = await remoteplay.hosts(root, d.http, d.steam_names, {g["appid"] for g in games})
            except Exception as e:
                log.warning("games on other PCs: %s", e)
        return {"items": [steamlib.item(g) for g in games], "hosts": hosts,
                "signed_in": bool(root) and await asyncio.to_thread(steamlib.signed_in, root)}

    @app.post("/api/steam/games/{appid}")
    async def steam_play(appid: int) -> dict[str, Any]:
        d = daemon()
        if not d.steam.installed:
            raise HTTPException(404, "Steam isn't installed")
        return {"launched": await d.play_game(appid)}

    @app.get("/api/steam/art/{appid}/{kind}")
    async def steam_art(appid: int, kind: str) -> Response:
        """A game's art: Steam's library cache, else Steam's CDN (kept, and a miss remembered a day)."""
        if kind not in steamlib.ART:
            raise HTTPException(404)
        d = daemon()
        root = steamlib.find_root()
        if root and (p := await asyncio.to_thread(steamlib.local_art, root, appid, kind)):
            return FileResponse(p, headers={"Cache-Control": "max-age=86400"})
        cache = d.settings.state_dir / "steam-art"
        file = steamlib.ART[kind]
        kept = cache / f"{appid}_{file}"
        miss = cache / f"{appid}_{file}.none"
        if kept.exists():
            return FileResponse(kept, headers={"Cache-Control": "max-age=86400"})
        if miss.exists() and time.time() - miss.stat().st_mtime < 86400:
            raise HTTPException(404)
        cache.mkdir(parents=True, exist_ok=True)
        for url in steamlib.CDN:
            try:
                r = await d.http.get(url.format(appid=appid, file=file))
            except httpx.HTTPError:
                continue
            if r.status_code == 200 and r.headers.get("content-type", "").startswith("image/") and r.content:
                kept.write_bytes(r.content)
                return FileResponse(kept, headers={"Cache-Control": "max-age=86400"})
        miss.touch()
        raise HTTPException(404)

    @app.get("/api/steam")
    async def steam_status() -> dict[str, Any]:
        s = daemon().steam
        return {"installed": s.installed, "active": s.active}

    @app.post("/api/steam")
    async def steam_open() -> dict[str, Any]:
        """Games: Big Picture on the TV. Its "Exit to desktop" (or quitting Steam) brings MEH. back."""
        try:
            return {"opened": await daemon().open_steam()}
        except LookupError as e:
            raise HTTPException(404, str(e)) from e

    @app.patch("/api/settings")
    async def patch_settings(patch: SettingsPatch) -> dict[str, Any]:
        d = daemon()
        values = patch.model_dump(exclude_unset=True)
        if "taglines" in values and values["taglines"] is not None:
            d.prefs.update(taglines=values["taglines"])
        for k in ("menu", "match_frame_rate", "audio_passthrough", "audio_channels", "sponsorblock", "youtube_autoplay",
                  "screensaver", "screensaver_minutes", "screensaver_opens", "animations", "held_pace", "tv_sleep_minutes", "night_dim"):
            if values.get(k) is not None:
                d.prefs.update(**{k: values[k]})
        if values.get("spoken_replies") is not None:
            d.prefs.update(spoken_replies=values["spoken_replies"])
            if values["spoken_replies"]:
                d.speak("Spoken replies are on.")
            else:
                d.hush()
        if values.get("pad_remote") is not None:
            d.prefs.update(pad_remote=values["pad_remote"])
            if values["pad_remote"] and d.run_background:
                d.pad.start()
            elif not values["pad_remote"]:
                await d.pad.stop()
        if values.get("games") is not None:
            if values["games"] and not d.steam.installed:
                raise HTTPException(409, "Steam isn't installed: POST /api/steam/install")
            d.prefs.update(games=values["games"])
        if "switch_key" in values:
            code = values["switch_key"]
            if code is not None and is_reserved(code):
                raise HTTPException(400, f"{key_label(code)} is already used by the remote")
            d.prefs.update(switch_key=code)
            d.switch_button.bind(code)
        view = settings_view()
        await d.events.broadcast({"type": "settings", **view})
        return view

    @app.get("/api/switch")
    async def switch_status() -> dict[str, Any]:
        d = daemon()
        return {**await asyncio.to_thread(d.switcher.status), "key": d.prefs.get("switch_key"),
                "label": key_label(d.prefs.get("switch_key"))}

    @app.post("/api/switch")
    async def switch_flip() -> dict[str, Any]:
        return {"front": await daemon().flip()}

    @app.post("/api/switch/learn")
    async def switch_learn() -> dict[str, Any]:
        daemon().switch_button.learn()
        return settings_view()

    @app.delete("/api/switch/learn")
    async def switch_learn_cancel() -> dict[str, Any]:
        await daemon().switch_button.cancel_learn()
        return settings_view()

    # ---- events ------------------------------------------------------------------------------

    @app.websocket("/api/events")
    async def events(ws: WebSocket) -> None:
        await ws.accept()
        hub = daemon().events
        hub.sockets.add(ws)
        try:
            while True:
                await ws.receive_text()  # keepalive; the UI doesn't send commands here yet
        except WebSocketDisconnect:
            pass
        finally:
            hub.sockets.discard(ws)

    # ---- the UI ------------------------------------------------------------------------------

    if settings.ui_dir and settings.ui_dir.is_dir():
        app.mount("/", StaticFiles(directory=settings.ui_dir, html=True), name="ui")
    else:
        @app.get("/")
        async def no_ui() -> dict[str, str]:
            return {"ui": "not built; run `make ui` or use the Vite dev server"}

    return app
