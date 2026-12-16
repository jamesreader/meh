"""Roku TV control over ECP (External Control Protocol, port 8060).

The TV must be in ECP "Permissive" mode for power and input commands (limited mode returns
403). Today tvkeys.service on lilfucker does this for the remote's power/volume keys; the
daemon will absorb that logic in a later phase.
"""

import asyncio
import re

import httpx


class RokuTV:
    def __init__(self, http: httpx.AsyncClient, host: str, hdmi_input: str = "InputHDMI2"):
        self.http = http
        self.base = f"http://{host}:8060"
        self.hdmi_input = hdmi_input

    async def keypress(self, key: str) -> None:
        r = await self.http.post(f"{self.base}/keypress/{key}", timeout=4)
        r.raise_for_status()

    async def power_mode(self) -> str:
        """PowerOn, DisplayOff, Ready (standby) or Headless."""
        r = await self.http.get(f"{self.base}/query/device-info", timeout=4)
        r.raise_for_status()
        m = re.search(r"<power-mode>([^<]+)</power-mode>", r.text)
        return m.group(1) if m else "unknown"

    async def active_app(self) -> str | None:
        """What the TV shows: an app id, or "tvinput.hdmi2" for an input."""
        r = await self.http.get(f"{self.base}/query/active-app", timeout=4)
        r.raise_for_status()
        m = re.search(r'<app id="([^"]+)"', r.text)
        return m.group(1) if m else None

    async def wake_to_input(self, settle: float = 4.0) -> None:
        """Power on (if needed) and switch to the PC's HDMI input."""
        if await self.power_mode() != "PowerOn":
            await self.keypress("PowerOn")
            await asyncio.sleep(settle)
        await self.keypress(self.hdmi_input)
