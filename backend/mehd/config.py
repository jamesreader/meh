"""Settings from environment variables. Hardware specifics live here, not in the core."""

import os
import socket
from dataclasses import dataclass, field
from pathlib import Path

from .steam import find_command as find_steam


def _env(name: str, default: str) -> str:
    return os.environ.get(name, default)


@dataclass(frozen=True)
class Settings:
    host: str = "127.0.0.1"
    port: int = 8765
    state_dir: Path = Path.home() / ".local" / "state" / "meh"
    ui_dir: Path | None = None
    device_name: str = field(default_factory=socket.gethostname)
    # Optional fixed server URL (e.g. http://127.0.0.1:32400); otherwise chosen from plex.tv resources.
    plex_server_url: str | None = None
    tv_host: str | None = None
    mpv_bin: str = "mpv"
    mpv_args: tuple[str, ...] = ()
    mpv_socket: Path = Path(os.environ.get("XDG_RUNTIME_DIR", "/tmp")) / "meh-mpv.sock"
    # The native shell's embedded mpv (shell/); used instead of our own mpv whenever it answers.
    shell_socket: Path | None = Path(os.environ.get("XDG_RUNTIME_DIR", "/tmp")) / "meh-shell-mpv.sock"
    # Only read key devices whose name starts with this (e.g. the remote's dongle); None = any keys.
    remote_name: str | None = None
    # Reclinarr (optional): Radarr and Sonarr base URLs and API keys, from ~/.config/meh/env only
    radarr_url: str | None = None
    radarr_key: str | None = None
    sonarr_url: str | None = None
    sonarr_key: str | None = None
    # Bazarr (optional): fetches a movie's subtitles for scene search when it has none as text
    bazarr_url: str | None = None
    bazarr_key: str | None = None
    tvmaze: bool = True  # episode summaries from TVmaze (free, no key) to help pick an episode
    subtitle_files: bool = False  # copy built-in text subtitles out beside the videos (the media host only)
    google_client_id: str | None = None  # YouTube and Drive sign-in: James's own OAuth client ("TVs and Limited Input")
    google_client_secret: str | None = None
    send_to: str | None = None  # send a movie to someone's Google Drive folder: who ("Dad"); None = no Send button
    send_folder: str = "From MEH."  # the name of the folder MEH. makes for it (move or rename it as you like)
    send_mbps: float | None = None  # upload no faster than this (Mbit/s); None = as fast as it goes
    llm_url: str | None = None  # the local LLM (OpenAI-style, e.g. LiteLLM's /v1): Match check's second opinion, voice intent
    llm_model: str = "default"
    stt_url: str | None = None  # speech to text, OpenAI-style /v1 (Granite Speech on the home LLM box)
    voice_mic: str | None = None  # the mic: a PipeWire node name (or ALSA device); unset = the default source
    tts_url: str | None = None  # spoken replies: OpenAI-style /v1 with /audio/speech (Drama 3 on the home LLM box)
    tts_model: str = "drama-3"
    tts_style: str = ""  # a stage direction before each reply, for Drama 3 ("[calm female voice]")
    tts_voice: Path | None = None  # a clip to clone the voice from, with its transcript beside it as .txt
    voice_household: str | None = None  # who lives with the TV, for the voice agent ("Sam and Alex"); kept off the repo
    # Radarr/Sonarr webhooks: a second listener (e.g. 0.0.0.0:8766) that serves only the webhook,
    # and only to requests carrying the token. Without a token it doesn't start.
    # Steam Big Picture (Games in the menu): the command that runs Steam; empty = no Games. from_env
    # takes MEH_STEAM_CMD, else finds Flathub's Steam or `steam`.
    steam_cmd: tuple[str, ...] = ()
    # Settings > System > Reboot reboots this machine: only a real run (from_env), never a test's Settings
    allow_reboot: bool = False
    webhook_listen: str | None = None
    webhook_token: str | None = field(default=None, repr=False)

    @classmethod
    def from_env(cls) -> "Settings":
        repo_ui = Path(__file__).resolve().parents[2] / "frontend" / "dist"
        ui = _env("MEH_UI_DIR", str(repo_ui))
        return cls(
            host=_env("MEH_HOST", "127.0.0.1"),
            port=int(_env("MEH_PORT", "8765")),
            state_dir=Path(_env("MEH_STATE_DIR", str(cls.state_dir))).expanduser(),
            ui_dir=Path(ui) if ui else None,
            device_name=_env("MEH_DEVICE_NAME", socket.gethostname()),
            plex_server_url=os.environ.get("MEH_PLEX_SERVER") or None,
            tv_host=os.environ.get("MEH_TV_HOST") or None,
            mpv_bin=_env("MEH_MPV", "mpv"),
            mpv_args=tuple(os.environ.get("MEH_MPV_ARGS", "").split()),
            shell_socket=Path(_env("MEH_SHELL_SOCKET", str(cls.shell_socket))),
            remote_name=os.environ.get("MEH_REMOTE_NAME") or None,
            radarr_url=os.environ.get("MEH_RADARR_URL") or None,
            radarr_key=os.environ.get("MEH_RADARR_KEY") or None,
            sonarr_url=os.environ.get("MEH_SONARR_URL") or None,
            sonarr_key=os.environ.get("MEH_SONARR_KEY") or None,
            bazarr_url=os.environ.get("MEH_BAZARR_URL") or None,
            bazarr_key=os.environ.get("MEH_BAZARR_KEY") or None,
            tvmaze=os.environ.get("MEH_TVMAZE", "1") != "0",
            subtitle_files=os.environ.get("MEH_SUBTITLE_FILES", "0") == "1",
            google_client_id=os.environ.get("MEH_GOOGLE_CLIENT_ID") or None,
            google_client_secret=os.environ.get("MEH_GOOGLE_CLIENT_SECRET") or None,
            send_to=os.environ.get("MEH_SEND_TO") or None,
            send_folder=os.environ.get("MEH_SEND_FOLDER") or "From MEH.",
            send_mbps=float(os.environ.get("MEH_SEND_MBPS") or 0) or None,
            llm_url=os.environ.get("MEH_LLM_URL") or None,
            llm_model=os.environ.get("MEH_LLM_MODEL") or "default",
            steam_cmd=tuple(find_steam() or ()),
            allow_reboot=os.environ.get("MEH_ALLOW_REBOOT", "1") != "0",
            webhook_listen=os.environ.get("MEH_WEBHOOK_LISTEN") or None,
            webhook_token=os.environ.get("MEH_WEBHOOK_TOKEN") or None,
            stt_url=os.environ.get("MEH_STT_URL") or None,
            voice_mic=os.environ.get("MEH_VOICE_MIC") or None,
            voice_household=os.environ.get("MEH_VOICE_HOUSEHOLD") or None,
            tts_url=os.environ.get("MEH_TTS_URL") or None,
            tts_model=os.environ.get("MEH_TTS_MODEL") or "drama-3",
            tts_style=os.environ.get("MEH_TTS_STYLE") or "",
            tts_voice=Path(os.environ["MEH_TTS_VOICE"]).expanduser() if os.environ.get("MEH_TTS_VOICE") else None,
        )
