import asyncio

import httpx
import pytest

from mehd.tv.roku import RokuTV


class DroppyTV:
    """A real socket that behaves like the TV: it answers one request on a connection, and drops the
    connection without a word if another arrives on it. `miss` input presses go unanswered too."""

    def __init__(self, miss: int = 0):
        self.power, self.miss, self.keys = "Ready", miss, []

    async def serve(self, r, w):
        try:
            for n in range(2):
                line = (await r.readline()).decode()
                while (await r.readline()).strip():
                    pass
                if not line or n:
                    return
                path = line.split()[1]
                body = ""
                if path.startswith("/keypress/"):
                    key = path.rsplit("/", 1)[1]
                    if key.startswith("Input") and self.miss:
                        self.miss -= 1
                        return
                    self.keys.append(key)
                    self.power = "PowerOn" if key == "PowerOn" else self.power
                else:
                    body = f"<device-info><power-mode>{self.power}</power-mode></device-info>"
                w.write(f"HTTP/1.1 200 OK\r\nContent-Length: {len(body)}\r\n\r\n{body}".encode())
                await w.drain()
        finally:
            w.close()


async def wake(fake: DroppyTV) -> None:
    server = await asyncio.start_server(fake.serve, "127.0.0.1", 0)
    async with server, httpx.AsyncClient() as http:
        tv = RokuTV(http, "127.0.0.1")
        tv.base = f"http://127.0.0.1:{server.sockets[0].getsockname()[1]}"
        await tv.wake_to_input(settle=0.05, gap=0.01)


async def test_waking_survives_the_tv_dropping_its_connection():
    fake = DroppyTV()
    await wake(fake)
    assert fake.keys == ["PowerOn", "InputHDMI2"]


async def test_waking_tries_the_input_again():
    fake = DroppyTV(miss=2)
    await wake(fake)
    assert fake.keys == ["PowerOn", "InputHDMI2"]
    with pytest.raises(httpx.TransportError):
        await wake(DroppyTV(miss=9))
