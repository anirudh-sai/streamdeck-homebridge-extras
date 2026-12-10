"""A fake home for the helper's table light logic: Homebridge's bridges (the scene switches,
the power supply, the lights on the Tapo bridge), the Tapo lights themselves, the Apple TV's
now playing state, the glow engine, the PC's OpenRGB and a clock that only moves when told.

Every request the helper makes of them, and every line it logs, goes into one trace, so a
scenario's trace can be compared with the one recorded before a refactor.
"""

import asyncio
import copy
import json
import logging
import sys
import tempfile
import types
from pathlib import Path

from _load import nph

TABLE, FRONT, FOOT, WALL = "tapo:table", "tapo:front", "tapo:foot", "tapo:wall"
SCENES = "192.168.1.50:51830"
TAPO_PORT = 56054
TAPO_BRIDGE = f"127.0.0.1:{TAPO_PORT}"
SUPPLY, IS_SET, EXECUTING, ALBUM_SWITCH, NEED_ON, NEED_OFF, FP2 = 33, 54, 56, 132, 34, 104, 140
MOOD, WORK = 8, 6  # the scene switches
LIGHT_AIDS = {"Table": 59, "table front": 60, "smart light strip": 61, "wall unit": 62}


def _ref(aid):
    return {"aid": aid, "bridge": SCENES, "iid": 8}


def switch(aid, name, on):
    return {"aid": aid, "services": [
        {"iid": 1, "type": "3E", "characteristics": [{"iid": 2, "type": "23", "value": name}]},
        {"iid": 8, "type": "49", "characteristics": [{"iid": 9, "type": "23", "value": name},
                                                     {"iid": 10, "type": "25", "value": int(on)}]},
    ]}


def bulb(aid, name, on, hue=30, sat=80, bri=100):
    return {"aid": aid, "services": [
        {"iid": 1, "type": "3E", "characteristics": [{"iid": 2, "type": "23", "value": name}]},
        {"iid": 10, "type": "43", "characteristics": [
            {"iid": 11, "type": "23", "value": name}, {"iid": 12, "type": "25", "value": int(on)},
            {"iid": 13, "type": "13", "value": hue}, {"iid": 14, "type": "2F", "value": sat},
            {"iid": 15, "type": "8", "value": bri}]},
    ]}


class Clock:
    def __init__(self) -> None:
        self.now = 1000.0

    def monotonic(self) -> float:
        return self.now

    def time(self) -> float:
        return 1_700_000_000.0 + self.now

    def advance(self, seconds: float) -> None:
        self.now += seconds


class Trace(logging.Handler):
    def __init__(self) -> None:
        super().__init__(logging.DEBUG)
        self.events = []

    def emit(self, record) -> None:
        if record.levelno >= logging.INFO:
            self.events.append(["log", record.levelname, record.getMessage()])

    def add(self, *event) -> None:
        self.events.append(json.loads(json.dumps(list(event), default=str)))

    def mark(self, text: str) -> None:
        self.events.append(["--", text])


class FakeTapo:
    """A Tapo light (or plug) answering the KLAP calls the helper makes."""

    def __init__(self, world, name: str, host: str, model: str, on: bool = True) -> None:
        self.world, self.name, self.host, self.model = world, name, host, model
        self.on = on
        self.info = {"device_on": on, "hue": 30, "saturation": 80, "brightness": 100, "color_temp": 0,
                     "lighting_effect": {"enable": 0, "id": "none"}}
        self.segment_rule = {"id": "TapoStrip_x", "name": "Mood", "enable": 1, "segments": [0, 1], "states": [[1, 2, 3, 0]]}
        self.fail = None  # an exception to raise on the next call

    async def call(self, session, method, params=None):
        self.world.trace.add("tapo", self.name, method, params)
        if self.fail:
            exc, self.fail = self.fail, None
            raise exc
        if method == "get_device_info":
            return {**self.info, "device_on": self.on, "rssi": -50, "signal_level": 3, "on_time": 10}
        if method == "set_device_info" and params and "device_on" in params:
            self.on = bool(params["device_on"])
        if method == "get_segment_effect_rule":
            return self.segment_rule
        if method == "get_lighting_effect":
            return {"enable": 0}
        return {}

    async def read(self, session):
        self.world.trace.add("plug-read", self.name)
        return {"on": self.on, "watts": 120 if self.on else 0, "volts": 230, "amps": 0.5, "kwh": 1.2}


class FakeHap:
    """Homebridge's bridges over HAP: /accessories as the helper reads them."""

    def __init__(self, world) -> None:
        self.world = world
        self.cache = {}
        self.bridges = {}

    async def accessories(self, session, host, port):
        key = f"{host}:{port}"
        self.world.trace.add("hap-get", key)
        if key in self.world.down_bridges:
            raise nph.web.HTTPServiceUnavailable(text="bridge down")
        if key not in self.bridges:
            raise OSError(f"no bridge at {key}")
        return copy.deepcopy(self.bridges[key])

    def accessory(self, key, aid):
        return next(a for a in self.bridges[key]["accessories"] if a["aid"] == aid)

    def set(self, key, aid, type_, value) -> None:
        for s in self.accessory(key, aid)["services"]:
            for c in s["characteristics"]:
                if c["type"] == type_:
                    c["value"] = value

    def set_iid(self, key, aid, iid, value) -> None:
        for s in self.accessory(key, aid)["services"]:
            for c in s["characteristics"]:
                if c["iid"] == iid:
                    c["value"] = value


class _Resp:
    def __init__(self, status):
        self.status = status

    async def __aenter__(self):
        return self

    async def __aexit__(self, *exc):
        return False


class FakeSession:
    """The plug session: Homebridge writes (PUT /characteristics) change the fake bridge."""

    def __init__(self, world) -> None:
        self.world = world

    def put(self, url, json=None, headers=None):
        self.world.trace.add("hap-put", url, json)
        key = url.split("//", 1)[1].split("/", 1)[0]
        for c in json["characteristics"]:
            self.world.hap.set_iid(key, c["aid"], c["iid"], c["value"])
            if key == TAPO_BRIDGE and c["iid"] == 12:
                name = next(n for n, a in LIGHT_AIDS.items() if a == c["aid"])
                light = self.world.light_by_hb.get(name)
                if light:
                    light.on = bool(c["value"])
        return _Resp(204)


class FakeNowPlaying:
    """The Apple TV's now playing state as the album glow reads it."""

    def __init__(self) -> None:
        self.app_id = "com.apple.TVMusic"
        self.playing = None
        self.artwork = None
        self.artwork_id = None
        self.cover_changed = None

    def _refresh_app(self) -> None:
        pass

    def play(self, title: str, cover: str, state=None) -> None:
        self.playing = types.SimpleNamespace(title=title, artist="Artist", album=f"Album {cover}",
                                             device_state=state or nph.DeviceState.Playing)
        self.artwork = (cover.encode(), "image/jpeg")
        self.artwork_id = cover

    def pause(self) -> None:
        self.playing.device_state = nph.DeviceState.Paused


class FakeOpenRgb:
    """The PC's OpenRGB SDK server (openrgb-python's client), recording what is painted."""

    class Colour(tuple):
        def __new__(cls, r, g, b):
            return tuple.__new__(cls, (r, g, b))

    def __init__(self, world) -> None:
        self.world = world
        module = types.ModuleType("openrgb")
        utils = types.ModuleType("openrgb.utils")
        utils.RGBColor = lambda r, g, b: (r, g, b)
        module.utils = utils
        module.OpenRGBClient = None
        self.modules = {"openrgb": module, "openrgb.utils": utils}

    def client(self):
        trace = self.world.trace

        class Zone:
            def __init__(self, name, n):
                self.name, self.leds = name, list(range(n))
                self.colors = [types.SimpleNamespace(red=1, green=2, blue=3)] * n

            def set_colors(self, colours, fast=False):
                trace.add("pc", self.name, "colours", len(colours), sorted({tuple(c) for c in colours}))

            def set_color(self, colour, fast=False):
                trace.add("pc", self.name, "colour", list(colour))

        class Device:
            name = "Gigabyte board"
            active_mode = 0
            modes = [types.SimpleNamespace(name="Static"), types.SimpleNamespace(name="Direct")]
            zones = [Zone("ARGB_V2_1", 4), Zone("Motherboard", 2)]

            def set_mode(self, mode):
                trace.add("pc", "mode", mode)

            def set_color(self, colour):
                trace.add("pc", "device colour", list(colour))

        class Client:
            devices = [Device()]
            plugins = []

            def disconnect(self):
                pass

        return Client()


class World:
    """The whole fake home, with the helper's real classes wired to it."""

    def __init__(self, *, table_on=True, front_on=True, supply=True, scene=MOOD, album_switch=True,
                 openrgb=True, table_on_from=True) -> None:
        self.trace = Trace()
        self.clock = Clock()
        self.tmp = tempfile.TemporaryDirectory()
        self.folder = Path(self.tmp.name)
        self.down_bridges = set()
        self.unreadable = set()  # lights whose look cannot be read (snapshot fails)
        self.hap = FakeHap(self)
        self.session = FakeSession(self)
        self.np = FakeNowPlaying()
        self.openrgb = FakeOpenRgb(self)
        self.renders = {}  # cover -> the glow engine's answer
        self.engine_up = True
        self.engine_stamp = "1.0/1"
        self._write_files(openrgb, table_on_from)
        self.hap.bridges[SCENES] = {"accessories": [
            switch(SUPPLY, "Supply", supply), switch(IS_SET, "IsSceneSet", True),
            switch(EXECUTING, "IsExecuting", False), switch(ALBUM_SWITCH, "AlbumGlow", album_switch),
            switch(NEED_ON, "SomeoneHome", True), switch(NEED_OFF, "Sleeping", False),
            switch(FP2, "OffStateSensor", False),
            switch(MOOD, "Mood", scene == MOOD), switch(WORK, "Work", scene == WORK),
        ]}
        self.hap.bridges[TAPO_BRIDGE] = {"accessories": [
            bulb(LIGHT_AIDS["Table"], "Table", table_on), bulb(LIGHT_AIDS["table front"], "table front", front_on),
            bulb(LIGHT_AIDS["smart light strip"], "smart light strip", True), bulb(LIGHT_AIDS["wall unit"], "wall unit", True),
        ]}
        self.lights = {
            TABLE: FakeTapo(self, "Table", "10.0.0.66", "L930", table_on),
            FRONT: FakeTapo(self, "table front", "10.0.0.212", "L900", front_on),
            FOOT: FakeTapo(self, "Footwell", "10.0.0.251", "L900", True),
            WALL: FakeTapo(self, "Wall Unit", "10.0.0.41", "L900", True),
        }
        self.pc_plug = FakeTapo(self, "PC main", "10.0.0.50", "P110", True)
        self.light_by_hb = {"Table": self.lights[TABLE], "table front": self.lights[FRONT],
                            "smart light strip": self.lights[FOOT], "wall unit": self.lights[WALL]}

    # Files --------------------------------------------------------------------------------

    def _write_files(self, openrgb: bool, table_on_from: bool) -> None:
        f = self.folder
        positions = {str(s): round(s / 49, 3) for s in range(50)}
        (f / "strip-map.json").write_text(json.dumps({
            "positions": positions, "heights": {"16": 0.2, "17": 0.8}, "upper": list(range(28, 42)),
            "landmarks": {"streamdeck": 29, "irblaster": 35, "phonestand": 41}, "spans": {"tvstands": [32, 38]}}))
        lights = {"extra": [{"name": "table front", "band": [0.35, 0.65], "colour": 1, "level": 1.0},
                            {"name": "Footwell", "band": [0.7, 1.0], "colour": 2, "level": 0.75},
                            {"name": "Wall unit", "colour": 2, "level": 0.4}],
                  "homebridgeNames": {"Footwell": "smart light strip"},
                  "glowNeedOff": ["OffStateSensor"]}
        if table_on_from:
            lights["tableOnFrom"] = "table front"
        if openrgb:
            lights["extra"].append({"name": "PC", "colour": 1, "level": 1.0, "translator": "screen"})
            lights["openrgb"] = {"host": "pc.local", "port": 6742, "name": "PC"}
        (f / "album-lights.json").write_text(json.dumps(lights))
        seg = {"id": "TapoStrip_mood", "name": "Effect Mood", "custom": 1, "enable": 1, "brightness": 100,
               "segments": list(range(8)), "states": [[300, 100, 100, 0]] * 8, "type": "none", "speed": 1,
               "carousel": 0, "display_colors": []}
        (f / "light-looks.json").write_text(json.dumps({
            TABLE: {"mood": {"brightness": 100, "segment_effect": seg},
                    "work": {"brightness": 80, "hue": 40, "saturation": 20, "color_temp": 0}},
            FRONT: {"mood": {"brightness": 60, "hue": 280, "saturation": 90, "color_temp": 0}},
        }))
        (f / "table-auto.json").write_text(json.dumps({
            "light": TABLE, "supply": _ref(SUPPLY), "set": _ref(IS_SET), "executing": _ref(EXECUTING),
            "album": _ref(ALBUM_SWITCH), "needOn": [_ref(NEED_ON)], "needOff": [_ref(NEED_OFF)],
            "scenes": [{"ref": _ref(MOOD), "look": "mood", "name": "Mood"},
                       {"ref": _ref(WORK), "look": "work", "name": "Work"}],
        }))
        self.hb_config = f / "config.json"
        self.hb_config.write_text(json.dumps({
            "bridge": {"pin": "111-22-333", "port": 51826},
            "platforms": [{"platform": "TapoP100", "_bridge": {"port": TAPO_PORT}}],
        }))

    def args(self):
        return types.SimpleNamespace(lgtv_key_dir=str(self.folder), homebridge_config=str(self.hb_config),
                                     hap_pin="111-22-333", power_subnet="10.0.0.0/30", country="us",
                                     username=None, password=None, no_lgtv=True, id="X")

    # The helper's objects ---------------------------------------------------------------

    async def start(self):
        """The helper's table light objects, as build_app wires them, with run() looping one poll
        at a time (tick)."""
        self._patches = []
        self._patch(nph, "time", types.SimpleNamespace(monotonic=self.clock.monotonic, time=self.clock.time,
                                                       localtime=__import__("time").localtime))

        async def to_thread(fn, *a, **k):
            return fn(*a, **k)

        self._patch(asyncio, "to_thread", to_thread)
        for name, module in self.openrgb.modules.items():
            self._patch_module(name, module)
        nph.TableAuto._missing_logged = set()
        logger = nph.LOG
        logger.addHandler(self.trace)
        self._old_level, self._old_propagate = logger.level, logger.propagate
        logger.setLevel(logging.DEBUG)
        logger.propagate = False

        args = self.args()
        self.plugs = nph.PowerDevices(args, self.hap)
        for key, fake in self.lights.items():
            self.plugs.lights[key] = {"name": fake.name, "model": fake.model, "plug": fake}
        self.plugs.devices["tapo:pc"] = {"name": "PC main", "kind": "Tapo", "model": "P110", "plug": self.pc_plug}
        snapshot = self.plugs.snapshot

        async def snapshot_or_fail(session, light_id):
            if light_id in self.unreadable:
                self.trace.add("snapshot-fails", light_id)
                raise nph.PlugError("look not readable")
            return await snapshot(session, light_id)

        self.plugs.snapshot = snapshot_or_fail
        self.table = nph.TableAuto(args, self.hap, self.plugs)
        self.album = nph.AlbumLight(args, self.plugs, self.np)
        self.table.album = self.album
        self.table.spot = nph.SupplySpot(self.plugs, self.folder)
        self.album._engine = self._engine
        self.album.pc._connect = lambda conf: self.openrgb.client()
        self._go = asyncio.Event()
        self._idle = asyncio.Event()

        async def rest():
            self._idle.set()
            await self._go.wait()
            self._go.clear()

        self.table._rest = rest
        self._task = asyncio.create_task(self.table.run(self.session, self.session))
        await self._idle.wait()

    async def tick(self, seconds: float = 2.0, label: str = None) -> None:
        """One more pass of the table light's loop, after the clock moves on."""
        if label:
            self.trace.mark(label)
        self.clock.advance(seconds)
        self._idle.clear()
        self._go.set()
        await asyncio.wait_for(self._idle.wait(), 5)

    async def ticks(self, n: int, seconds: float = 2.0, label: str = None) -> None:
        for i in range(n):
            await self.tick(seconds, label if i == 0 else None)

    async def stop(self) -> None:
        self._task.cancel()
        try:
            await self._task
        except asyncio.CancelledError:
            pass
        nph.LOG.removeHandler(self.trace)
        nph.LOG.setLevel(self._old_level)
        nph.LOG.propagate = self._old_propagate
        for target, name, old in reversed(self._patches):
            if target is sys.modules:
                if old is None:
                    sys.modules.pop(name, None)
                else:
                    sys.modules[name] = old
            else:
                setattr(target, name, old)
        self.tmp.cleanup()

    def _patch(self, target, name, value) -> None:
        self._patches.append((target, name, getattr(target, name)))
        setattr(target, name, value)

    def _patch_module(self, name, module) -> None:
        self._patches.append((sys.modules, name, sys.modules.get(name)))
        sys.modules[name] = module

    async def _engine(self, method, path, data=None):
        self.trace.add("engine", method, path, data.decode() if data else None)
        if not self.engine_up:
            raise OSError("engine down")
        if path == "/health":
            return {"engine": "1.0", "stamp": self.engine_stamp}
        cover = data.decode()
        return {**self.renders[cover], "stamp": self.engine_stamp}

    # Scenario helpers -------------------------------------------------------------------

    def switch(self, aid, on) -> None:
        self.trace.add("set", aid, bool(on))
        self.hap.set(SCENES, aid, "25", int(on))
        self.hap.cache.clear()

    def light_switched(self, hb_name, on) -> None:
        """A light switched in the Home app (outside the helper): Homebridge and the light."""
        self.trace.add("outside", hb_name, bool(on))
        self.hap.set(TAPO_BRIDGE, LIGHT_AIDS[hb_name], "25", int(on))
        light = self.light_by_hb.get(hb_name)
        if light:
            light.on = bool(on)

    def glow(self, cover, hue=200, lights=None, dark=False):
        """The engine's answer for a cover: one colour over the strip (or a dark cover's spot)."""
        if dark:
            states = [[0, 0, 0, 0]] * 50
            states[29] = [hue, 100, 100, 0]
            lights = lights or {"table front": {"off": "a dark cover"}, "footwell": {"off": "a dark cover"},
                                "wall unit": {"off": "a dark cover"}, "pc": {"off": "a dark cover"}}
        else:
            states = [[hue, 100, 100, 0]] * 50
            lights = lights or {"table front": {"hue": hue, "sat": 100, "brightness": 100},
                                "footwell": {"hue": (hue + 20) % 360, "sat": 90, "brightness": 75},
                                "wall unit": {"hue": hue, "sat": 100, "brightness": 40},
                                "pc": {"hue": hue, "sat": 100, "brightness": 100}}
        self.renders[cover] = {"states": states, "pinned": [{"place": "streamdeck", "hue": hue, "sat": 100}],
                               "under": [hue, 100], "palette": [{"hue": hue, "sat": 100, "weight": 1.0, "x": 0.5}],
                               "lights": lights, "pc": {"ARGB_V2_1": {"0": [0, 0, 255], "1": [0, 0, 250]}}}
