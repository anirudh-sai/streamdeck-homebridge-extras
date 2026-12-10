"""The HTTP API (build_app): every route, the login and the CORS headers, with fakes standing in
for the Apple TV, the plugs, Homebridge, the table light and the LG TV."""

import asyncio
import base64
import json
import tempfile
import types
import unittest
from pathlib import Path

from aiohttp.test_utils import TestClient, TestServer

from _load import nph


class FakeRemote:
    def __init__(self, calls):
        self.calls = calls
        self.fail = False

    def __getattr__(self, name):
        async def call(*args):
            self.calls.append([name, *[str(a) for a in args]])
            if name == "next" and self.fail:
                raise RuntimeError("Apple TV said no")
        return call


class FakeAtv:
    def __init__(self, calls):
        self.remote_control = FakeRemote(calls)
        self.audio = FakeRemote(calls)


class FakeHapReader:
    def __init__(self, args):
        self.cache = {}

    async def accessories(self, session, host, port):
        if port == 1:
            raise nph.web.HTTPServiceUnavailable(text="No bridge PIN: pass --hap-pin")
        if port == 2:
            raise OSError("refused")
        return {"accessories": [{"aid": 7, "services": [{"characteristics": [
            {"type": "E863F10D-079E-48FF-8F27-9C2605A29F52", "value": 12.5},
            {"type": "E863F10A-079E-48FF-8F27-9C2605A29F52", "value": 231}]}]}]}


class FakePlugs:
    instance = None

    def __init__(self, args, hap):
        FakePlugs.instance = self
        self.scanned_at = 123.0
        self.scan_lock = asyncio.Lock()
        self.scans = 0
        self.lights = {}

    async def scan(self, session):
        self.scans += 1
        if getattr(self, "scan_fails", False):
            raise OSError("network down")

    async def scan_loop(self, session):
        await asyncio.Event().wait()

    def listing(self):
        return {"devices": [{"id": "tapo:1", "name": "Desk", "kind": "Tapo", "model": "P110"}], "scannedAt": self.scanned_at}

    def light_listing(self):
        return {"lights": [{"id": "tapo:l", "name": "Lamp", "model": "L530"}], "looks": {"tapo:l": ["warm"]}}

    async def sensors(self, session, fresh):
        if getattr(self, "sensors_crash", False):
            raise RuntimeError("hub crashed")
        if fresh:
            raise nph.PlugError("Tapo hub unreachable")
        return {"sensors": [], "hubs": 1, "scannedAt": self.scanned_at}

    async def read(self, session, device_id, fresh):
        if device_id == "missing":
            raise nph.PlugError("Plug not found by the helper")
        if device_id == "broken":
            raise OSError("timeout")
        return {"name": "Desk", "on": True, "watts": 10.0, "fresh": fresh}

    async def learn_look(self, session, light_id, look):
        if light_id == "nope":
            raise KeyError(light_id)
        if light_id == "off":
            raise nph.PlugError("the light is off: turn it on with the look first")
        if light_id == "broken":
            raise OSError("timeout")
        return {}

    async def apply_look(self, session, light_id, look):
        if look == "missing":
            raise KeyError(look)
        if light_id == "refused":
            raise nph.PlugError("light refused the rule")
        if light_id == "broken":
            raise OSError("timeout")
        return light_id != "off"


class FakeTable:
    instance = None

    def __init__(self, args, hap, plugs):
        FakeTable.instance = self
        self.setup = {"light": "tapo:l"}
        self.ignored = set()
        self.light_on = True
        self.configured = []

    def configure(self, setup):
        self.configured.append(setup)
        self.setup = setup

    async def run(self, session, plug_session):
        await asyncio.Event().wait()


class FakeTv:
    def __init__(self):
        self.id, self.name, self.ip = "tv1", "LG", "10.0.0.9"
        self.connected, self.volume, self.power, self.muted = True, 17, "Active", False
        self.sound = {"soundOutput": "external_arc"}
        self.app_icon_cache = {"cached.app": (b"PNG", "image/png; charset=x")}
        self.app_icon_urls = {}
        self.calls = []

    def status(self):
        return {"id": self.id, "on": True, "volume": self.volume}

    async def switch_input(self, value):
        if value == "bad":
            raise nph.PlugError("No such input on the TV")
        if value == "crash":
            raise OSError("socket closed")
        self.calls.append(["input", value])

    async def set_volume(self, level):
        if level == 99:
            raise OSError("socket closed")
        if level == 98:
            raise nph.PlugError("TV off or not connected")
        self.calls.append(["volume", level])

    async def run(self, session):
        await asyncio.Event().wait()


class Routes(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.saved = {}
        self.tv = FakeTv()
        self.tvs = [self.tv]

        async def never(*a, **k):
            await asyncio.Event().wait()

        for name, value in (("HapReader", FakeHapReader), ("PowerDevices", FakePlugs), ("TableAuto", FakeTable),
                            ("AlbumLight", lambda *a: None), ("SupplySpot", lambda *a: None),
                            ("lg_tvs", lambda args: list(self.tvs)), ("connect_loop", never)):
            self.saved[name] = getattr(nph, name)
            setattr(nph, name, value)
        self.calls = []
        self.state = nph.NowPlaying()
        self.args = types.SimpleNamespace(lgtv_key_dir=self.tmp.name, country="in", username=None, password=None,
                                          no_lgtv=False, id="X", hap_pin="1", homebridge_config="/nonexistent")
        self.client = await self.start(self.args)
        self.log_level = nph.LOG.level
        nph.LOG.setLevel(100)  # the failures these tests cause are expected

    async def start(self, args):
        client = TestClient(TestServer(nph.build_app(self.state, args, {})))
        await client.start_server()
        return client

    async def asyncTearDown(self):
        await self.client.close()
        nph.LOG.setLevel(self.log_level)
        for name, value in self.saved.items():
            setattr(nph, name, value)
        self.tmp.cleanup()

    async def test_cors_and_options(self):
        resp = await self.client.options("/anything")
        self.assertEqual(resp.status, 200)
        self.assertEqual(resp.headers["Access-Control-Allow-Origin"], "*")
        self.assertEqual(resp.headers["Access-Control-Allow-Methods"], "GET, POST, OPTIONS")
        self.assertEqual(resp.headers["Access-Control-Allow-Headers"], "Authorization")
        self.assertEqual(resp.headers["Cache-Control"], "no-store")

    async def test_login(self):
        await self.client.close()
        self.client = await self.start(types.SimpleNamespace(**{**vars(self.args), "username": "deck", "password": "pw"}))
        resp = await self.client.get("/nowplaying")
        self.assertEqual((resp.status, await resp.text()), (401, "Helper login wrong"))
        self.assertNotIn("WWW-Authenticate", resp.headers)
        self.assertEqual(resp.headers["Access-Control-Allow-Origin"], "*")
        good = "Basic " + base64.b64encode(b"deck:pw").decode()
        self.assertEqual((await self.client.get("/nowplaying", headers={"Authorization": good})).status, 200)
        self.assertEqual((await self.client.options("/nowplaying")).status, 200)  # preflight: no login

    async def test_nowplaying(self):
        body = await (await self.client.get("/nowplaying")).json()
        self.assertEqual(body, {"connected": False, "volume": 17, "muted": False, "helperVersion": nph.HELPER_VERSION})
        self.tv.power = "Power Off"
        body = await (await self.client.get("/nowplaying")).json()
        self.assertEqual(body, {"connected": False, "helperVersion": nph.HELPER_VERSION})

    async def test_artwork_and_appicon(self):
        self.assertEqual((await self.client.get("/artwork")).status, 404)
        self.state.artwork = (b"JPEGDATA", "image/jpeg")
        resp = await self.client.get("/artwork")
        self.assertEqual((resp.status, resp.content_type, await resp.read()), (200, "image/jpeg", b"JPEGDATA"))
        self.assertEqual((await self.client.get("/appicon")).status, 404)
        self.assertEqual((await self.client.get("/appicon?v=bad id!")).status, 404)

        async def icon(session, bundle_id, countries):
            self.calls.append(["icon", bundle_id, countries])
            return (b"ICON", "image/png") if bundle_id == "com.apple.TVMusic" else None

        self.state.app_icon = icon
        resp = await self.client.get("/appicon?v=com.apple.TVMusic")
        self.assertEqual((resp.status, await resp.read()), (200, b"ICON"))
        self.assertEqual(self.calls[-1], ["icon", "com.apple.TVMusic", ["in", "us"]])
        self.assertEqual((await self.client.get("/appicon?v=com.other")).status, 404)

    async def test_commands(self):
        self.assertEqual((await self.client.post("/command/next")).status, 503)
        self.state.atv = FakeAtv(self.calls)
        self.state.playing = None
        for name, query in (("play_pause", ""), ("next", ""), ("previous", ""), ("skip_forward", "?seconds=30"),
                            ("skip_backward", "?seconds=9999"), ("skip_forward", "?seconds=x"), ("volume_up", ""), ("volume_down", "")):
            resp = await self.client.post(f"/command/{name}{query}")
            self.assertEqual(resp.status, 204, name)
        self.assertEqual(self.calls, [["play_pause"], ["next"], ["previous"], ["skip_forward", "30.0"],
                                      ["skip_backward", "600.0"], ["skip_forward", "10.0"], ["volume_up"], ["volume_down"]])
        resp = await self.client.post("/command/dance")
        self.assertEqual((resp.status, await resp.text()), (404, "Unknown command dance"))
        self.state.atv.remote_control.fail = True
        resp = await self.client.post("/command/next")
        self.assertEqual((resp.status, await resp.text()), (502, "Apple TV said no"))
        self.state.atv = None  # (the app's cleanup closes it)

    async def test_power_routes(self):
        body = await (await self.client.get("/power/devices")).json()
        self.assertEqual(body["devices"][0]["id"], "tapo:1")
        await self.client.get("/power/devices?rescan=1")
        self.assertEqual(FakePlugs.instance.scans, 1)
        self.assertEqual(await (await self.client.get("/power?device=tapo:1&fresh=1")).json(),
                         {"name": "Desk", "on": True, "watts": 10.0, "fresh": True})
        resp = await self.client.get("/power?device=missing")
        self.assertEqual((resp.status, await resp.text()), (502, "Plug not found by the helper"))
        resp = await self.client.get("/power?device=broken")
        self.assertEqual((resp.status, await resp.text()), (502, "Plug unreachable"))
        self.assertEqual(await (await self.client.get("/power?bridge=192.168.1.2:51826&aid=7")).json(),
                         {"watts": 12.5, "volts": 231, "amps": None, "kwh": None})
        for query in ("bridge=8.8.8.8:1&aid=7", "bridge=192.168.1.2:x&aid=7", "bridge=192.168.1.2:5&aid=",
                      "bridge=nohost&aid=1"):
            resp = await self.client.get(f"/power?{query}")
            self.assertEqual((resp.status, await resp.text()), (400, "Bad bridge or aid"), query)
        resp = await self.client.get("/power?bridge=192.168.1.2:1&aid=7")
        self.assertEqual((resp.status, await resp.text()), (503, "No bridge PIN: pass --hap-pin"))
        self.assertEqual(resp.headers["Access-Control-Allow-Origin"], "*")
        resp = await self.client.get("/power?bridge=192.168.1.2:2&aid=7")
        self.assertEqual((resp.status, await resp.text()), (502, "Bridge unreachable"))

    async def test_sensors(self):
        self.assertEqual(await (await self.client.get("/sensors")).json(), {"sensors": [], "hubs": 1, "scannedAt": 123.0})
        resp = await self.client.get("/sensors?fresh=1")
        self.assertEqual((resp.status, await resp.text()), (502, "Tapo hub unreachable"))

    async def test_tv_routes(self):
        body = await (await self.client.get("/tv")).json()
        self.assertEqual(body, {"tvs": [{"id": "tv1", "on": True, "volume": 17, "muted": False, "appleTv": None}],
                                "helperVersion": nph.HELPER_VERSION})
        self.assertEqual((await (await self.client.get("/tv?tv=other")).json())["tvs"], [])
        resp = await self.client.get("/tv/appicon?tv=tv1&app=cached.app")
        self.assertEqual((resp.status, resp.content_type, await resp.read()), (200, "image/png", b"PNG"))
        self.assertEqual((await self.client.get("/tv/appicon?tv=tv1&app=unknown")).status, 404)
        self.assertEqual((await self.client.get("/tv/appicon?tv=tv1")).status, 404)
        self.assertEqual((await self.client.post("/tv/input?tv=tv1&input=HDMI_2")).status, 204)
        resp = await self.client.post("/tv/input?tv=tv1&input=bad")
        self.assertEqual((resp.status, await resp.text()), (409, "No such input on the TV"))
        self.assertEqual((await self.client.post("/tv/volume?tv=tv1&level=33.7")).status, 204)
        resp = await self.client.post("/tv/volume?tv=tv1&level=loud")
        self.assertEqual((resp.status, await resp.text()), (400, "level: 0-100"))
        self.assertEqual(self.tv.calls, [["input", "HDMI_2"], ["volume", 33]])
        # Muted: the TV's own mute, or the Apple TV at volume 0 with the sound on an eARC device.
        self.state.atv_volume = 0
        self.state.atv = object()
        body = await (await self.client.get("/tv")).json()
        self.assertTrue(body["tvs"][0]["muted"])
        self.tv.sound = {"soundOutput": "tv_speaker"}
        self.assertFalse((await (await self.client.get("/tv")).json())["tvs"][0]["muted"])
        self.state.atv = None

    async def test_lights(self):
        self.assertEqual((await (await self.client.get("/lights")).json())["lights"][0]["id"], "tapo:l")
        for query, status, text in (("light=tapo:l&look=warm", 204, ""), ("light=&look=x", 400, "light and look needed"),
                                    ("light=nope&look=x", 404, "No such light"),
                                    ("light=off&look=x", 409, "the light is off: turn it on with the look first")):
            resp = await self.client.post(f"/lights/learn?{query}")
            self.assertEqual((resp.status, await resp.text()), (status, text), query)
        for query, status, text in (("light=tapo:l&look=warm", 204, ""), ("light=tapo:l&look=missing", 404, "No such light or look"),
                                    ("light=off&look=warm", 409, "The light is off")):
            resp = await self.client.post(f"/lights/apply?{query}")
            self.assertEqual((resp.status, await resp.text()), (status, text), query)

    async def test_light_auto(self):
        self.assertEqual(await (await self.client.get("/lights/auto")).json(), {"light": "tapo:l"})
        resp = await self.client.post("/lights/auto", data="[1]")
        self.assertEqual((resp.status, await resp.text()), (400, "JSON object expected"))
        self.assertEqual((await self.client.post("/lights/auto", json={"light": "tapo:x"})).status, 204)
        self.assertEqual(FakeTable.instance.configured, [{"light": "tapo:x"}])

    async def test_smart_sync(self):
        resp = await self.client.post("/smart/sync", data="nope")
        self.assertEqual(resp.status, 400)
        body = await (await self.client.post("/smart/sync", json={
            "layout": {"at": 5, "page": 1}, "flash": {"at": 0}, "marks": {"a": 3, "b": "x"},
            "times": {"supply": {"value": "off", "since": 1000, "extra": "?"}, "bad": {"since": -1, "value": "x"}}})).json()
        self.assertEqual(body["layout"], {"at": 5, "page": 1})
        self.assertIsNone(body["flash"])
        self.assertEqual(body["marks"], {"a": 3})
        self.assertEqual(body["times"], {"supply": {"value": "off", "since": 1000, "extra": 0}})
        self.assertEqual(body["table"], {"on": True})
        # An older layout loses; the power back: the cut's length worked out here.
        body = await (await self.client.post("/smart/sync", json={
            "layout": {"at": 4, "page": 2}, "times": {"supply": {"value": "on", "since": 61000, "extra": 3}}})).json()
        self.assertEqual(body["layout"]["page"], 1)
        self.assertEqual(body["times"]["supply"], {"value": "on", "since": 61000, "extra": 60.0})
        saved = json.loads((Path(self.tmp.name) / "shared-times.json").read_text())
        self.assertEqual(saved["supply"]["extra"], 60.0)
        # Kept over a restart.
        await self.client.close()
        self.client = await self.start(self.args)
        body = await (await self.client.post("/smart/sync", json={})).json()
        self.assertEqual(body["times"]["supply"]["since"], 61000)


    async def test_failures(self):
        FakePlugs.instance.scan_fails = True
        resp = await self.client.get("/power/devices?rescan=1")
        self.assertEqual(resp.status, 200)  # the last listing, the scan failure logged
        FakePlugs.instance.sensors_crash = True
        resp = await self.client.get("/sensors")
        self.assertEqual((resp.status, await resp.text()), (502, "Hub unreachable"))
        for path, status, text in (("/lights/learn?light=broken&look=x", 502, "Light unreachable"),
                                   ("/lights/apply?light=refused&look=x", 502, "light refused the rule"),
                                   ("/lights/apply?light=broken&look=x", 502, "Light unreachable"),
                                   ("/tv/input?tv=tv1&input=crash", 502, "TV did not take the command"),
                                   ("/tv/volume?tv=tv1&level=99", 502, "TV did not take the command"),
                                   ("/tv/volume?tv=tv1&level=98", 409, "TV off or not connected")):
            resp = await self.client.post(path)
            self.assertEqual((resp.status, await resp.text()), (status, text), path)

    async def test_no_tv(self):
        await self.client.close()
        self.tvs = []
        self.client = await self.start(self.args)
        for path in ("/tv/input?input=HDMI_1", "/tv/volume?level=3"):
            resp = await self.client.post(path)
            self.assertEqual((resp.status, await resp.text()), (404, "No LG TV"), path)
        self.assertEqual((await (await self.client.get("/tv")).json())["tvs"], [])
        body = await (await self.client.get("/nowplaying")).json()
        self.assertEqual(body, {"connected": False, "helperVersion": nph.HELPER_VERSION})

    async def test_light_auto_from_another_mac_ignored(self):
        saved = nph.ipaddress
        nph.ipaddress = types.SimpleNamespace(ip_address=lambda remote: types.SimpleNamespace(is_loopback=False))
        try:
            for _ in range(2):
                resp = await self.client.post("/lights/auto", json={"light": "tapo:other"})
                self.assertEqual(resp.status, 204)
        finally:
            nph.ipaddress = saved
        self.assertEqual(FakeTable.instance.configured, [])
        self.assertEqual(len(FakeTable.instance.ignored), 1)


class QuietLog(unittest.TestCase):
    def test_smart_sync_not_logged(self):
        logged = []
        logger = types.SimpleNamespace(info=lambda *a, **k: logged.append(a), isEnabledFor=lambda level: True)
        quiet = nph.QuietAccessLogger(logger, '%r %s')
        request = types.SimpleNamespace(path="/smart/sync", remote="1", method="POST", headers={}, version=(1, 1))
        quiet.log(request, types.SimpleNamespace(status=200, body_length=0, headers={}), 0.1)
        self.assertEqual(logged, [])


if __name__ == "__main__":
    unittest.main()
