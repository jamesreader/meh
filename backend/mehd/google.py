"""Google's TV-style sign-in (the device flow), for YouTube and for Google Drive.

MEH. shows "go to google.com/device and enter ABCD-EFGH", James types it on his phone, and MEH. gets
a refresh token. That needs an OAuth client of type "TVs and Limited Input devices" from his own
Google Cloud project (MEH_GOOGLE_CLIENT_ID / MEH_GOOGLE_CLIENT_SECRET in ~/.config/meh/env). Each
use signs in on its own, with its own scope and token; the tokens stay in state.json (0600) and
never reach the UI.
"""

import asyncio
import logging
import time
from collections.abc import Awaitable, Callable
from typing import Any

import httpx

log = logging.getLogger(__name__)

DEVICE_URL = "https://oauth2.googleapis.com/device/code"
TOKEN_URL = "https://oauth2.googleapis.com/token"


class NotSignedIn(Exception):
    pass


class GoogleSignIn:
    """One Google sign-in: its own scope, its own refresh token (through `load` and `save`)."""

    SCOPE = ""
    NAME_KEY = "name"  # what the account's name is kept under

    def __init__(self, http: httpx.AsyncClient, client_id: str | None, client_secret: str | None,
                 load: Callable[[], dict[str, Any] | None], save: Callable[[dict[str, Any] | None], None]):
        self.http = http
        self.client_id = client_id
        self.client_secret = client_secret
        self._load = load
        self._save = save
        self._access: tuple[str, float] | None = None
        self.pending: dict[str, Any] | None = None

    @property
    def configured(self) -> bool:
        return bool(self.client_id and self.client_secret)

    @property
    def signed_in(self) -> bool:
        return bool((self._load() or {}).get("refresh_token"))

    def profile(self) -> dict[str, Any] | None:
        tokens = self._load() or {}
        return {"name": tokens.get(self.NAME_KEY)} if tokens.get("refresh_token") else None

    async def whoami(self) -> str | None:
        """The account's name, for Settings."""
        return None

    # ---- the device flow ---------------------------------------------------------------------

    async def start_link(self) -> dict[str, Any]:
        if not self.configured:
            raise RuntimeError("no Google OAuth client (MEH_GOOGLE_CLIENT_ID / MEH_GOOGLE_CLIENT_SECRET)")
        r = await self.http.post(DEVICE_URL, data={"client_id": self.client_id, "scope": self.SCOPE})
        r.raise_for_status()
        d = r.json()
        self.pending = {**d, "started": time.monotonic()}
        return {"code": d["user_code"], "url": d.get("verification_url") or d.get("verification_uri"),
                "expires_in": d.get("expires_in", 1800)}

    async def wait_for_link(self, on_done: Callable[[str], Awaitable[None]], sleep=asyncio.sleep) -> None:
        """Poll Google until James has entered the code (or it expires, or he says no)."""
        p = self.pending
        if not p:
            return
        interval = int(p.get("interval", 5))
        while self.pending is p and time.monotonic() - p["started"] < p.get("expires_in", 1800):
            await sleep(interval)
            r = await self.http.post(TOKEN_URL, data={
                "client_id": self.client_id, "client_secret": self.client_secret, "device_code": p["device_code"],
                "grant_type": "urn:ietf:params:oauth:grant-type:device_code"})
            d = r.json()
            err = d.get("error")
            if err == "authorization_pending":
                continue
            if err == "slow_down":
                interval += 5
                continue
            self.pending = None
            if err:
                await on_done("denied" if err == "access_denied" else "expired")
                return
            self._access = (d["access_token"], time.monotonic() + int(d.get("expires_in", 3600)) - 60)
            tokens = {"refresh_token": d.get("refresh_token")}
            self._save(tokens)
            try:
                if name := await self.whoami():
                    self._save({**tokens, self.NAME_KEY: name})
            except Exception as e:
                log.info("signed in, but couldn't read the account's name: %s", e)
            await on_done("linked")
            return
        if self.pending is p:
            self.pending = None
            await on_done("expired")

    def sign_out(self) -> None:
        self.pending = None
        self._access = None
        self._save(None)

    # ---- calls ---------------------------------------------------------------------------------

    async def _token(self) -> str:
        if self._access and time.monotonic() < self._access[1]:
            return self._access[0]
        refresh = (self._load() or {}).get("refresh_token")
        if not refresh or not self.configured:
            raise NotSignedIn()
        r = await self.http.post(TOKEN_URL, data={"client_id": self.client_id, "client_secret": self.client_secret,
                                                  "refresh_token": refresh, "grant_type": "refresh_token"})
        if r.status_code in (400, 401):  # revoked: sign out rather than fail forever
            self._save(None)
            raise NotSignedIn()
        r.raise_for_status()
        d = r.json()
        self._access = (d["access_token"], time.monotonic() + int(d.get("expires_in", 3600)) - 60)
        return self._access[0]

    async def request(self, method: str, url: str, headers: dict[str, str] | None = None, **kw: Any) -> httpx.Response:
        """A call as this account; the answer as it came."""
        return await self.http.request(method, url, headers={**(headers or {}), "Authorization": f"Bearer {await self._token()}"}, **kw)
