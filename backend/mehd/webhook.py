"""The webhook-only listener: Radarr and Sonarr tell mehd about an import the moment it happens.

mehd's API stays on 127.0.0.1. This second app listens where MEH_WEBHOOK_LISTEN says (the LAN,
for Radarr and Sonarr on another box) and serves one thing: POST /api/reclinarr/webhook, and only
with MEH_WEBHOOK_TOKEN, as the Basic auth password (Radarr and Sonarr's Webhook username and
password) or an X-MEH-Token header. Anything else: 401 or 404, with nothing in the body.
"""

import asyncio
import base64
import binascii
import hmac
import logging
from collections.abc import Callable
from typing import Any

from fastapi import FastAPI, Request, Response

log = logging.getLogger(__name__)

PATH = "/api/reclinarr/webhook"


def authorized(request: Request, token: str) -> bool:
    """The token, compared in constant time; the Basic auth username doesn't matter."""
    want = token.encode()
    header = request.headers.get("x-meh-token")
    if header is not None:
        return hmac.compare_digest(header.encode(), want)
    auth = request.headers.get("authorization", "")
    if not auth[:6].lower() == "basic ":
        return False
    try:
        _user, _, password = base64.b64decode(auth[6:].strip(), validate=True).partition(b":")
    except (binascii.Error, ValueError):
        return False
    return hmac.compare_digest(password, want)


def create_webhook_app(handle: Callable[[dict[str, Any]], None], token: str) -> FastAPI:
    """`handle` gets the payload of an authorized webhook (it must not block)."""
    app = FastAPI(docs_url=None, redoc_url=None, openapi_url=None)

    @app.post(PATH)
    async def webhook(request: Request) -> Response:
        if not authorized(request, token):
            return Response(status_code=401)
        try:
            payload = await request.json()
        except ValueError:
            return Response(status_code=400)
        if not isinstance(payload, dict):
            return Response(status_code=400)
        log.info("webhook: %s %s from %s", payload.get("eventType"),
                 (payload.get("movie") or payload.get("series") or {}).get("title", ""), payload.get("instanceName", "?"))
        handle(payload)
        return Response(status_code=204)

    @app.api_route("/{rest:path}", methods=["GET", "POST", "PUT", "PATCH", "DELETE", "HEAD", "OPTIONS"])
    async def nothing_else(rest: str) -> Response:
        return Response(status_code=404)

    return app


def split_listen(listen: str) -> tuple[str, int]:
    """'0.0.0.0:8766' (or '[::]:8766', or just '8766') as host and port."""
    host, _, port = listen.rpartition(":")
    return (host.strip("[]") or "0.0.0.0"), int(port)


async def serve_both(main: FastAPI, settings: Any) -> None:
    """mehd's API, and the webhook listener beside it when it's configured."""
    import uvicorn

    servers = [uvicorn.Server(uvicorn.Config(main, host=settings.host, port=settings.port, log_level="info"))]
    if settings.webhook_listen and settings.webhook_token:
        host, port = split_listen(settings.webhook_listen)

        def handle(payload: dict[str, Any]) -> None:
            main.state.d.webhook(payload)

        hook = create_webhook_app(handle, settings.webhook_token)
        servers.append(uvicorn.Server(uvicorn.Config(hook, host=host, port=port, log_level="info", lifespan="off")))
        log.info("webhook listener on %s:%s", host, port)
    elif settings.webhook_listen:
        log.warning("MEH_WEBHOOK_LISTEN is set but MEH_WEBHOOK_TOKEN isn't: no webhook listener")
    await asyncio.gather(*(s.serve() for s in servers))
