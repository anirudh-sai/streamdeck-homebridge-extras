"""Unit tests: the plug scan, the hub sensors, the lights' looks, the Tuya frames and the small
helpers, with fakes standing in for the network."""

import asyncio
import base64
import json
import tempfile
import types
import unittest
from pathlib import Path

from _load import nph


class Helpers(unittest.TestCase):
    def test_short_type(self):
        self.assertEqual(nph._short_type("00000025-0000-1000-8000-0026BB765291"), "25")
        self.assertEqual(nph._short_type("25"), "25")
        self.assertEqual(nph._short_type("0"), "0")
        self.assertEqual(nph._short_type(None), "0")
        self.assertEqual(nph._short_type("2f"), "2F")

    def test_power_of(self):
        data = {"accessories": [{"aid": 3, "services": [{"characteristics": [
            {"type": "e863f10d-079e-48ff-8f27-9c2605a29f52", "value": 5},
            {"type": "E863F10C-079E-48FF-8F27-9C2605A29F52", "value": "x"},
            {"type": "E863F126-079E-48FF-8F27-9C2605A29F52", "value": 0.2}]}]}]}
        self.assertEqual(nph.power_of(data, 3), {"watts": 5, "volts": None, "amps": 0.2, "kwh": None})
        self.assertEqual(nph.power_of(data, 4), {"watts": None, "volts": None, "amps": None, "kwh": None})

    def test_tuya_sensor(self):
        door = {"id": "d1", "name": " Door ", "online": True, "category": "mcs",
                "status": [{"code": "doorcontact_state", "value": True}, {"code": "battery_percentage", "value": 10}]}
        self.assertEqual(nph.tuya_sensor(door, "cloud"), {
            "id": "tuya:d1", "name": "Door", "model": "mcs", "hub": "cloud", "online": True, "unit": "celsius",
            "lowBattery": True, "kind": "contact", "temp": None, "humidity": None, "open": True})
        climate = {"id": "c1", "status": [{"code": "va_temperature", "value": 215}, {"code": "va_humidity", "value": 40}]}
        out = nph.tuya_sensor(climate, "cloud")
        self.assertEqual((out["kind"], out["temp"], out["humidity"], out["name"]), ("climate", 21.5, 40, "Tuya sensor"))
        self.assertIsNone(nph.tuya_sensor({"id": "x", "status": [{"code": "switch", "value": True}]}, "cloud"))

    def test_dynamic_range_and_app_label(self):
        self.assertEqual([nph.dynamic_range(m) for m in ("dolby_cinema", "hlg_standard", "hdr_vivid", "technicolorExpert", "cinema", "", None)],
                         ["Dolby Vision", "HLG", "HDR", "HDR", "SDR", None, None])
        self.assertEqual(nph.app_label("com.webos.app.hdmi1", {"com.webos.app.hdmi1": "PS5"}), "PS5")
        self.assertEqual(nph.app_label("airplay", {}), "AirPlay")
        self.assertEqual(nph.app_label("com.webos.app.sportsportal", {}), "Sportsportal")
        self.assertEqual(nph.app_label("", {}), "")

    def test_apple_music_and_numbers(self):
        self.assertTrue(nph._is_apple_music("com.apple.TVMusic"))
        self.assertFalse(nph._is_apple_music("com.apple.TVWatchList"))
        self.assertFalse(nph._is_apple_music(None))
        self.assertEqual(nph._number(1500, 1000), 1.5)
        self.assertIsNone(nph._number(True, 1))
        self.assertIsNone(nph._number("5", 1))
        self.assertEqual(nph._unpad(nph._pad(b"abc")), b"abc")
        self.assertIsNone(nph.queue_end_info(None))

    def test_tuya_frames(self):
        conf = {"id": "abc123", "key": "0123456789abcdef", "name": "Kettle", "wattsId": 19}
        plug = nph.TuyaPlug(conf)
        frame = plug._frame()
        self.assertEqual(frame[:4], b"\x00\x00\x55\xaa")
        self.assertEqual(frame[-4:], b"\x00\x00\xaa\x55")
        payload = frame[16:-8]
        self.assertEqual(plug._decode(payload)["devId"], "abc123")
        self.assertEqual(plug._decode(b"3.3" + b"\0" * 12 + payload)["gwId"], "abc123")
        self.assertIsNone(nph.TuyaPlug({**conf, "key": "fedcba9876543210"})._decode(payload))
        self.assertEqual(plug._decode(b'{"dps": {"1": true}}'), {"dps": {"1": True}})
        refresh = nph.TuyaPlug({**conf, "version": "3.1"})._frame(18)
        self.assertEqual(json.loads(refresh[16:-8]), {"dpId": [18, 19, 20]})
        multi = nph.TuyaPlug({**conf, "type": "MultiOutlet", "outletCount": 3})
        self.assertEqual(multi.power_dps, ["1", "2", "3"])


class FakeTapo:
    """A Tapo device on the fake network: a plug, a hub or a bulb."""

    devices = {}

    def __init__(self, host, auth):
        self.host, self.auth = host, auth
        self.info = FakeTapo.devices.get(host)

    async def call(self, session, method, params=None):
        if self.info is None or self.info.get("dead"):
            raise nph.PlugError("no answer")
        if method == "get_device_info":
            return self.info
        if method == "get_energy_usage":
            if "PLUG" not in self.info["type"]:
                raise nph.PlugError("not a meter")
            return {"current_power": 5000}
        if method == "get_child_device_list":
            return {"child_device_list": self.info.get("children", [])}
        if method == "control_child":
            return {"responseData": {"result": {"logs": [{"timestamp": 1_700_000_100}]}}}
        return {}

    async def children(self, session):
        if self.info.get("hub_down"):
            raise nph.PlugError("hub not answering")
        return self.info.get("children", [])


class FakeWiz:
    def __init__(self, host):
        self.host = host

    async def call(self, method):
        if self.host == "10.0.0.99":
            raise nph.PlugError("no answer")
        return {"moduleName": "ESP25_SOCKET_01" if self.host == "10.0.0.7" else "ESP01_SHRGB", "mac": "a8bb5000437a"}


def nick(name):
    return base64.b64encode(name.encode()).decode()


class Scan(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        folder = Path(self.tmp.name)
        self.config = folder / "config.json"
        self.config.write_text(json.dumps({
            "bridge": {"pin": "1", "port": 51826},
            "platforms": [
                {"platform": "TapoP100", "username": "me@example.com", "password": "pw", "_bridge": {"port": 5001}},
                {"platform": "TuyaLan", "devices": [
                    {"id": "tuya1", "key": "0123456789abcdef", "name": "Fridge", "ip": "10.0.0.20", "wattsId": 19},
                    {"id": "tuya2", "key": "0123456789abcdef", "name": "Radiator", "wattsId": 19},
                    {"id": "tuya3", "key": "0123456789abcdef", "name": "No power"}]},
                {"platform": "WizSmarthome", "devices": [{"host": "10.0.0.7"}, {"host": "10.0.0.8"}, {"host": "10.0.0.99"}, {}]},
                {"platform": "TuyaPlatform", "options": {"accessId": "acc", "accessKey": "sec", "endpoint": "https://t.example"}},
            ]}))
        self.args = types.SimpleNamespace(lgtv_key_dir=str(folder), homebridge_config=str(self.config),
                                          power_subnet="10.0.0.0/28", hap_pin="1")
        FakeTapo.devices = {
            "10.0.0.2": {"nickname": nick("Desk"), "mac": "AA-BB-CC-00-00-02", "type": "SMART.TAPOPLUG", "model": "P110"},
            "10.0.0.3": {"nickname": nick("Hub"), "mac": "AA-BB-CC-00-00-03", "type": "SMART.TAPOHUB", "model": "H100",
                         "children": [
                             {"category": "subg.trigger.temp-hmdt-sensor", "device_id": "t1", "nickname": nick("Bedroom"),
                              "model": "T310", "status": "online", "current_temp": 22.5, "current_humidity": 51},
                             {"category": "subg.trigger.contact-sensor", "device_id": "c1", "nickname": nick("Door"),
                              "model": "T110", "status": "online", "open": True, "at_low_battery": True},
                             {"category": "subg.trigger.motion-sensor", "device_id": "m1", "nickname": "%%%",
                              "model": "T100", "status": "offline", "detected": False},
                             {"category": "subg.trigger.button", "device_id": "b1"}]},
            "10.0.0.4": {"nickname": nick("Lamp"), "mac": "AA-BB-CC-00-00-04", "type": "SMART.TAPOBULB", "model": "L530"},
            "10.0.0.5": {"nickname": "", "mac": "AA-BB-CC-00-00-05", "type": "SMART.TAPOSWITCH", "model": "S200"},
        }
        self.saved = {}

        async def open_hosts(hosts, port):
            if port == 80:
                return [h for h in hosts if h in FakeTapo.devices or h == "10.0.0.6"]
            return ["10.0.0.30", "10.0.0.31"] if port == 6668 else []

        async def dps(plug, host=None, refresh=False):
            if host == "10.0.0.31" and plug.dev_id == "tuya2":
                return {"1": True}
            raise nph.PlugError("wrong key")

        for target, name, value in ((nph, "TapoPlug", FakeTapo), (nph, "WizSocket", FakeWiz), (nph, "open_hosts", open_hosts),
                                    (nph.TuyaPlug, "dps", dps)):
            self.saved[(target, name)] = getattr(target, name)
            setattr(target, name, value)

        class Hap:
            cache = {}

            async def accessories(self, session, host, port):
                if port == 51826:
                    return {"accessories": [
                        {"aid": 9, "services": [{"characteristics": [
                            {"type": "23", "value": "Split AC"},
                            {"type": "E863F10D-079E-48FF-8F27-9C2605A29F52", "value": 800}]}]},
                        {"aid": 10, "services": [{"characteristics": [{"type": "25", "value": 1}]}]}]}
                raise OSError("no bridge")

        self.plugs = nph.PowerDevices(self.args, Hap())
        self.log_level = nph.LOG.level
        nph.LOG.setLevel(100)

    async def asyncTearDown(self):
        for (target, name), value in self.saved.items():
            setattr(target, name, value)
        nph.LOG.setLevel(self.log_level)
        self.tmp.cleanup()

    async def test_scan(self):
        await self.plugs.scan(None)
        listing = self.plugs.listing()
        self.assertEqual([(d["id"], d["name"], d["kind"], d["model"]) for d in listing["devices"]], [
            ("hap:51826:9", "Split AC", "Homebridge", None),
            ("tapo:aabbcc000002", "Desk", "Tapo", "P110"),
            ("tuya:tuya1", "Fridge", "Tuya", "3.3"),
            ("tuya:tuya2", "Radiator", "Tuya", "3.3"),
            ("wiz:a8bb5000437a", "WiZ socket 437a", "WiZ", "ESP25_SOCKET_01"),
        ])
        self.assertEqual(self.plugs.devices["tuya:tuya2"]["plug"].ip, "10.0.0.31")
        self.assertEqual(list(self.plugs.hubs), ["tapo:aabbcc000003"])
        self.assertEqual(self.plugs.light_listing()["lights"], [{"id": "tapo:aabbcc000004", "name": "Lamp", "model": "L530"}])
        known = json.loads((Path(self.tmp.name) / "known-lights.json").read_text())
        self.assertEqual(known, {"tapo:aabbcc000004": {"name": "Lamp", "model": "L530", "host": "10.0.0.4"}})
        # A plug that misses the next scan stays listed; a command-only light is never probed.
        FakeTapo.devices["10.0.0.2"]["dead"] = True
        self.plugs.no_read["tapo:aabbcc000004"] = lambda: True
        FakeTapo.devices["10.0.0.4"]["dead"] = True
        await self.plugs.scan(None)
        self.assertIn("tapo:aabbcc000002", self.plugs.devices)
        self.assertIn("tapo:aabbcc000004", self.plugs.lights)

    async def test_no_tapo_login(self):
        config = json.loads(self.config.read_text())
        config["platforms"][0].pop("password")
        self.config.write_text(json.dumps(config))
        await self.plugs.scan(None)
        self.assertFalse(any(k.startswith("tapo:") for k in self.plugs.devices))

    async def test_sensors(self):
        await self.plugs.scan(None)

        async def tuya(session, fresh):
            return [{"id": "tuya:x", "name": "Balcony", "kind": "climate", "online": True}]

        self.plugs._tuya_sensors = tuya
        out = await self.plugs.sensors(None)
        brief = [(s["id"], s["name"], s["kind"], s["online"], s.get("temp"), s.get("open"), s.get("motion"), s.get("lowBattery"))
                 for s in out["sensors"]]
        self.assertEqual(brief, [
            ("tuya:x", "Balcony", "climate", True, None, None, None, None),  # by name within a kind
            ("tapo:t1", "Bedroom", "climate", True, 22.5, None, None, False),
            ("tapo:c1", "Door", "contact", True, None, True, None, True),
            ("tapo:m1", "T100", "motion", False, None, None, False, False),  # a bad nickname: the model
        ])
        self.assertEqual(out["hubs"], 1)
        self.assertEqual(out["sensors"][3]["lastMotion"], 1_700_000_100)  # from the hub's log
        self.assertIs(await self.plugs.sensors(None), out)  # cached
        FakeTapo.devices["10.0.0.3"]["children"][2]["detected"] = True
        now = (await self.plugs.sensors(None, fresh=True))["sensors"][3]
        self.assertGreater(now["lastMotion"], 1_700_000_100)  # motion now: this moment
        FakeTapo.devices["10.0.0.3"]["hub_down"] = True
        stale = await self.plugs.sensors(None, fresh=True)
        self.assertFalse(any(s["online"] for s in stale["sensors"] if s["id"].startswith("tapo:")))
        self.plugs._tuya_sensors = lambda session, fresh: asyncio.sleep(0, [])
        self.plugs.hub_children = {}
        with self.assertRaises(nph.PlugError):
            await self.plugs.sensors(None, fresh=True)

    async def test_read_cache(self):
        await self.plugs.scan(None)
        with self.assertRaises(nph.PlugError):
            await self.plugs.read(None, "nope")
        calls = []

        async def read(session):
            calls.append(1)
            return {"on": True, "watts": 5.0}

        self.plugs.devices["tapo:aabbcc000002"]["plug"].read = read
        first = await self.plugs.read(None, "tapo:aabbcc000002")
        self.assertEqual(first, {"name": "Desk", "on": True, "watts": 5.0})
        await self.plugs.read(None, "tapo:aabbcc000002")
        await self.plugs.read(None, "tapo:aabbcc000002", fresh=True)
        self.assertEqual(len(calls), 2)


class Looks(unittest.IsolatedAsyncioTestCase):
    """Saving and setting a light's looks (a plain bulb and a strip with segments)."""

    async def asyncSetUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.calls = []
        calls = self.calls

        class Light:
            host = "10.0.0.4"
            on = True
            effect = {"enable": 1, "id": "aurora", "name": "Aurora"}

            async def call(self, session, method, params=None):
                calls.append([method, params])
                if method == "get_device_info":
                    return {"device_on": self.on, "hue": 10, "saturation": 50, "brightness": 70, "color_temp": 0,
                            "lighting_effect": self.effect, "dynamic_light_effect_enable": True, "dynamic_light_effect_id": "x"}
                if method == "get_segment_effect_rule":
                    return {"enable": 1, "id": "seg", "name": "Mood", "segments": [0], "states": [[1, 2, 3, 0]]}
                if method == "get_lighting_effect":
                    raise nph.PlugError("no such method")
                return {}

        args = types.SimpleNamespace(lgtv_key_dir=self.tmp.name, homebridge_config="/nonexistent", hap_pin="1")
        self.plugs = nph.PowerDevices(args, types.SimpleNamespace(cache={}))
        self.light = Light()
        self.plugs.lights["tapo:l"] = {"name": "Lamp", "model": "L930", "plug": self.light}
        self.plugs.hap_lights = (float("inf"), {})
        self.log_level = nph.LOG.level
        nph.LOG.setLevel(100)

    async def asyncTearDown(self):
        nph.LOG.setLevel(self.log_level)
        self.tmp.cleanup()

    async def test_learn_and_apply(self):
        saved = await self.plugs.learn_look(None, "tapo:l", "evening")
        self.assertEqual(saved["segment_effect"]["id"], "seg")
        self.assertEqual(self.plugs.light_listing()["looks"], {"tapo:l": ["evening"]})
        self.assertEqual(self.plugs.look_brightness("tapo:l", "evening"), 70)
        self.assertEqual(self.plugs.segment_template("tapo:l", "other")["id"], "seg")
        self.calls.clear()
        self.assertTrue(await self.plugs.apply_look(None, "tapo:l", "evening"))
        self.assertEqual(self.calls[-1][0], "apply_segment_effect_rule")
        with self.assertRaises(KeyError):
            await self.plugs.apply_look(None, "tapo:l", "missing")
        self.light.on = False
        self.assertFalse(await self.plugs.apply_look(None, "tapo:l", "evening"))
        with self.assertRaises(nph.PlugError):
            await self.plugs.learn_look(None, "tapo:l", "night")

    async def test_colour_and_saved_look(self):
        self.calls.clear()
        self.assertTrue(await self.plugs.set_colour(None, "tapo:l", 200, 90, 150))
        self.assertEqual(self.calls, [
            ["get_device_info", None],
            ["set_lighting_effect", {"enable": 0, "id": "aurora", "name": "Aurora"}],
            ["set_device_info", {"hue": 200, "saturation": 90, "color_temp": 0, "brightness": 100, "dynamic_light_effect_enable": False}],
        ])
        self.calls.clear()
        self.light.effect = {"enable": 0}
        await self.plugs.apply_saved(None, "tapo:l", {"brightness": 40, "hue": 5, "saturation": 6, "color_temp": 0})
        self.assertEqual(self.calls[-1], ["set_device_info", {"brightness": 40, "hue": 5, "saturation": 6, "color_temp": 0}])
        self.calls.clear()
        await self.plugs.apply_saved(None, "tapo:l", {"lighting_effect": {"enable": 1, "id": "e"}})
        self.assertEqual(self.calls[-1], ["set_lighting_effect", {"enable": 1, "id": "e"}])
        self.assertFalse(await self.plugs.apply_saved(None, "tapo:l", {"commandOnly": True}))
        snap = await self.plugs.snapshot(None, "tapo:l")
        self.assertEqual(snap["segment_effect"]["id"], "seg")
        self.plugs.no_read["tapo:l"] = lambda: False
        self.assertIsNone(await self.plugs.snapshot(None, "tapo:l"))
        self.assertFalse(await self.plugs.apply_segments(None, "tapo:l", {"segments": []}))
        self.calls.clear()
        self.assertTrue(await self.plugs.apply_segments(None, "tapo:l", {"segments": []}, switched_on=True))
        self.assertEqual(self.calls, [["apply_segment_effect_rule", {"segments": [], "enable": 1}]])


class NowPlayingState(unittest.TestCase):
    def test_to_json(self):
        state = nph.NowPlaying()
        self.assertEqual(state.to_json(), {"connected": False})
        state.atv = types.SimpleNamespace(features=None)
        state.app_name, state.app_id = "Music", "com.apple.TVMusic"
        self.assertEqual(state.to_json(), {"connected": True, "app": "Music", "appId": "com.apple.TVMusic", "state": "idle"})
        state.playing = types.SimpleNamespace(
            position=10, device_state=nph.DeviceState.Paused, total_time=200, media_type=nph.pyatv.const.MediaType.Music,
            title="T", artist="A", album="Al", series_name=None, season_number=None, episode_number=None,
            shuffle=nph.ShuffleState.Off, repeat=nph.RepeatState.All)
        state.artwork_id = "abc"
        out = state.to_json()
        self.assertEqual({k: out[k] for k in ("state", "mediaType", "title", "position", "total", "artworkId", "shuffle", "repeat", "canShuffle")},
                         {"state": "paused", "mediaType": "music", "title": "T", "position": 10, "total": 200,
                          "artworkId": "abc", "shuffle": "off", "repeat": "all", "canShuffle": False})
        self.assertEqual(out["audioFormat"], "")
        state.atv = None


class FakeArtwork:
    """An Apple TV whose artwork comes late, with pyatv's cache (which keeps empty answers)."""

    def __init__(self):
        self.artwork_id = None
        self.answers = []
        self.asked = 0
        self.artwork_cache = types.SimpleNamespace(data={})

    def get(self, _protocol):
        return self

    async def artwork(self, width, height):
        if not self.artwork_id:
            return None
        if self.artwork_id not in self.artwork_cache.data:
            self.asked += 1
            data = self.answers.pop(0) if self.answers else b""
            self.artwork_cache.data[self.artwork_id] = types.SimpleNamespace(bytes=data, mimetype="image/jpeg")
        return self.artwork_cache.data[self.artwork_id]


class LateArtwork(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.addCleanup(setattr, nph, "ARTWORK_CHECK", nph.ARTWORK_CHECK)
        nph.ARTWORK_CHECK = 0.01
        self.meta = FakeArtwork()
        self.state = nph.NowPlaying()
        self.state.atv = types.SimpleNamespace(metadata=self.meta, close=lambda: None)

    def item(self, item_hash):
        self.state.playstatus_update(None, types.SimpleNamespace(hash=item_hash))

    async def test_comes_after_the_item_started(self):
        self.item("a")
        await asyncio.sleep(0.05)
        self.assertIsNone(self.state.artwork)
        self.meta.artwork_id, self.meta.answers = "art", [b"", b"POSTER"]  # the first answer empty
        await asyncio.sleep(0.1)
        self.assertEqual(self.state.artwork, (b"POSTER", "image/jpeg"))
        await asyncio.sleep(0.05)
        self.assertEqual(self.meta.asked, 2)  # not asked again once it is there

        self.meta.artwork_id, self.meta.answers = "art2", [b"EPISODE"]  # changed, same item
        await asyncio.sleep(0.05)
        self.assertEqual(self.state.artwork[0], b"EPISODE")
        self.meta.artwork_id = "art3"  # never sent: what is shown stays, and the asking ends
        await asyncio.sleep(0.2)
        self.assertEqual(self.state.artwork[0], b"EPISODE")
        self.assertEqual(self.meta.asked, 3 + nph.ARTWORK_TRIES)

    async def test_ends_with_the_item(self):
        self.item("a")
        first = self.state.artwork_task
        await asyncio.sleep(0.03)
        self.item("b")
        await asyncio.sleep(0.03)
        self.assertTrue(first.done())
        last = self.state.artwork_task
        self.state.detach()
        await asyncio.sleep(0.03)
        self.assertTrue(last.done())
        self.assertIsNone(last.exception())


class ClaudeStatus(unittest.TestCase):
    def write(self, root, name, **fields):
        folder = Path(root) / "sessions"
        folder.mkdir(parents=True, exist_ok=True)
        (folder / f"{name}.json").write_text(json.dumps(fields))

    def test_reads_sessions_and_usage(self):
        import os
        with tempfile.TemporaryDirectory() as root:
            self.write(root, "a", id="a", cwd="/Users/x/Claude/", state="working", since=90, at=99, pid=os.getpid())
            self.write(root, "b", id="b", cwd="", state="waiting", since=80, at=95)
            (Path(root) / "usage.json").write_text(json.dumps({"fiveHour": {"pct": 23}}))
            answer = nph.claude_status(Path(root), now=100)
        self.assertEqual([(s["id"], s["project"], s["state"]) for s in answer["sessions"]],
                         [("a", "Claude", "working"), ("b", "~", "waiting")])
        self.assertEqual(answer["usage"]["fiveHour"]["pct"], 23)

    def test_drops_dead_and_old_sessions(self):
        with tempfile.TemporaryDirectory() as root:
            self.write(root, "dead", id="dead", cwd="/x", state="idle", since=99, at=99, pid=2 ** 22 + 12345)
            self.write(root, "old", id="old", cwd="/x", state="idle", since=0, at=0)
            self.write(root, "broken", state="idle")
            answer = nph.claude_status(Path(root), now=nph.CLAUDE_IDLE_KEEP_SECONDS + 10)
            self.assertEqual(answer["sessions"], [])
            self.assertFalse((Path(root) / "sessions" / "old.json").exists())
        self.assertIsNone(answer["usage"])


if __name__ == "__main__":
    unittest.main()
