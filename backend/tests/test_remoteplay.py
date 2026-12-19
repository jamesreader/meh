import socket
import threading

import httpx

from mehd import remoteplay as rp
from mehd.remoteplay import discover as real_discover  # conftest stubs rp.discover

from .test_steamlib import steam_root

CACHE = '''"RemoteClientCache"
{
	"9676849176687075466"
	{
		"hostname"		"lostandfound"
		"lastupdated"		"1797481021"
		"apps"
		{
			"0"		"228980"
			"1"		"1252330"
			"2"		"1778820"
			"3"		"1493710"
			"4"		"413150"
		}
	}
	"555"
	{
		"hostname"		"den"
		"apps"
		{
			"0"		"1364780"
		}
	}
}
'''

NAMES = {1252330: "DEATHLOOP", 1778820: "TEKKEN 8", 1364780: "Street Fighter™ 6", 413150: "Stardew Valley"}


def store(asked):
    def answer(req):
        appid = int(req.url.params["appids"])
        asked.append(appid)
        if appid == 99:
            return httpx.Response(503)
        name = NAMES.get(appid)
        body = {"success": True, "data": {"type": "game", "name": name}} if name else {"success": False}
        return httpx.Response(200, json={str(appid): body})
    return httpx.AsyncClient(transport=httpx.MockTransport(answer))


def status(client_id, hostname, busy=False):
    header = rp._varint(1 << 3) + rp._varint(client_id) + rp._varint(2 << 3) + rp._varint(rp.STATUS)
    name = hostname.encode()
    body = (rp._varint(3 << 3) + rp._varint(27037) + rp._varint(4 << 3 | 2) + rp._varint(len(name)) + name
            + rp._varint(14 << 3) + rp._varint(int(busy)))
    return rp.packet(header, body)


def test_what_each_pc_has_from_steams_cache(tmp_path):
    root = steam_root(tmp_path)
    assert rp.cache(root) == []
    (root / "config").mkdir()
    (root / "config/remoteclients.vdf").write_text(CACHE)
    pcs = rp.cache(root)
    assert pcs[0] == {"id": "9676849176687075466", "hostname": "lostandfound", "updated": 1797481021,
                      "apps": [1252330, 1778820, 1493710, 413150]}  # the redistributables left out
    assert pcs[1]["hostname"] == "den" and pcs[1]["apps"] == [1364780]


def test_discovery_finds_the_steams_that_answer():
    srv = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    srv.bind(("127.0.0.1", 0))
    srv.settimeout(5)
    port = srv.getsockname()[1]
    got = {}

    def answer():
        data, addr = srv.recvfrom(4096)
        header, body = rp.read_packet(data)
        got.update(header=header, body=body)
        srv.sendto(b"not steam", addr)
        srv.sendto(status(9676849176687075466, "lostandfound", busy=True), addr)
        srv.sendto(rp.discovery_packet(7), addr)  # another client's discovery: not a PC that's up

    t = threading.Thread(target=answer)
    t.start()
    found = real_discover(wait=3, addr="127.0.0.1", port=port, expect={"9676849176687075466"})
    t.join()
    srv.close()
    assert got["header"][2] == [rp.DISCOVERY] and got["body"][1] == [1]
    assert found == {"9676849176687075466": {"hostname": "lostandfound", "ip": "127.0.0.1", "busy": True}}


async def test_names_come_from_the_store_and_are_kept(tmp_path):
    asked = []
    names = rp.Names(tmp_path / "names.json")
    async with store(asked) as http:
        assert await names.get(http, [1778820, 1493710, 99]) == {1778820: "TEKKEN 8"}
        assert sorted(asked) == [99, 1493710, 1778820]
        asked.clear()
        again = rp.Names(tmp_path / "names.json")  # after a restart too
        assert await again.get(http, [1778820, 1493710, 99]) == {1778820: "TEKKEN 8"}
        assert asked == [99]  # a store that didn't answer is asked again; a tool isn't


async def test_the_games_on_other_pcs_up_ones_first_not_the_ones_installed_here(tmp_path):
    root = steam_root(tmp_path)
    (root / "config").mkdir()
    (root / "config/remoteclients.vdf").write_text(CACHE)
    up = {"9676849176687075466": {"hostname": "lostandfound", "ip": "192.0.2.5", "busy": False}}
    async with store([]) as http:
        hosts = await rp.hosts(root, http, rp.Names(tmp_path / "n.json"), {413150, 1245620},
                               discover_fn=lambda expect: up)
    assert [(h["hostname"], h["online"]) for h in hosts] == [("lostandfound", True), ("den", False)]
    lf = hosts[0]["items"]
    assert [g["title"] for g in lf] == ["DEATHLOOP", "TEKKEN 8"]  # no Proton, no Stardew (installed here)
    assert lf[0]["id"] == "steam:1252330" and lf[0]["subtitle"] == "Stream from lostandfound"
    assert lf[0]["poster"] == "/api/steam/art/1252330/portrait"
    assert hosts[1]["items"][0]["subtitle"] == "den is off" and hosts[1]["items"][0]["online"] is False
