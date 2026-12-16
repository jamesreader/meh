"""HTTP + WebSocket API for the UI, and the static UI itself."""

import asyncio
import logging
from contextlib import asynccontextmanager
from typing import Any

import httpx
from fastapi import FastAPI, HTTPException, Query, WebSocket, WebSocketDisconnect
from fastapi.responses import Response
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

from . import __version__
from .config import Settings
from .player import Mpv
from .playback import PlaybackSession
from .plex import (
    ClientIdentity,
    Pin,
    PlexAccount,
    PlexServer,
    is_allowed_image_path,
    normalize_item,
    poll_pin,
)
from .state import StateStore
from .tv import RokuTV

log = logging.getLogger(__name__)


class PlayRequest(BaseModel):
    source: str = "plex"
    id: str
    resume: bool = True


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


class Daemon:
    """Everything the routes share. Built in the app lifespan."""

    def __init__(self, settings: Settings, transport: httpx.AsyncBaseTransport | None = None):
        self.settings = settings
        self.state = StateStore(settings.state_dir)
        self.http = httpx.AsyncClient(transport=transport, timeout=10, follow_redirects=True)
        self.identity = ClientIdentity(client_id=self.state.client_id(), device_name=settings.device_name)
        self.account = PlexAccount(self.http, self.identity)
        self.server: PlexServer | None = None
        self.server_name: str | None = None
        self.pending_pin: Pin | None = None
        self.link_task: asyncio.Task | None = None
        self.events = Hub()
        self.mpv = Mpv(settings.mpv_socket, settings.mpv_bin, settings.mpv_args)
        self.session: PlaybackSession | None = None
        self.tv = RokuTV(self.http, settings.tv_host) if settings.tv_host else None

    async def restore(self) -> None:
        token = self.state.get("plex_token")
        url = self.settings.plex_server_url or self.state.get("plex_server_url")
        server_token = self.state.get("plex_server_token") or token
        if token and url:
            self.server = PlexServer(self.http, url, server_token, self.identity)
            self.server_name = self.state.get("plex_server_name")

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

    async def run_link(self, pin: Pin) -> None:
        try:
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
        if self.link_task:
            self.link_task.cancel()
        if self.session:
            await self.session.end()
        await self.mpv.close()
        await self.http.aclose()


def create_app(settings: Settings, transport: httpx.AsyncBaseTransport | None = None) -> FastAPI:
    @asynccontextmanager
    async def lifespan(app: FastAPI):
        d = Daemon(settings, transport)
        await d.restore()
        app.state.d = d
        yield
        await d.close()

    app = FastAPI(title="marqueed", version=__version__, lifespan=lifespan)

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

    @app.get("/api/plex/sections")
    async def plex_sections() -> dict[str, Any]:
        return {"sections": await server().sections()}

    @app.get("/api/plex/sections/{section_id}/items")
    async def plex_section_items(section_id: str, start: int = 0, size: int = Query(60, le=200)):
        return await server().section_items(section_id, start, size)

    @app.get("/api/plex/items/{rating_key}")
    async def plex_item(rating_key: str) -> dict[str, Any]:
        meta = await server().metadata(rating_key)
        if not meta:
            raise HTTPException(404, "not found")
        return normalize_item(meta)

    @app.get("/api/plex/items/{rating_key}/children")
    async def plex_children(rating_key: str) -> dict[str, Any]:
        return {"items": await server().children(rating_key)}

    @app.get("/api/plex/search")
    async def plex_search(q: str = Query(..., min_length=1)) -> dict[str, Any]:
        return {"hubs": await server().search(q)}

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

    # ---- playback ----------------------------------------------------------------------------

    @app.post("/api/play")
    async def play(req: PlayRequest) -> dict[str, Any]:
        d = daemon()
        if req.source != "plex":
            raise HTTPException(400, f"unknown source {req.source!r}")
        if d.session:
            await d.session.end()
        d.session = PlaybackSession(d.mpv, server(), d.events.broadcast)
        await d.session.start(req.id, resume=req.resume)
        return {"ok": True, "playing": d.session.snapshot()}

    @app.post("/api/player/{action}")
    async def player_action(action: str) -> dict[str, Any]:
        d = daemon()
        if action == "pause":
            await d.mpv.toggle_pause()
        elif action == "stop":
            if d.session:
                await d.session.end()
                d.session = None
        elif action in ("back30", "fwd30"):
            await d.mpv.seek(-30 if action == "back30" else 30)
        else:
            raise HTTPException(404, f"unknown action {action!r}")
        return {"ok": True}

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
