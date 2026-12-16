"""Settings from environment variables. Hardware specifics live here, not in the core."""

import os
import socket
from dataclasses import dataclass, field
from pathlib import Path


def _env(name: str, default: str) -> str:
    return os.environ.get(name, default)


@dataclass(frozen=True)
class Settings:
    host: str = "127.0.0.1"
    port: int = 8765
    state_dir: Path = Path.home() / ".local" / "state" / "marquee"
    ui_dir: Path | None = None
    device_name: str = field(default_factory=socket.gethostname)
    # Optional fixed server URL (e.g. http://127.0.0.1:32400); otherwise chosen from plex.tv resources.
    plex_server_url: str | None = None
    tv_host: str | None = None
    mpv_bin: str = "mpv"
    mpv_args: tuple[str, ...] = ()
    mpv_socket: Path = Path(os.environ.get("XDG_RUNTIME_DIR", "/tmp")) / "marquee-mpv.sock"

    @classmethod
    def from_env(cls) -> "Settings":
        repo_ui = Path(__file__).resolve().parents[2] / "frontend" / "dist"
        ui = _env("MARQUEE_UI_DIR", str(repo_ui))
        return cls(
            host=_env("MARQUEE_HOST", "127.0.0.1"),
            port=int(_env("MARQUEE_PORT", "8765")),
            state_dir=Path(_env("MARQUEE_STATE_DIR", str(cls.state_dir))).expanduser(),
            ui_dir=Path(ui) if ui else None,
            device_name=_env("MARQUEE_DEVICE_NAME", socket.gethostname()),
            plex_server_url=os.environ.get("MARQUEE_PLEX_SERVER") or None,
            tv_host=os.environ.get("MARQUEE_TV_HOST") or None,
            mpv_bin=_env("MARQUEE_MPV", "mpv"),
            mpv_args=tuple(os.environ.get("MARQUEE_MPV_ARGS", "").split()),
        )
