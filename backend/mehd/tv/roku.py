"""Roku TV control over ECP (External Control Protocol, port 8060).

The TV must be in ECP "Permissive" mode for power and input commands (limited mode returns
403). Today tvkeys.service on lilfucker does this for the remote's power/volume keys; the
daemon will absorb that logic in a later phase.
"""

import asyncio
import re

import httpx

# A fresh connection for every request. The TV drops idle ones without a word, and one it has just
# dropped fails the next press: "turn on the TV" (2026-12-21) woke it, then lost the input press 4 s
# later and said it didn't work.
FRESH = {"Connection": "close"}


class RokuTV:
    def __init__(self, http: httpx.AsyncClient, host: str, hdmi_input: str = "InputHDMI2"):
        self.http = http
        self.base = f"http://{host}:8060"
        self.hdmi_input = hdmi_input

    async def keypress(self, key: str) -> None:
        r = await self.http.post(f"{self.base}/keypress/{key}", headers=FRESH, timeout=4)
        r.raise_for_status()

    async def power_mode(self) -> str:
        """PowerOn, DisplayOff, Ready (standby) or Headless."""
        r = await self.http.get(f"{self.base}/query/device-info", headers=FRESH, timeout=4)
        r.raise_for_status()
        m = re.search(r"<power-mode>([^<]+)</power-mode>", r.text)
        return m.group(1) if m else "unknown"

    async def active_app(self) -> str | None:
        """What the TV shows: an app id, or "tvinput.hdmi2" for an input."""
        r = await self.http.get(f"{self.base}/query/active-app", headers=FRESH, timeout=4)
        r.raise_for_status()
        m = re.search(r'<app id="([^"]+)"', r.text)
        return m.group(1) if m else None

    async def wake_to_input(self, settle: float = 4.0, tries: int = 4, gap: float = 1.5) -> None:
        """Power on (if needed) and switch to the PC's HDMI input. A TV just waking can miss the
        input press (it has timed out before too), and pressing it twice is harmless, so try again."""
        if await self.power_mode() != "PowerOn":
            await self.keypress("PowerOn")
            await asyncio.sleep(settle)
        for left in reversed(range(tries)):
            try:
                return await self.keypress(self.hdmi_input)
            except httpx.TransportError:
                if not left:
                    raise
                await asyncio.sleep(gap)
