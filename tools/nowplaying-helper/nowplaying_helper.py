#!/usr/bin/env python3
"""Now Playing helper for the Stream Deck Homebridge plugin.

Keeps a push connection to one Apple TV with pyatv and serves what it is
playing over HTTP, for the plugin's Now Playing action:

  GET  /nowplaying          JSON: app, title, artist, series, position, audioFormat
                            (atmos / hires / lossless / "", as playing), ...; volume and
                            muted of the LG TV, when one is on (its volume is what the
                            Apple TV's volume buttons change, over HDMI-CEC); helperVersion
  GET  /artwork?v=<id>      current artwork, 404 if none
  GET  /appicon?v=<appId>   App Store icon of that app, 404 if none
  POST /command/<name>      play_pause | next | previous | volume_up | volume_down |
                            skip_forward | skip_backward (?seconds=N, default 10) |
                            shuffle (on / off) | repeat (off → all → one → off)
  GET  /power/devices       JSON: {"devices": [{id, name, kind, model}], "scannedAt": ...}
                            plugs whose power the helper can read (?rescan=1 to look again)
  GET  /power?device=<id>   JSON: name, on, watts, volts, amps, kwh of one of those plugs
                            (null where not reported; Tapo kwh is today's). &fresh=1
                            reads the plug now instead of from the 2 s cache
  GET  /power?bridge=<ip:port>&aid=<n>
                            the same for one Homebridge accessory (Eve characteristics)
  GET  /tv                  JSON: {"tvs": [...]} status of each LG webOS TV (?tv=<id> for one):
                            on, input, inputs, picture mode, dynamic range (SDR / HDR /
                            Dolby Vision), Game Optimizer, tone mapping (on / off / HGIG),
                            picture mode and brightness, volume and mute, eARC (eArc:
                            on / off) and sound output (soundOutput: external_arc, ...)
  POST /tv/input?tv=<id>&input=<HDMI_2>
                            switches the TV to that input
  POST /tv/volume?tv=<id>&level=<0-100>
                            sets the TV's own volume (TV Status, sound on the TV speakers)
  GET  /lights              JSON: {"lights": [{id, name, model}], "looks": {id: [look, ...]}}
                            Tapo lights (bulbs, light strips) and the looks saved for each
  POST /lights/learn?light=<id>&look=<name>
                            saves the light's current look (colour, brightness, effect) as <name>
  POST /lights/apply?light=<id>&look=<name>
                            sets that look again, only if the light is on: 204 set,
                            409 the light is off, 404 no such look
  POST /smart/sync          JSON body: a Stream Deck's Smart Panel state; answers the shared
                            state, so every Stream Deck shows the same panels, and the
                            shared times (power supply, when each scene was set)
  POST /lights/auto         (this Mac only; other machines are ignored)
                            JSON body: the table light setup (light, scenes and the switches
                            it depends on, as bridge / aid / iid). The helper then watches
                            those switches itself, Stream Deck or not, and sets the scene's
                            look when a scene is newly set and every condition holds.
                            An empty body ({}) turns it off. GET returns the setup.

LG TVs are those of Homebridge's webostv platform (or --lgtv-ip). The first
connection shows a pairing prompt on the TV: accept it with the remote. The key
is kept in --lgtv-key-dir. Signal format and ALLM are not readable over the
network; Game Optimizer is what ALLM switches the TV to.

Plugs are read directly, not through Homebridge, using what Homebridge's
config.json already holds:
  - Tapo (P110, P115, P116M, ...; Matter ones too): the Tapo login of the Tapo
    platform, or $TAPO_USERNAME / $TAPO_PASSWORD. Found by trying every address
    on the local /24 (or --power-subnet).
  - Tuya (protocol 3.1 / 3.3): the TuyaLan devices that have voltsId, ampsId or
    wattsId set, with their id and key. Standard power DPs (18 mA, 19 W x10,
    20 V x10) are used when the device sends them, else the configured ones.
  - WiZ sockets: the WiZ platform's hosts.
  - Homebridge accessories with Eve power characteristics, read from the bridges
    on this Mac.

With --username/--password (or $NOWPLAYING_HELPER_USERNAME/_PASSWORD) every
request needs that Basic auth login; a wrong one gets 401 "Helper login wrong".

/power reads the bridge's own HomeKit data, because Homebridge UI's API leaves
the Eve power characteristics out. It needs Homebridge in insecure mode (-I,
which Homebridge UI turns on for accessory control) and the bridge PIN, read
from ~/.homebridge/config.json unless --hap-pin is given. Only bridges on a
private network address are read.

Homebridge's API drops the custom title/artist characteristics that Apple TV
Enhanced publishes, which is why this runs beside Homebridge instead of
reading from it. It is a separate process and does not touch Homebridge.

Run it with the Python in Apple TV Enhanced's venv, which already has pyatv:

  ~/.homebridge/appletv-enhanced/.venv/bin/python3 nowplaying_helper.py \
      --id AA:BB:CC:DD:EE:FF \
      --credentials-file ~/.homebridge/appletv-enhanced/<device folder>/credentials.txt
"""

import argparse
import asyncio
import base64
import hashlib
import hmac
import ipaddress
import json
import logging
import os
import re
import socket
import struct
import time
import zlib
from pathlib import Path

import pyatv
from aiohttp.web_log import AccessLogger
from aiohttp import ClientSession, ClientTimeout, DummyCookieJar, WSMsgType, web
from cryptography.hazmat.primitives import padding as sym_padding
from cryptography.hazmat.primitives.ciphers import Cipher, algorithms, modes
from pyatv.const import DeviceState, FeatureName, FeatureState, Protocol, RepeatState, ShuffleState
from pyatv.interface import AudioListener, DeviceListener, PushListener

LOG = logging.getLogger("nowplaying")

# Sent in /nowplaying and /tv, so the plugin can tell an outdated helper from a missing value.
HELPER_VERSION = "1.59.11"

RECONNECT_DELAY = 10  # seconds between connection attempts
ARTWORK_SIZE = 300  # pixels, requested from the Apple TV
ICON_RETRY_MISSING = 6 * 3600  # seconds before asking the App Store again for an unlisted app
ICON_RETRY_ERROR = 60  # seconds before retrying after a network error
BUNDLE_ID = re.compile(r"^[A-Za-z0-9][A-Za-z0-9.\-_]{0,200}$")

# tvOS-only bundle ids that the App Store does not list, mapped to the listing
# whose icon stands in for them (a lookup query). Apple's own apps mostly.
ICON_ALIASES = {
    "com.apple.TVMusic": "id=1108187390",  # Apple Music
    "com.apple.TVWatchList": "id=1174078549",  # Apple TV
    "com.apple.TVMovies": "id=1174078549",  # Apple TV
    "com.apple.podcasts": "id=525463029",  # Apple Podcasts
    "com.apple.Fitness": "id=1208224953",  # Apple Fitness
    "com.jio.media.jioondemand": "bundleId=in.startv.hotstar",  # JioCinema, now JioHotstar
}


class NowPlaying(PushListener, DeviceListener, AudioListener):
    """Latest state pushed by the Apple TV, plus artwork and app icons."""

    def __init__(self) -> None:
        self.atv = None
        self.playing = None
        self.updated_at = 0.0
        self.app_name = None
        self.app_id = None
        self.artwork = None  # (bytes, mimetype)
        self.artwork_id = None
        self.artwork_requested = None
        self.app_icons = {}  # bundle id -> (icon or None, retry-after monotonic time or None)
        self.lost = asyncio.Event()
        # The Apple TV's own volume (0-100). With the sound on an eARC device it follows that
        # device over HDMI-CEC, and is 0 while it is muted (a mute from the Apple TV remote goes
        # to the eARC device, not the TV, so the TV does not know).
        self.atv_volume = None
        self.last_app = None  # (name, bundle id): the last app the Apple TV reported

    # Connection ------------------------------------------------------------

    def attach(self, atv) -> None:
        self.atv = atv
        self.lost.clear()
        atv.listener = self
        atv.push_updater.listener = self
        atv.push_updater.start()
        try:
            atv.audio.listener = self
            self.atv_volume = atv.audio.volume
            LOG.info("Apple TV audio output: %s", self._outputs_text(atv.audio.output_devices))
            ids = {str(getattr(atv.service, "identifier", "") or "")[:8]} | {str(x)[:8] for x in (getattr(getattr(atv, "device_info", None), "output_device_id", None),) if x}
            LOG.info("Apple TV's own ids: %s", ", ".join(sorted(i for i in ids if i)) or "?")
        except Exception as exc:  # no volume over these protocols
            LOG.info("Apple TV volume not readable: %s", exc)
            self.atv_volume = None
        self._refresh_app()

    def detach(self) -> None:
        if self.atv is not None:
            try:
                self.atv.close()
            except Exception:  # already closed
                pass
        self.atv = None
        self.atv_volume = None
        self.last_app = None  # (name, bundle id): the last app the Apple TV reported
        self.playing = None
        self.artwork = None
        self.artwork_id = None
        self.artwork_requested = None

    # AudioListener ---------------------------------------------------------

    def volume_update(self, old_level: float, new_level: float) -> None:
        LOG.debug("Apple TV volume %s -> %s", old_level, new_level)
        self.atv_volume = new_level

    def volume_device_update(self, output_device, old_level: float, new_level: float) -> None:
        pass

    def outputdevices_update(self, old_devices, new_devices) -> None:
        LOG.info("Apple TV audio output: %s", self._outputs_text(new_devices))

    @staticmethod
    def _outputs_text(devices) -> str:
        return ", ".join(f"{d.name or '?'} (vol {d.volume:.0f}, id {str(d.identifier)[:8]})" for d in devices or []) or "none listed (the TV's speakers / HDMI)"

    def outputs(self):
        """The Apple TV's audio outputs now (names), or None when unknown."""
        if self.atv is None:
            return None
        try:
            return [d.name for d in self.atv.audio.output_devices if d.name]
        except Exception:
            return None

    def brief(self):
        """The Apple TV's app and power, for TV Status (which shows the app on its input)."""
        if self.atv is None:
            return None
        on = None
        try:
            from pyatv.const import PowerState

            power = self.atv.power.power_state
            on = True if power == PowerState.On else False if power == PowerState.Off else None
        except Exception:  # power not readable over these protocols
            on = None
        name, app_id = (self.app_name, self.app_id) if self.app_name else (self.last_app or (None, None))
        return {"app": name, "appId": app_id, "on": on, "playing": bool(self.app_name)}

    def atv_muted(self) -> bool:
        """The Apple TV's volume is 0: muted (or turned all the way down) on the eARC device."""
        return self.atv_volume is not None and self.atv_volume <= 0

    # PushListener ----------------------------------------------------------

    def playstatus_update(self, updater, playstatus) -> None:
        self.playing = playstatus
        self.updated_at = time.monotonic()
        self._refresh_app()

        # The hash changes with the item, so it is a cheap "new artwork?" check.
        if playstatus.hash != self.artwork_requested:
            self.artwork_requested = playstatus.hash
            asyncio.ensure_future(self._fetch_artwork(playstatus.hash))

    def playstatus_error(self, updater, exception) -> None:
        LOG.warning("Push update error: %s", exception)

    # DeviceListener --------------------------------------------------------

    def connection_lost(self, exception) -> None:
        LOG.warning("Connection to Apple TV lost: %s", exception)
        self.lost.set()

    def connection_closed(self) -> None:
        LOG.info("Connection to Apple TV closed")
        self.lost.set()

    # Data ------------------------------------------------------------------

    def _refresh_app(self) -> None:
        try:
            app = self.atv.metadata.app if self.atv else None
        except Exception:  # not supported by the connected protocols
            app = None
        self.app_name = app.name if app else None
        self.app_id = app.identifier if app else None
        if app and app.name:
            # The Apple TV names only the app playing media (no foreground app over the
            # network): TV Status keeps the last one while nothing plays.
            self.last_app = (app.name, app.identifier)

    async def _fetch_artwork(self, requested) -> None:
        try:
            art = await self.atv.metadata.artwork(width=ARTWORK_SIZE, height=ARTWORK_SIZE)
        except Exception as exc:
            LOG.debug("No artwork: %s", exc)
            art = None

        if requested != self.artwork_requested:
            return  # a newer item arrived while this one was loading

        if art and art.bytes:
            self.artwork = (art.bytes, art.mimetype or "image/png")
            self.artwork_id = hashlib.sha1(art.bytes).hexdigest()[:12]
        else:
            self.artwork = None
            self.artwork_id = None

    async def app_icon(self, session: ClientSession, bundle_id: str, countries):
        """App Store icon for a bundle id, or for the listing that stands in for it.

        A missing listing is remembered for hours, a network error for a minute,
        so one failed lookup does not leave an app without its icon.
        """
        cached = self.app_icons.get(bundle_id)
        if cached and (cached[1] is None or time.monotonic() < cached[1]):
            return cached[0]

        query = ICON_ALIASES.get(bundle_id, f"bundleId={bundle_id}")
        icon = None
        failed = False
        for country in countries:
            try:
                url = f"https://itunes.apple.com/lookup?{query}&country={country}"
                async with session.get(url) as resp:
                    data = await resp.json(content_type=None)
                results = data.get("results") or []
                if not results:
                    continue
                art_url = results[0].get("artworkUrl512") or results[0].get("artworkUrl100")
                if not art_url:
                    continue
                async with session.get(art_url) as resp:
                    if resp.status == 200:
                        icon = (await resp.read(), resp.content_type or "image/png")
                        break
                    failed = True
            except Exception as exc:
                failed = True
                LOG.debug("App icon lookup failed for %s (%s): %s", bundle_id, country, exc)

        if icon:
            self.app_icons[bundle_id] = (icon, None)
        else:
            delay = ICON_RETRY_ERROR if failed else ICON_RETRY_MISSING
            self.app_icons[bundle_id] = (None, time.monotonic() + delay)
            LOG.info("No icon for %s (%s)", bundle_id, "lookup failed" if failed else "not in the App Store")
        return icon

    def audio_format(self) -> str:
        """The format actually playing (Apple Music): "atmos", "dolby" (Dolby Audio), "hires",
        "lossless" or "".
        From the MRP content item's activeFormat, which pyatv keeps but does not expose, so
        this reaches into it and gives "" if that ever changes."""
        try:
            for instance in self.atv.metadata.instances:
                psm = getattr(instance, "psm", None)
                metadata = psm.playing.metadata if psm else None
                if metadata is None or not metadata.HasField("activeFormat"):
                    continue
                active = metadata.activeFormat
                tier = active.tier if active.HasField("tier") else 0
                # The tier can say HighQualityStereo while the codec is ALAC (checked live), so
                # the codec (a four-character code) decides too.
                codec = active.codec.to_bytes(4, "big").decode("latin-1") if active.codec else ""
                # Dolby Atmos only while it plays spatial: the Atmos stream (ec+3, 9.1.6) without
                # `spatialized` is what the Apple TV shows as Dolby Audio (checked live). The tier
                # can say HighResolutionLossless for it, so Dolby is decided before lossless.
                dolby = codec in ("ac-3", "ec-3", "ec+3", "ac-4") or active.multiChannel
                if active.spatialized or (tier == 5 and not dolby):
                    return "atmos"
                if dolby:
                    return "dolby"
                # "qlac": the protected ALAC Apple Music streams (the Apple TV shows Lossless).
                if tier in (3, 4) or codec in ("alac", "qlac"):
                    return "hires" if tier == 4 or active.sampleRate > 48000 else "lossless"
                return ""
        except Exception as exc:
            LOG.debug("No audio format: %s", exc)
        return ""

    def to_json(self) -> dict:
        if self.atv is None:
            return {"connected": False}

        base = {"connected": True, "app": self.app_name, "appId": self.app_id}
        playing = self.playing
        if playing is None:
            return {**base, "state": "idle"}

        position = playing.position
        if position is not None and playing.device_state == DeviceState.Playing:
            position += time.monotonic() - self.updated_at
            if playing.total_time:
                position = min(position, playing.total_time)

        return {
            **base,
            "state": playing.device_state.name.lower(),
            "mediaType": playing.media_type.name.lower(),
            "title": playing.title,
            "artist": playing.artist,
            "album": playing.album,
            "series": playing.series_name,
            "season": playing.season_number,
            "episode": playing.episode_number,
            "position": position,
            "total": playing.total_time,
            "artworkId": self.artwork_id,
            "audioFormat": self.audio_format(),
            **self.shuffle_repeat(),
        }

    def available(self, feature) -> bool:
        try:
            return self.atv.features.in_state(FeatureState.Available, feature)
        except Exception:
            return False

    def shuffle_repeat(self) -> dict:
        """Shuffle ("off" / "on") and repeat ("off" / "all" / "one"), with whether the app
        playing can change them now (Apple Music, Podcasts; not most video apps)."""
        playing = self.playing
        try:
            shuffle = playing.shuffle
        except Exception:
            shuffle = None
        try:
            repeat = playing.repeat
        except Exception:
            repeat = None
        out = {
            "shuffle": None if shuffle is None else ("off" if shuffle == ShuffleState.Off else "on"),
            "repeat": None if repeat is None else {RepeatState.Off: "off", RepeatState.All: "all", RepeatState.Track: "one"}.get(repeat),
            "canShuffle": self.available(FeatureName.SetShuffle),
            "canRepeat": self.available(FeatureName.SetRepeat),
            # AutoPlay (read only: the Apple TV takes no command for it from a remote).
            "autoplay": self._autoplay(),
        }
        # Paused, the Apple TV stops offering shuffle and repeat: the same app keeps what it had
        # while playing (so the picker still shows them).
        if out["canShuffle"] or out["canRepeat"]:
            self._sr_last = (self.app_id, dict(out))
        else:
            last = getattr(self, "_sr_last", None)
            if last and last[0] == self.app_id and self.app_id:
                out = {**last[1], **{k: v for k, v in out.items() if v is not None and k not in ("canShuffle", "canRepeat")}}
        return out

    def _autoplay(self):
        info = queue_end_info(self.atv)
        if info is None or info[0] is None:
            return None
        return "on" if info[0] == QUEUE_END_AUTOPLAY else "off"


def load_credentials(args) -> dict:
    """Credentials per protocol, from a file and/or the command line.

    The file may hold a JSON object ({"companion": ..., "airplay": ...}) or a
    single companion credential string, which is what Apple TV Enhanced pairs.
    """
    credentials = {}

    if args.credentials_file:
        text = Path(args.credentials_file).expanduser().read_text().strip()
        try:
            data = json.loads(text)
        except ValueError:
            data = None

        if isinstance(data, dict):
            for key, protocol in (("companion", Protocol.Companion), ("airplay", Protocol.AirPlay)):
                if data.get(key):
                    credentials[protocol] = data[key]
        elif text:
            credentials[Protocol.Companion] = text

    if args.companion_credentials:
        credentials[Protocol.Companion] = args.companion_credentials
    if args.airplay_credentials:
        credentials[Protocol.AirPlay] = args.airplay_credentials

    return credentials


async def connect_loop(state: NowPlaying, device_id: str, credentials: dict) -> None:
    """Connects, waits for the connection to drop, and reconnects. Never gives up."""
    loop = asyncio.get_running_loop()

    while True:
        try:
            configs = await pyatv.scan(loop, identifier=device_id, timeout=10)
            if not configs:
                raise RuntimeError(f"Apple TV {device_id} not found on the network")

            config = configs[0]
            for protocol, value in credentials.items():
                config.set_credentials(protocol, value)

            atv = await pyatv.connect(config, loop)
            state.attach(atv)
            LOG.info("Connected to %s", config.name)
            await state.lost.wait()
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            LOG.warning("Apple TV connection failed: %s", exc)

        state.detach()
        await asyncio.sleep(RECONNECT_DELAY)


# Eve power characteristics, by the first block of their UUID.
EVE_POWER = {
    "E863F10D": "watts",  # Consumption
    "E863F10A": "volts",  # Voltage
    "E863F126": "amps",  # Electric current
    "E863F10C": "kwh",  # Total consumption
}
HAP_CACHE_SECONDS = 2  # one bridge read serves every energy key polled at the same time


def homebridge_pin(args):
    """The bridge PIN: --hap-pin, else the bridge section of Homebridge's config.json."""
    if args.hap_pin:
        return args.hap_pin
    try:
        config = json.loads(Path(args.homebridge_config).expanduser().read_text())
        return config.get("bridge", {}).get("pin")
    except (OSError, ValueError) as exc:
        LOG.warning("Cannot read the bridge PIN from %s: %s", args.homebridge_config, exc)
        return None


class HapReader:
    """Reads /accessories from Homebridge bridges (insecure mode), cached briefly."""

    def __init__(self, args) -> None:
        self.args = args
        self.cache = {}  # "host:port" -> (time read, accessories)

    async def accessories(self, session: ClientSession, host: str, port: int) -> dict:
        key = f"{host}:{port}"
        cached = self.cache.get(key)
        if cached and time.monotonic() - cached[0] < HAP_CACHE_SECONDS:
            return cached[1]
        pin = homebridge_pin(self.args)
        if not pin:
            raise web.HTTPServiceUnavailable(text="No bridge PIN: pass --hap-pin")
        async with session.get(f"http://{key}/accessories", headers={"Authorization": pin}) as response:
            if response.status in (401, 470):
                raise web.HTTPServiceUnavailable(
                    text="Bridge refused the PIN: is Homebridge in insecure mode (-I)?"
                )
            response.raise_for_status()
            data = await response.json(content_type=None)
        self.cache[key] = (time.monotonic(), data)
        return data


def power_of(data: dict, aid: int) -> dict:
    """Eve power readings of one accessory, null where it does not report them."""
    readings = {name: None for name in EVE_POWER.values()}
    for accessory in data.get("accessories", []):
        if accessory.get("aid") != aid:
            continue
        for service in accessory.get("services", []):
            for characteristic in service.get("characteristics", []):
                name = EVE_POWER.get(str(characteristic.get("type", "")).upper()[:8])
                value = characteristic.get("value")
                if name and isinstance(value, (int, float)):
                    readings[name] = value
    return readings


# Table light ------------------------------------------------------------------

TABLE_POLL_SECONDS = 2
TABLE_LIGHT_SECONDS = 4  # how often the light's on / off is read (the Stream Decks' night blackout)
TABLE_WINDOW_SECONDS = 180  # a scene's look may still be set this long after the scene changed
TABLE_SETTLE_SECONDS = 3  # after the scene logic finished (lock off, scene set), before the look
TABLE_NO_LOCK_SECONDS = 15  # the lock never seen: the look once the scene has been set this long


def _short_type(value) -> str:
    """A HAP characteristic type in short form: "25" for On, whatever form the bridge sends."""
    text = str(value or "").upper()
    if "-" in text:
        text = text.split("-", 1)[0]
    return text.lstrip("0") or "0"


# On, OccupancyDetected, MotionDetected, Active: whichever the service has, in this order.
ACTIVE_TYPES = ("25", "71", "22", "B0")


class TableAuto:
    """Sets the table light to the set scene's saved look, watching Homebridge itself.

    The plugin sends the setup (POST /lights/auto); it is kept in table-auto.json so the
    helper goes on after a restart without Stream Deck. Each switch is a bridge
    ("host:port"), an accessory id and a service iid, read over the bridge's HAP /accessories.
    """

    def __init__(self, args, hap: HapReader, plugs) -> None:
        self.hap = hap
        self.plugs = plugs
        self.file = Path(args.lgtv_key_dir).expanduser() / "table-auto.json"
        try:
            self.setup = json.loads(self.file.read_text())
        except (OSError, ValueError):
            self.setup = {}
        self.album = None  # AlbumLight, set by main
        self.album_gate = False
        self.album_scene = ""
        self.seen = None  # the scene switch on at the last poll ("" none; None: not read yet)
        self.since = 0.0  # when it came on
        self.handled = True
        self.ran = False  # since then, the scene logic was seen running (lock on, or scene set off)
        self.quiet_since = None  # since when it has been done (lock off, scene set on)
        self.warned = set()
        self.ignored = set()  # other machines whose setup was ignored (logged once)
        self.why = ""  # why the look is not on yet (logged if the window passes)
        self.light_on = None  # the light on now (read every TABLE_LIGHT_SECONDS; None: unknown)
        self.supply_on = None  # the power supply's sensor at the last poll (None: unknown or unset)
        self.quiet_from = None  # since when the scene logic is idle (lock off, scene set); None: busy
        self.look_set_at = 0.0  # when the scene logic last set the light's look
        self.spot = None  # SupplySpot, set by main
        self.light_read_at = 0.0

    def configure(self, setup: dict) -> None:
        if setup == self.setup:
            return
        self.setup = setup
        self.file.parent.mkdir(parents=True, exist_ok=True)
        self.file.write_text(json.dumps(setup, indent=2))
        LOG.info("Table light: setup %s", "saved" if setup.get("light") else "cleared")

    async def _states(self, session) -> dict:
        """Every bridge the setup names, read once: "host:port" -> accessories."""
        refs = [s["ref"] for s in self.setup.get("scenes", [])]
        refs += [self.setup.get(k) for k in ("set", "executing", "supply", "album")]
        refs += self.setup.get("needOn", []) + self.setup.get("needOff", [])
        bridges = {}
        for bridge in {ref["bridge"] for ref in refs if ref}:
            host, _, port = bridge.rpartition(":")
            try:
                bridges[bridge] = await self.hap.accessories(session, host, int(port))
                self.warned.discard(bridge)
            except Exception as exc:
                if bridge not in self.warned:
                    self.warned.add(bridge)
                    LOG.warning("Table light: bridge %s not readable: %s", bridge, getattr(exc, "text", exc))
        return bridges

    @staticmethod
    def _active(bridges: dict, ref):
        """True / False when the switch (or sensor) is on / off, None when unknown or unset."""
        if not ref:
            return None
        data = bridges.get(ref["bridge"])
        if not data:
            return None
        for accessory in data.get("accessories", []):
            if accessory.get("aid") != ref["aid"]:
                continue
            for service in accessory.get("services", []):
                if ref.get("iid") is not None and service.get("iid") != ref["iid"]:
                    continue
                values = {_short_type(c.get("type")): c.get("value") for c in service.get("characteristics", [])}
                for kind in ACTIVE_TYPES:
                    if kind in values and values[kind] is not None:
                        return bool(values[kind])
        return None

    async def poll(self, session, plug_session) -> None:
        self.album_gate = False
        await self._poll_scene(session, plug_session)
        if self.album is not None:
            await self.album.step(plug_session, self)
        # After the album colours (handed back in a power cut), so the spot goes over the look.
        if self.spot is not None and self.setup.get("light"):
            await self.spot.step(plug_session, self)

    async def _poll_scene(self, session, plug_session) -> None:
        light = self.setup.get("light")
        if not light:
            return
        bridges = await self._states(session)
        if not bridges:
            return
        on = lambda ref: self._active(bridges, ref)
        scenes = self.setup.get("scenes", [])
        scenes_on = [s for s in scenes if on(s["ref"]) is True]
        scene = scenes_on[0]["look"] if len(scenes_on) == 1 else ""

        now = time.monotonic()
        lock = self.setup.get("executing")
        locked = on(lock) is True
        is_set = on(self.setup.get("set")) is not False
        self.supply_on = on(self.setup.get("supply"))
        if locked or not is_set:
            self.quiet_from = None
        elif self.quiet_from is None:
            self.quiet_from = now
        # Album colours: under the same conditions as the scene's look, once it is set (a
        # scene on and settled, power on, every "must be on / off" switch as it should be).
        self.album_scene = scene
        self.album_gate = bool(
            scene
            and not locked
            and is_set
            and on(self.setup.get("supply")) is not False
            # The album colours' own on / off switch (none set: always on).
            and on(self.setup.get("album")) is not False
            # Not while the Stream Deck spot shows the power (red, then green once back).
            and not (self.spot and self.spot.busy)
            and all(on(ref) is True for ref in self.setup.get("needOn", []))
            and all(on(ref) is False for ref in self.setup.get("needOff", []))
        )
        if scene != self.seen:
            # The scene already on when the helper starts is left alone.
            self.handled = scene == "" or self.seen is None
            self.seen = scene
            self.since = now
            self.ran = False
            self.quiet_since = None
            self.why = ""
        elif self.handled and scene and (locked or not is_set):
            # The same scene set again (a reset): its lights are set again, so the look too.
            LOG.info("Table light: %s set again", scenes_on[0].get("name") or scene)
            self.handled = False
            self.since = now
            self.ran = False
            self.quiet_since = None
            self.why = ""
        if self.handled:
            return
        self.album_gate = False  # the scene's own look first
        if now - self.since > TABLE_WINDOW_SECONDS:
            self.handled = True
            LOG.info("Table light: %s not set: %s", scenes_on[0].get("name") or scene if scenes_on else scene,
                     self.why or "the scene did not finish setting")
            return

        # The look goes on only once the scene is completely set: the scene logic has run (its
        # lock on, or "scene is set" off) and finished (lock off, "scene is set" on), plus a
        # moment, so the scene's own lights do not overwrite it.
        if locked or not is_set:
            self.ran = True
            self.quiet_since = None
            return
        if self.quiet_since is None:
            self.quiet_since = now
        if self.ran:
            if now - self.quiet_since < TABLE_SETTLE_SECONDS:
                return
        elif now - self.since < (TABLE_NO_LOCK_SECONDS if lock else TABLE_SETTLE_SECONDS):
            return
        set_scene = scene

        if on(self.setup.get("supply")) is False:
            self.why = "power cut"
            return
        need_on = self.setup.get("needOn", [])
        need_off = self.setup.get("needOff", [])
        not_on = sum(1 for ref in need_on if on(ref) is not True)
        not_off = sum(1 for ref in need_off if on(ref) is not False)
        if not_on or not_off:
            self.why = f"{not_on} of the switches that must be on are not, {not_off} that must be off are not"
            return
        self.handled = True
        name = scenes_on[0].get("name") or set_scene
        try:
            done = await self.plugs.apply_look(plug_session, light, set_scene)
            self.look_set_at = time.monotonic()
            LOG.info("Table light: %s", f"set to {name}" if done else f"off, {name} not set")
        except KeyError:
            LOG.info("Table light: no look saved for %s", name)
        except Exception as exc:
            LOG.warning("Table light: %s failed: %s", name, exc)

    async def run(self, session, plug_session) -> None:
        if self.setup.get("light"):
            LOG.info("Table light: watching %d scenes", len(self.setup.get("scenes", [])))
        while True:
            try:
                await self.poll(session, plug_session)
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                LOG.warning("Table light: %s", exc)
            await self.read_light(plug_session)
            await asyncio.sleep(TABLE_POLL_SECONDS)

    async def read_light(self, plug_session) -> None:
        """The light's on / off, for the Stream Decks (their night blackout)."""
        light = self.setup.get("light")
        if not light:
            self.light_on = None
            return
        if time.monotonic() - self.light_read_at < TABLE_LIGHT_SECONDS:
            return
        self.light_read_at = time.monotonic()
        try:
            on = await self.plugs.light_is_on(plug_session, light)
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            LOG.debug("Table light: state not read: %s", exc)
            on = None
        if on != self.light_on and on is not None:
            LOG.info("Table light: %s", "on" if on else "off")
        self.light_on = on


# The power supply at the Stream Deck's segment ------------------------------

SPOT_SETTLE_SECONDS = 2.5  # after the scene logic is done (lock off, scene set), before the spot
SPOT_GREEN_SECONDS = 10  # the supply back: green this long, then the look from before
SPOT_RED = [0, 100, 100, 0]  # segment states [hue, sat, brightness, 0] as the strip takes them
SPOT_GREEN = [120, 100, 100, 0]
SPOT_OFF = [0, 0, 0, 0]  # a segment off (brightness 0)


class SupplySpot:
    """The Stream Deck's segment of the table strip shows the power supply: red while it is out,
    green for a while once it is back, then the light's look from before. The rest of the strip
    keeps its look (when the light was off, only that segment lights). Each change waits for the
    scene logic to be done, so it is not overwritten by the scene's own lights."""

    def __init__(self, plugs, folder: Path) -> None:
        self.plugs = plugs
        self.map_file = folder / "strip-map.json"
        self.file = folder / "supply-spot.json"  # kept over a restart during a power cut
        try:
            state = json.loads(self.file.read_text())
        except (OSError, ValueError):
            state = {}
        self.phase = state.get("phase", "")  # "" none, "red", "green"
        self.base = state.get("base")  # the light's look before the spot (None: it was off)
        self.green_at = 0.0
        self.green_from_look = 0.0
        self.last_supply = None
        self.changed_at = 0.0  # when the supply last changed

    @property
    def busy(self) -> bool:
        return bool(self.phase)

    def _save(self) -> None:
        try:
            if self.phase:
                self.file.write_text(json.dumps({"phase": self.phase, "base": self.base}))
            else:
                self.file.unlink(missing_ok=True)
        except OSError:
            pass

    def _segment(self):
        try:
            return int(json.loads(self.map_file.read_text())["landmarks"]["streamdeck"])
        except (OSError, ValueError, KeyError, TypeError):
            return None

    @staticmethod
    def _states(base, total: int = 50) -> list:
        """The light's look as one state per segment (off: every segment off)."""
        if not base:
            return [list(SPOT_OFF) for _ in range(total)]
        rule = base.get("segment_effect") or {}
        if rule.get("enable") and rule.get("states"):
            states = [list(SPOT_OFF) for _ in range(total)]
            segs = rule.get("segments") or list(range(len(rule["states"])))
            for i, seg in enumerate(segs):
                if 0 <= seg < total:
                    states[seg] = list(rule["states"][min(i, len(rule["states"]) - 1)])
            return states
        if base.get("color_temp"):
            one = [0, 0, 100, 0]  # a white (the strip's segments take colours only)
        else:
            one = [int(base.get("hue") or 0), int(base.get("saturation") or 0), 100, 0]
        return [list(one) for _ in range(total)]

    def _rule(self, base, states) -> dict:
        rule = dict((base or {}).get("segment_effect") or {})
        bright = rule.get("brightness") or (base or {}).get("brightness") or 100
        return {**rule, "name": "Power", "custom": 1, "enable": 1, "brightness": int(bright),
                "type": "none", "speed": 0, "carousel": 0,
                "segments": list(range(len(states))), "states": states,
                "display_colors": states[:: max(1, len(states) // 4)][:4]}

    async def _show(self, plug_session, light, colour) -> bool:
        seg = self._segment()
        if seg is None:
            LOG.info("Table light: no Stream Deck segment saved, power spot not shown")
            return False
        states = self._states(self.base)
        states[seg] = list(colour)
        if self.base is None:
            await self.plugs.set_light_on(plug_session, light, True)
        return await self.plugs.apply_segments(plug_session, light, self._rule(self.base, states))

    async def _restore(self, plug_session, light, table) -> None:
        if table.look_set_at > self.green_from_look and table.album_scene:
            # The scene logic set its look meanwhile: that look, without the spot.
            try:
                await self.plugs.apply_look(plug_session, light, table.album_scene)
                return
            except KeyError:
                pass
        if self.base is None:
            await self.plugs.set_light_on(plug_session, light, False)
        else:
            await self.plugs.apply_saved(plug_session, light, self.base, "the look before the power spot")

    async def step(self, plug_session, table) -> None:
        light = table.setup.get("light")
        if not table.setup.get("supply") or table.supply_on is None:
            return
        now = time.monotonic()
        if table.supply_on != self.last_supply:
            self.last_supply = table.supply_on
            self.changed_at = now
        # The scene logic done (lock off, scene set) for a moment, counted from the supply's
        # change too: a scene the power cut sets runs first.
        settled = table.quiet_from is not None and now - max(table.quiet_from, self.changed_at) >= SPOT_SETTLE_SECONDS
        try:
            if table.supply_on is False and self.phase != "red":
                if not settled:
                    return
                if self.phase != "green":
                    self.base = await self.plugs.snapshot(plug_session, light)
                if await self._show(plug_session, light, SPOT_RED):
                    self.phase = "red"
                    self._save()
                    LOG.info("Table light: power cut, Stream Deck spot red (%s)", "the rest as it was" if self.base else "the rest off")
            elif table.supply_on is True and self.phase == "red":
                if not settled:
                    return
                if await self._show(plug_session, light, SPOT_GREEN):
                    self.phase = "green"
                    self.green_at = now
                    self.green_from_look = table.look_set_at
                    self._save()
                    LOG.info("Table light: power back, Stream Deck spot green for %ds", SPOT_GREEN_SECONDS)
            elif self.phase == "green" and now - self.green_at >= SPOT_GREEN_SECONDS:
                self.phase = ""
                self._save()
                await self._restore(plug_session, light, table)
                LOG.info("Table light: power spot done, the look from before back")
        except Exception as exc:
            LOG.warning("Table light: power spot: %s", exc)


# Album colours on the table light --------------------------------------------

STRIP_SEGMENTS = 50  # the light strip's segments (numbered 0-49)
ALBUM_HOLD_SECONDS = 30  # paused: the album colours stay this long, then the scene's look
ALBUM_SETTLE_SECONDS = 1.0  # a new cover is used once it has stayed this long (skipping)
ALBUM_MIN_GAP_SECONDS = 1.5  # at most one change to the light this often
ALBUM_SIZE = 48  # the cover is read at this size (pixels a side)
ALBUM_DRIFT_SECONDS = 4  # the gradient's slow sway: one small step this often
ALBUM_DRIFT_SWING = 0.12  # how far it sways (of the desk's width), either way
ALBUM_MOTION = False  # the glow moves (sway, wave, eased changes); off: still, a new cover at once
ALBUM_DRIFT_PERIOD = 120  # seconds for a full swing back and forth


def _is_apple_music(app_id) -> bool:
    app = (app_id or "").lower()
    return app.startswith("com.apple.") and "music" in app


def _cover_pixels(data: bytes):
    """The cover as [(x 0-1, r, g, b)]."""
    return [(x, r, g, b) for x, _, r, g, b in _cover_pixels_xy(data)]


def _cover_pixels_xy(data: bytes):
    """The cover as [(x 0-1, y 0-1 top to bottom, r, g, b)], through macOS sips (-> small BMP)."""
    import subprocess
    import tempfile

    with tempfile.TemporaryDirectory() as tmp:
        src = Path(tmp) / "cover"
        out = Path(tmp) / "cover.bmp"
        src.write_bytes(data)
        subprocess.run(
            ["/usr/bin/sips", "-s", "format", "bmp", "-z", str(ALBUM_SIZE), str(ALBUM_SIZE), str(src), "--out", str(out)],
            check=True, capture_output=True, timeout=10,
        )
        bmp = out.read_bytes()
    offset = struct.unpack_from("<I", bmp, 10)[0]
    width, height, _, bpp = struct.unpack_from("<iiHH", bmp, 18)
    step = bpp // 8
    if step not in (3, 4):
        raise ValueError(f"unexpected BMP depth {bpp}")
    stride = (width * step + 3) & ~3
    pixels = []
    rows = abs(height)
    for row in range(rows):
        base = offset + row * stride
        # BMP rows run bottom up unless the height is negative.
        y = (row + 0.5) / rows if height < 0 else 1 - (row + 0.5) / rows
        for col in range(width):
            b, g, r = bmp[base + col * step: base + col * step + 3]
            pixels.append(((col + 0.5) / width, y, r, g, b))
    return pixels


def _lab(r, g, b):
    def lin(c):
        c /= 255
        return c / 12.92 if c <= 0.04045 else ((c + 0.055) / 1.055) ** 2.4

    r, g, b = lin(r), lin(g), lin(b)
    x = (0.4124 * r + 0.3576 * g + 0.1805 * b) / 0.95047
    y = 0.2126 * r + 0.7152 * g + 0.0722 * b
    z = (0.0193 * r + 0.1192 * g + 0.9505 * b) / 1.08883

    def f(t):
        return t ** (1 / 3) if t > 0.008856 else 7.787 * t + 16 / 116

    fx, fy, fz = f(x), f(y), f(z)
    return 116 * fy - 16, 500 * (fx - fy), 200 * (fy - fz)


def _hsv(r, g, b):
    import colorsys

    h, s, v = colorsys.rgb_to_hsv(r / 255, g / 255, b / 255)
    return h * 360, s, v


ACCENT_HUE_STEP = 30  # accents are found per this many degrees of hue
ACCENT_SHARE = 0.004  # an accent covers at least this share of the cover


def _hotspot(places: list) -> tuple:
    """Where a colour mostly sits on the cover: the middle of its largest patch (on a 3 x 3 grid),
    not the average of all its spots (two spots in opposite corners would average to the middle,
    or to the wrong side)."""
    if not places:
        return 0.5, 0.5
    cells = {}
    for x, y in places:
        cells.setdefault((min(int(x * 3), 2), min(int(y * 3), 2)), []).append((x, y))
    best = max(cells.values(), key=len)
    return sum(p[0] for p in best) / len(best), sum(p[1] for p in best) / len(best)


def cover_palette(data: bytes, most: int = 8) -> list:
    """The cover's dominant colours, as light colours: [{hue, sat, weight, x}], 3-6 of them
    (fewer only when the cover has fewer), x being where the colour sits across the cover."""
    pixels_xy = _cover_pixels_xy(data)
    pixels = [(x, r, g, b) for x, _, r, g, b in pixels_xy]
    points = [(_lab(r, g, b), x, (r, g, b), y) for x, y, r, g, b in pixels_xy]
    # k-means in Lab, started from spread-out pixels (deterministic: the same cover, the same colours).
    k = 10
    centres = [points[0][0]]
    while len(centres) < k:
        far = max(points, key=lambda p: min(sum((a - c) ** 2 for a, c in zip(p[0], cen)) for cen in centres))
        centres.append(far[0])
    for _ in range(10):
        groups = [[] for _ in centres]
        for p in points:
            i = min(range(len(centres)), key=lambda j: sum((a - c) ** 2 for a, c in zip(p[0], centres[j])))
            groups[i].append(p)
        centres = [
            tuple(sum(p[0][d] for p in grp) / len(grp) for d in range(3)) if grp else centres[i]
            for i, grp in enumerate(groups)
        ]
    clusters = []
    for grp in groups:
        if not grp:
            continue
        r = sum(p[2][0] for p in grp) / len(grp)
        g = sum(p[2][1] for p in grp) / len(grp)
        b = sum(p[2][2] for p in grp) / len(grp)
        h, s, v = _hsv(r, g, b)
        clusters.append({
            "lab": _lab(r, g, b), "hue": h, "s": s, "v": v,
            "weight": len(grp) / len(points),
            **dict(zip(("x", "y"), _hotspot([(p[1], p[3]) for p in grp]))),
        })
    # Colours that work as light: no near-black or grey; a cover mostly white keeps white.
    vivid = [c for c in clusters if c["v"] >= 0.2 and c["s"] >= 0.25 and c["weight"] >= 0.03]
    light = sum(c["weight"] for c in clusters if c["s"] < 0.25 and c["v"] >= 0.55)
    if light >= 0.25:
        whites = [c for c in clusters if c["s"] < 0.25 and c["v"] >= 0.55]
        vivid.append({
            "lab": (95, 0, 0), "hue": 0, "s": 0.0, "v": 1.0, "white": True, "weight": light,
            "x": sum(c["x"] * c["weight"] for c in whites) / light,
            "y": sum(c["y"] * c["weight"] for c in whites) / light,
        })
    # A muted tint over much of the cover (a blue-toned photo): its colour, though no part of it
    # is vivid, when it is one coherent hue and outweighs the vivid colours (as Apple's own
    # background shows it).
    import math as _m

    muted = [c for c in clusters if CAST_MIN_S <= c["s"] < 0.25 and c["v"] >= 0.12]
    cast_w = sum(c["weight"] for c in muted)
    tinted_cover = False
    vivid_w = sum(c["weight"] for c in vivid if not c.get("white"))
    # (Only beside vivid colours: a black or grey cover with a faint cast stays neutral.)
    if muted and vivid_w > 0 and cast_w >= CAST_SHARE and cast_w >= 1.3 * vivid_w:
        vx = sum(_m.cos(_m.radians(c["hue"])) * c["weight"] for c in muted)
        vy = sum(_m.sin(_m.radians(c["hue"])) * c["weight"] for c in muted)
        cast_hue = _m.degrees(_m.atan2(vy, vx)) % 360
        new_hue = all(min(abs(c["hue"] - cast_hue), 360 - abs(c["hue"] - cast_hue)) >= 40 for c in vivid if not c.get("white"))
        if _m.hypot(vx, vy) / cast_w >= 0.8 and new_hue:
            # Beside it only the cover's truly vivid colours, and no accents (its soft skin tones
            # would show as red).
            vivid = [c for c in vivid if c.get("white") or c["s"] >= 0.45]
            tinted_cover = True
            vivid.append({
                "lab": (60, 0, 0), "hue": cast_hue, "s": 0.6, "v": 1.0,
                "weight": cast_w, "cast": True,
                "x": sum(c["x"] * c["weight"] for c in muted) / cast_w,
                "y": sum(c["y"] * c["weight"] for c in muted) / cast_w,
            })
    # Small but strong accents (a sunset, a logo, a title): kept, as the cover's eye-catchers.
    # Each hue on its own (a big blue sky must not hide a small orange sunset): the strongest
    # pixels grouped by hue, up to two accents the colours above do not already have.
    import math

    strong = [(x, r, g, b, y, _hsv(r, g, b)) for x, y, r, g, b in pixels_xy]
    strong = [p for p in strong if p[5][1] >= 0.45 and p[5][2] >= 0.4]
    bins = {}
    for p in strong:
        bins.setdefault(int(p[5][0] // ACCENT_HUE_STEP) % (360 // ACCENT_HUE_STEP), []).append(p)
    added = 0
    for group in sorted(bins.values(), key=len, reverse=True):
        if tinted_cover or added >= 3 or len(group) < ACCENT_SHARE * len(pixels):
            break
        ang = math.atan2(sum(math.sin(math.radians(p[5][0])) for p in group), sum(math.cos(math.radians(p[5][0])) for p in group))
        hue = math.degrees(ang) % 360
        if any(c.get("s", 0) >= 0.25 and min(abs(c["hue"] - hue), 360 - abs(c["hue"] - hue)) < 30 for c in vivid):
            continue
        r = sum(p[1] for p in group) / len(group)
        g = sum(p[2] for p in group) / len(group)
        b = sum(p[3] for p in group) / len(group)
        vivid.append({
            "lab": _lab(r, g, b), "hue": hue, "s": 1.0, "v": 1.0,
            "weight": max(0.12, len(group) / len(pixels)), "accent": True, "share": len(group) / len(pixels),
            **dict(zip(("x", "y"), _hotspot([(p[0], p[4]) for p in group]))),
        })
        added += 1
    if not vivid:
        # A dark cover: its colours even when dark (the light shows them bright).
        vivid = [c for c in clusters if c["v"] >= 0.06 and c["s"] >= 0.25 and c["weight"] >= 0.03]
    if not vivid:
        # Only black, white and grey on the cover: its biggest tones, soft.
        vivid = sorted(clusters, key=lambda c: -c["weight"])[:3]
    # Near-identical colours become one.
    merged = []
    for c in sorted(vivid, key=lambda c: -c["weight"]):
        twin = next((m for m in merged if sum((a - b) ** 2 for a, b in zip(m["lab"], c["lab"])) < 15 ** 2), None)
        if twin:
            total = twin["weight"] + c["weight"]
            twin["x"] = (twin["x"] * twin["weight"] + c["x"] * c["weight"]) / total
            twin["y"] = (twin["y"] * twin["weight"] + c["y"] * c["weight"]) / total
            twin["weight"] = total
        else:
            merged.append(dict(c))
    # Shades of one hue become one colour too (a big glow each, as Apple's backgrounds have).
    def same_hue(a, b):
        if a.get("white") or b.get("white") or min(a["s"], b["s"]) < 0.25:
            return False
        return min(abs(a["hue"] - b["hue"]), 360 - abs(a["hue"] - b["hue"])) < 25

    grouped = []
    for c in merged:
        twin = next((m for m in grouped if same_hue(m, c)), None)
        if twin:
            total = twin["weight"] + c["weight"]
            for key in ("x", "y"):
                twin[key] = (twin[key] * twin["weight"] + c[key] * c["weight"]) / total
            twin["weight"] = total
        else:
            grouped.append(dict(c))
    merged = sorted(grouped, key=lambda c: -c["weight"])[:min(most, 5)]
    LOG.debug("Cover clusters: %s", ", ".join(f"h{round(c['hue'])} s{c['s']:.2f} v{c['v']:.2f} {c['weight']:.0%}" for c in clusters))
    total = sum(c["weight"] for c in merged) or 1
    # How much of the cover is lit (not near black): a mostly dark cover glows dimmer.
    lit = sum(1 for _, r, g, b in pixels if max(r, g, b) >= 0.3 * 255) / max(len(pixels), 1)
    return [
        {
            "hue": round(c["hue"]) % 360,
            # A little more saturation reads better as light; greys stay soft.
            # Below full saturation the strip mixes in its white LEDs and colours wash out (a
            # green turns mint): real colours at full saturation, softer ones toward it, greys soft.
            # Muted colours stay muted (a sage or silver-green is not gold): only strong ones go
            # to full saturation.
            # A near-grey (a black cover's faint cast) is no colour: shown would be a pink or a tan.
            "sat": 0 if c.get("white") or light_sat(c["s"], c.get("v", 1.0)) < PALETTE_MIN_SAT else light_sat(c["s"], c.get("v", 1.0)),
            "weight": c["weight"] / total,
            "x": c["x"],
            "y": c["y"],
            "lit": round(lit, 3),
            "accent": bool(c.get("accent")),
            "cast": bool(c.get("cast")),
            "share": round(c.get("share", c["weight"]), 4),
        }
        for c in merged
    ]


FIELD_BANDS = 16  # the cover is read in this many columns, for each half
EDGE_ROWS = 8  # and its left and right edges in this many rows, for the legs


def _light_colour(r, g, b):
    """An RGB colour as the strip shows it best: full saturation for real colours."""
    h, s_, v = _hsv(r, g, b)
    if s_ >= 0.4:
        sat = 100
    elif s_ >= 0.2:
        sat = round(70 + (s_ - 0.2) / 0.2 * 30)
    else:
        sat = 0  # grey and white: white light
    return {"hue": round(h) % 360, "sat": sat}


def _band_colour(pixels):
    """A column's colour: its strongest hue (pixels weighted by how vivid they are, sorted into
    30° slices so different hues are never averaged into mud); white when it has none."""
    slices = {}
    for r, g, b in pixels:
        h, s_, v = _hsv(r, g, b)
        score = s_ * v
        if s_ >= 0.2 and v >= 0.12:
            key = int(h // 30) % 12
            entry = slices.setdefault(key, [0.0, 0.0, 0.0, 0.0])
            entry[0] += score
            entry[1] += r * score
            entry[2] += g * score
            entry[3] += b * score
    if slices:
        best = max(slices.values(), key=lambda e: e[0])
        # A column with only a trace of colour in a mostly light area: white.
        if best[0] >= 0.04 * len(pixels):
            return _light_colour(best[1] / best[0], best[2] / best[0], best[3] / best[0])
    bright = [p for p in pixels if max(p) >= 140]
    return {"hue": 0, "sat": 0} if len(bright) >= 0.3 * len(pixels) else None


EASE_DRIFT = (10, 10, 8)  # most a segment moves in one drift step: hue degrees, saturation, brightness
EASE_NEW_COVER = (60, 45, 40)  # and in the first step to a new cover


def ease_states(previous: list, target: list, limits: tuple) -> list:
    """Each segment moved from its previous colour toward its target by at most the limits, so
    the light changes smoothly instead of flashing."""
    if not previous or len(previous) != len(target):
        return target
    hue_step, sat_step, v_step = limits

    def toward(a, b, step):
        return b if abs(b - a) <= step else a + (step if b > a else -step)

    out = []
    for (h0, s0, v0, *rest), (h1, s1, v1, *_) in zip(previous, target):
        if s0 == 0 or s1 == 0:
            h = h1  # white has no hue to turn from
        else:
            d = (h1 - h0 + 540) % 360 - 180
            h = round(h0 + max(-hue_step, min(hue_step, d))) % 360
        out.append([h, toward(s0, s1, sat_step), toward(v0, v1, v_step), *(rest or [0])])
    return out


def cover_map(data: bytes) -> dict:
    """The cover's pixels as (x, y, hue, sat, value), x and y 0-1 from its top left: the desk is
    drawn from it place by place."""
    return {"pixels": [(x, y, *_hsv(r, g, b)) for x, y, r, g, b in _cover_pixels_xy(data)]}


MAP_DARK = 0.18  # pixels darker than this are the cover's black: the light dims there
MAP_GREY = 0.18  # less saturated than this: white or grey
MAP_WINDOW = 0.13  # each segment reads the cover this far either side of its place (of the width)


CAST_MIN_S = 0.07  # a muted tint at least this saturated (as the cover's pixels) can be its colour
CAST_SHARE = 0.35  # .. when it covers this much of the cover
PALETTE_MIN_SAT = 25  # a cover colour less saturated than this (for the lights) counts as grey
DEEP_V = 0.012   # a dark pixel this bright or more ..
DEEP_SAT = 0.5   # .. and this saturated is a deep colour (a navy background), not black
BLEND_REACH = 110 # colours further apart on the wheel than this never blend
BACK_BLEND = 2   # the run behind the monitor blends each segment with this many either side
MAP_MIN_SAT = 55  # a coloured segment's least saturation


def light_sat(s_: float, v: float) -> int:
    """A cover colour's saturation for the lights. Strong colours full; deep, dark colours full
    too (a dark slate blue is a deep blue, as Apple's background shows it; the lights cannot be
    dark, only less saturated, which would make it pale); light muted colours (a sage, a silver
    green) stay soft."""
    if s_ >= 0.55 or (v < 0.6 and s_ >= 0.25):
        return 100
    return round(min(100, s_ * 150))


def map_colour(pixels: list, palette: list, x0: float, x1: float, y0: float, y1: float, narrow: bool = False) -> dict:
    """The colour of one window of the cover, from its own pixels: the strongest hue there (by
    how many pixels and how vivid), at the saturation it has there; a window that is mostly white
    or grey is a soft neutral; black dims it."""
    import math

    bins = [0.0] * 12
    members = [[] for _ in range(12)]
    dark = grey = total = 0.0
    for x, y, h, s_, v in pixels:
        if not (x0 <= x < x1 and y0 <= y < y1):
            continue
        total += 1
        if v < MAP_DARK and not (v >= DEEP_V and s_ >= DEEP_SAT):
            dark += 1
        elif s_ < MAP_GREY:
            grey += 1
        else:
            b = int(h // 30) % 12
            # By how much of the window a colour covers (a dark blue face counts as much as a
            # bright red background around it), a little more for vivid ones.
            bins[b] += s_ * (0.9 if v < MAP_DARK else 0.4 + v)  # a deep navy counts as a colour
            members[b].append((h, s_, v))
    if total == 0:
        return {"hue": 0, "sat": 0, "v": 0}
    lit = max(0.0, 1 - WINDOW_DARK_DIM * dark / total)
    best = max(range(12), key=lambda b: bins[b] + 0.5 * (bins[(b - 1) % 12] + bins[(b + 1) % 12]))
    group = members[best] if narrow else members[best] + members[(best - 1) % 12] + members[(best + 1) % 12]
    strength = sum(s_ for _, s_, _ in group) / total  # how much of the window is this colour
    if strength < MAP_MIN_COLOUR or not group:
        return {"hue": 0, "sat": 0, "v": round(100 * lit), "empty": True}
    hue = math.degrees(math.atan2(sum(math.sin(math.radians(h)) * s_ for h, s_, _ in group),
                                  sum(math.cos(math.radians(h)) * s_ for h, s_, _ in group))) % 360
    mean_s = sum(s_ for _, s_, _ in group) / len(group)
    mean_v = sum(v for _, _, v in group) / len(group)
    sat = light_sat(mean_s, mean_v)
    # (Not made paler for white around it: at full brightness a paler yellow shows as white.)
    # At full brightness a faint colour reads as white: keep enough of it to show.
    sat = max(sat, MAP_MIN_SAT)
    if 35 <= hue <= 75:
        sat = max(sat, 85)  # a yellow below this shows as white on the strip
    return {"hue": round(hue), "sat": sat, "v": round(100 * lit)}


MAP_MIN_COLOUR = 0.06  # a window with less colour than this (of its pixels) is white or grey


COMPANION_ON = False  # a single red cover gets a blue companion (off: only the cover's colours)
COMPANION_WARM = 222  # the companion of a single warm colour (red, orange, pink): a deep blue


def companion_colour(palette: list):
    """For a cover with one colour (besides black, white and grey): the colour to go with it, or
    None. A warm colour (red, orange, magenta) takes a deep blue; a cool one (green, blue) takes a
    deeper shade of itself."""
    # Off: the glow uses only the cover's own colours (and ones next to them), never a new one.
    if not COMPANION_ON:
        return None
    coloured = [c for c in palette if c["sat"] > 0]
    if not coloured:
        return None
    hues = [c["hue"] for c in coloured]
    if max(min(abs(a - b), 360 - abs(a - b)) for a in hues for b in hues) > 40:
        return None  # more than one colour: the cover's own
    hue = coloured[0]["hue"]
    if hue >= 330 or hue <= 20:
        return {"hue": COMPANION_WARM, "sat": 100}
    # Any other single colour (a yellow, an orange, a green): no companion; the cover's own
    # colour and its shades, as Apple's background keeps a yellow cover warm.
    return None


def cover_tint(pixels: list):
    """The tint of a mostly colourless cover (a sepia photo's brown), or None for true black
    and white: the hue its faintly coloured pixels share, if most of them share one."""
    import math

    xs = ys = n = 0.0
    for _, _, h, s_, v in pixels:
        if v >= 0.25 and 0.12 <= s_:
            xs += math.cos(math.radians(h)) * s_
            ys += math.sin(math.radians(h)) * s_
            n += s_
    if n == 0 or n / max(1, len(pixels)) < 0.04:
        return None
    if math.hypot(xs, ys) / n < 0.6:
        return None  # faint colours of every hue: grey, not a tint
    return {"hue": round(math.degrees(math.atan2(ys, xs)) % 360), "sat": 85}


def fill_empty(by_segment: dict, palette: list, pixels: list) -> None:
    """Places reading only the cover's white or grey (its border, its background) take the
    cover's biggest colour, the same on both sides: as Apple's background spreads a cover's
    colours over its whole width, rather than lighting white. A cover without real colour (black
    and white with a small logo) stays neutral."""
    empty = [seg for seg, c in by_segment.items() if c.get("empty")]
    if not empty:
        return
    if not any(c["sat"] > 0 for c in palette) or neutral_cover(palette):
        # A sepia or tinted photo (brown, not true black and white): its tint, as Apple's
        # background warms it to a red-orange. A true black-and-white cover stays white.
        t = cover_tint(pixels)
        if t:
            for seg in empty:
                by_segment[seg] = {"hue": t["hue"], "sat": t["sat"], "v": 100}
        return
    whole = map_colour(pixels, palette, 0.0, 1.0001, 0.0, 1.0001, narrow=True)
    if whole.get("empty") or whole["sat"] == 0:
        # The cover's colours are many small ones (no one hue covers much of it): its biggest
        # colour from the palette instead.
        coloured = sorted((c for c in palette if c["sat"] > 0), key=lambda c: (c.get("accent", False), -c["weight"]))
        if not coloured:
            return
        whole = {"hue": coloured[0]["hue"], "sat": coloured[0]["sat"]}
    fill = {"hue": whole["hue"], "sat": max(whole["sat"], 70)}
    companion = companion_colour(palette)
    if companion:
        # A single-colour cover: its grey and white parts take a companion colour, as Apple's
        # background brings a deep blue to a red cover, rather than more of the same red.
        fill = companion
    for seg in empty:
        by_segment[seg] = {"hue": fill["hue"], "sat": fill["sat"], "v": by_segment[seg].get("v", 100)}


SPOT_SIDE = 0  # a spot lights its place's segment and this many either side
SPOT_PLACES = ("streamdeck", "irblaster", "phonestand")  # the places in view, left to right


def view_spots(highlights: list, positions: dict, landmarks: dict) -> dict:
    """segment -> colour for the accents, at the places in view (Stream Deck, IR blaster, phone
    stand): each at the place nearest where it sits across the cover, left to right. Each spot lights just its place's segment."""
    places = [(name, landmarks[name]) for name in SPOT_PLACES if name in (landmarks or {}) and landmarks[name] in positions]
    if not highlights or not places:
        return {}
    chosen = []
    if True:
        # Each accent at the place nearest where it sits across the cover, left to right as on
        # the cover (never copied to the other side).
        free = list(places)
        for c in sorted(highlights, key=lambda c: -c["weight"]):
            if not free:
                break
            p = min(free, key=lambda p: abs(positions[p[1]] - c["x"]))
            free.remove(p)
            chosen.append((c, p[1]))
    spots = {}
    for c, seg in chosen:
        for s_, v in [(seg, 100)] + [(seg + d, 75) for d in range(-SPOT_SIDE, SPOT_SIDE + 1) if d]:
            if s_ in positions and (s_ not in spots or v == 100):
                spots[s_] = {"hue": c["hue"], "sat": c["sat"], "v": v}
    return spots


def neutral_cover(palette: list) -> bool:
    """A black-and-white cover, its only colour a small logo or detail."""
    accents = [c for c in palette if c.get("accent") and c["sat"] > 0]
    main = [c for c in palette if c["sat"] > 0 and not c.get("accent")]
    return not main and sum(c.get("share", 1) for c in accents) < NEUTRAL_ACCENT_SHARE


LEG_EDGE = 0.12  # each leg reads this much of the cover's width at its side


COMPANION_BACK = 0.22   # a single-colour cover's companion fills the back run this far either side of the centre
COMPANION_UNDER = 0.18  # and the run under the desk this far (the cover's colour at both ends)


def companion_share(by_segment: dict, palette: list, positions: dict, upper: set, heights: dict) -> None:
    """A single-colour cover (a red one) does not fill the whole desk with that colour: its
    companion (a deep blue) takes the middle of the back run and of the run under the desk, as
    Apple's background sets the two side by side."""
    companion = companion_colour(palette)
    if not companion:
        return
    for seg, x in positions.items():
        if seg in heights:
            continue
        reach = COMPANION_BACK if seg in upper else COMPANION_UNDER
        if abs(x - 0.5) <= reach:
            by_segment[seg] = {"hue": companion["hue"], "sat": companion["sat"], "v": by_segment[seg].get("v", 100)}


SHADE_FLAT = 15  # a run whose colours span less than this (degrees) is one colour: shaded instead
SHADE_LIGHT_SAT = 65  # the light end's saturation
SHADE_MIN_SPAN = 25  # the cover's own shades must span at least this to make a gradient


def shade_gradient(by_segment: dict, pixels: list, positions: dict, upper: set, heights: dict) -> None:
    """A one-colour cover (a sky blue) still makes a gradient: the cover's own shades of that
    colour, from its lightest to its deepest hue, across the run behind the monitor (lighter
    in the middle, deeper at the ends, symmetrical) and the other way round under the desk."""
    import math

    for run, middle_light in ((sorted((g for g in positions if g in upper and g not in heights), key=lambda g: positions[g]), True),
                              (sorted((g for g in positions if g not in upper and g not in heights), key=lambda g: positions[g]), False)):
        coloured = [g for g in run if by_segment[g]["sat"] > 0]
        if len(coloured) < len(run) * 0.7:
            continue
        hues = [by_segment[g]["hue"] for g in coloured]
        ref = hues[0]
        if max(min(abs(x - ref), 360 - abs(x - ref)) for x in hues) >= SHADE_FLAT:
            continue  # already more than one colour
        # The cover's own hues near that colour, by how much of it each covers.
        # (as signed offsets from it, so a red around 0 / 360 works too)
        near = sorted(((h - ref + 180) % 360) - 180 for _, _, h, s_, v in pixels
                      if s_ >= MAP_GREY and v >= MAP_DARK and min(abs(h - ref), 360 - abs(h - ref)) < 30)
        if len(near) < 20:
            continue
        lo, hi = ref + near[len(near) // 10], ref + near[len(near) * 9 // 10]
        if hi - lo < SHADE_MIN_SPAN:
            lo, hi = (lo + hi) / 2 - SHADE_MIN_SPAN / 2, (lo + hi) / 2 + SHADE_MIN_SPAN / 2
        red = ref >= 340 or ref <= 20
        if red:
            # A red stays red (a paler red shows pink): its shades only from red to red-orange.
            lo, hi = 0, 14
        for g in coloured:
            edge = abs(positions[g] - 0.5) * 2  # 0 middle, 1 ends
            t = 0.5 - 0.5 * math.cos(math.pi * edge)  # smooth
            if not middle_light:
                t = 1 - t
            # Lighter = the lower hue for blues (towards cyan), as Apple's background lightens.
            # and paler (a light sky), the deep end fully saturated.
            sat = 100 if red else round(SHADE_LIGHT_SAT + (100 - SHADE_LIGHT_SAT) * t)
            by_segment[g] = {"hue": round(lo + (hi - lo) * t) % 360, "sat": sat, "v": 100}


LEG_SECOND_SHARE = 0.4  # a plain leg's top this much (of its height) takes the cover's second colour


LEG_FLARE = 0.22   # at the floor, a leg reads this much further into the cover than at the top
BACK_SHARE_MIN = 0.2  # a main colour with this share of the cover gets its share of the back run


MINOR_DEEP_SHARE = 0.12  # .. unless a deep (near-black) area of it covers this much
MINOR_SHARE = 0.04  # a hue on less of the cover than this (and not a palette colour) is not shown


def snap_minor(by_segment: dict, palette: list, pixels: list) -> None:
    """A segment showing a hue the cover barely has (a steel bar's blue tint, read where a leg's
    small window happened to land) takes the nearest of the cover's own colours instead."""
    colours = [c for c in palette if c["sat"] > 0]
    if not colours:
        return
    visible = [h for x, y, h, s_, v in pixels if s_ >= 0.25 and v >= MAP_DARK]
    deep = [h for x, y, h, s_, v in pixels if s_ >= DEEP_SAT and DEEP_V <= v < MAP_DARK]
    total = max(len(pixels), 1)
    keep = {}
    for seg, c in by_segment.items():
        if c["sat"] <= 0 or any(hue_apart(c["hue"], p["hue"]) < 40 for p in colours):
            continue
        key = round(c["hue"] / 10)
        if key not in keep:
            seen = sum(1 for h in visible if hue_apart(h, c["hue"]) <= 30) / total
            dark = sum(1 for h in deep if hue_apart(h, c["hue"]) <= 30) / total
            # Shown when the cover visibly has it, or as a big deep area (a navy sky); a black
            # background's faint cast is neither.
            keep[key] = seen >= MINOR_SHARE or dark >= MINOR_DEEP_SHARE
        if not keep[key]:
            near = min(colours, key=lambda p: hue_apart(c["hue"], p["hue"]))
            by_segment[seg] = {"hue": near["hue"], "sat": near["sat"], "v": 100}


def centre_back_patch(by_segment: dict, positions: dict, upper: set, landmarks: dict) -> None:
    """A patch behind the TV that sits about in its middle (a sun in the cover's centre) is made
    symmetrical around the TV's centre (the IR blaster): an odd number of segments, as many on
    each side."""
    centre = (landmarks or {}).get("irblaster")
    back = sorted((g for g in upper if g in by_segment), key=lambda g: positions[g])
    if centre not in back:
        return
    k = back.index(centre)

    def same(a, b):
        if (a["sat"] > 0) != (b["sat"] > 0):
            return False
        return a["sat"] == 0 or hue_apart(a["hue"], b["hue"]) < 25

    # The patch touching the centre: the run of one colour there (or just beside it).
    for start in (k, k - 1, k + 1):
        if not 0 <= start < len(back):
            continue
        lo = hi = start
        while lo > 0 and same(by_segment[back[lo - 1]], by_segment[back[start]]):
            lo -= 1
        while hi < len(back) - 1 and same(by_segment[back[hi + 1]], by_segment[back[start]]):
            hi += 1
        width = hi - lo + 1
        if width >= len(back) - 2 or lo == 0 or hi == len(back) - 1:
            continue  # the run's ground, not a patch
        if abs((lo + hi) / 2 - k) > 1.5 or (lo + hi) / 2 == k:
            return  # not about the centre, or centred already
        half = width // 2  # an even patch grows by one, to be odd
        colour = dict(by_segment[back[start]])
        left_out = dict(by_segment[back[lo - 1]])
        right_out = dict(by_segment[back[hi + 1]])
        for i in range(max(0, k - half - 2), min(len(back), k + half + 3)):
            if k - half <= i <= k + half:
                by_segment[back[i]] = dict(colour)
            elif lo <= i < k - half:
                by_segment[back[i]] = dict(left_out)
            elif k + half < i <= hi:
                by_segment[back[i]] = dict(right_out)
        return


def share_under(by_segment: dict, palette: list, pixels: list, positions: dict, upper: set, heights: dict) -> None:
    """Under the desk the cover's two main colours take about their shares too: the segments
    whose part of the cover (its lower part, at their place across) holds most of a colour short
    of its share take that colour, so it sits where it is on the cover."""
    under = [g for g in positions if g not in upper and g not in heights and g in by_segment]
    mains = sorted((c for c in palette if c["sat"] > 0 and not c.get("accent")), key=lambda c: -c["weight"])
    if len(under) < 4 or len(mains) < 2:
        return

    def near(h, k):
        return min(abs(h - k), 360 - abs(h - k)) < 25

    for col in mains[:2]:
        want = round(col["weight"] * len(under))
        have = [g for g in under if by_segment[g]["sat"] > 0 and near(by_segment[g]["hue"], col["hue"])]
        if len(have) >= want or col["weight"] < BACK_SHARE_MIN:
            continue
        # How much of this colour the cover holds at each place (its lower part, a narrow column).
        score = {}
        for g in under:
            x = positions[g]
            hit = total = 0
            for px, py, h, s_, v in pixels:
                if py >= 0.35 and abs(px - x) <= 0.1:
                    total += 1
                    if s_ >= 0.25 and v >= 0.1 and near(h, col["hue"]):
                        hit += 1
            score[g] = hit / total if total else 0
        src = dict(by_segment[have[0]]) if have else {"hue": col["hue"], "sat": col["sat"], "v": 100}
        for g in sorted((g for g in under if g not in have), key=lambda g: -score[g])[:want - len(have)]:
            if score[g] > 0.3:
                by_segment[g] = dict(src)


def share_back(by_segment: dict, palette: list, positions: dict, upper: set, landmarks: dict = None) -> None:
    """Behind the monitor each main colour takes about its share of the cover (as the Apple TV's
    own background spreads it): a colour short of its share grows outwards from where it is (or
    from its place across the cover), over the run's commonest colour."""
    back = sorted((g for g in upper if g in by_segment), key=lambda g: positions[g])
    if len(back) < 4:
        return

    def same(c, h):
        return c["sat"] > 0 and min(abs(c["hue"] - h), 360 - abs(c["hue"] - h)) < 25

    mains = sorted((c for c in palette if c["sat"] > 0 and not c.get("accent")), key=lambda c: -c["weight"])
    if len(mains) < 2:
        return
    ground = mains[0]  # the cover's biggest colour: the one the others grow over
    for col in mains[1:]:
        if col["weight"] < BACK_SHARE_MIN:
            continue
        want = min(len(back) - 2, round(col["weight"] * len(back)))
        have = [i for i, g in enumerate(back) if same(by_segment[g], col["hue"])]
        if len(have) >= want:
            continue
        src = dict(by_segment[back[have[len(have) // 2]]]) if have else {"hue": col["hue"], "sat": col["sat"], "v": 100}
        span = centred_span(back, have, col, want, positions, landmarks or {})
        if span:
            # Centred on the cover: a symmetrical patch behind the TV (between its stands, or
            # out to the Stream Deck and the phone stand for a bigger share).
            for g in span:
                if same(by_segment[g], ground["hue"]) or same(by_segment[g], col["hue"]):
                    by_segment[g] = dict(src)
            continue
        if have:
            lo, hi = min(have), max(have)
            middle = (positions[back[lo]] + positions[back[hi]]) / 2
        else:
            lo = hi = min(range(len(back)), key=lambda i: abs(positions[back[i]] - col["x"]))
            src = {"hue": col["hue"], "sat": col["sat"], "v": 100}
            middle = positions[back[lo]]
        # Between its ends, the ground colour takes this colour too.
        for i in range(lo, hi + 1):
            if same(by_segment[back[i]], ground["hue"]):
                by_segment[back[i]] = dict(src)
        count = hi - lo + 1
        while count < want and (lo > 0 or hi < len(back) - 1):
            centre = (positions[back[lo]] + positions[back[hi]]) / 2
            left = lo > 0 and (hi == len(back) - 1 or centre >= middle)
            j = lo - 1 if left else hi + 1
            if not same(by_segment[back[j]], ground["hue"]):
                break  # another colour's place: stop there
            by_segment[back[j]] = dict(src)
            lo, hi = (j, hi) if left else (lo, j)
            count += 1


CENTRED_REACH = 0.15  # a colour whose patch is centred within this of the middle is shown symmetrical


def centred_span(back: list, have: list, col: dict, want: int, positions: dict, landmarks: dict):
    """The saved symmetrical span behind the TV for a colour centred on the cover: between the
    TV stands, or (for a share bigger than that) from the Stream Deck to the phone stand."""
    stands = (landmarks.get("_spans") or {}).get("tvstands")
    if not stands or len(stands) != 2:
        return None
    middle = (positions[back[min(have)]] + positions[back[max(have)]]) / 2 if have else col["x"]
    if abs(middle - 0.5) > CENTRED_REACH:
        return None
    lo, hi = sorted(stands)
    if want > hi - lo + 1 and landmarks.get("streamdeck") is not None and landmarks.get("phonestand") is not None:
        lo, hi = sorted((landmarks["streamdeck"], landmarks["phonestand"]))
    return [g for g in back if lo <= g <= hi]


def widen_leg_spots(by_segment: dict, heights: dict) -> None:
    """A colour that lands on a single segment of a leg (a small patch on the cover's edge) is
    hard to see on the wall: it takes a neighbouring segment too, so it shows as a patch."""
    segs = sorted(heights)
    runs, run = [], []
    for g in segs:
        # A run ends where the strip jumps, or turns (down a leg, then back up it).
        turns = len(run) >= 2 and (heights[g] - heights[run[-1]]) * (heights[run[-1]] - heights[run[-2]]) <= 0
        if run and (g != run[-1] + 1 or turns):
            runs.append(run)
            run = []
        run.append(g)
    if run:
        runs.append(run)

    def far(a, b):
        if (a["sat"] == 0) != (b["sat"] == 0):
            return True
        return a["sat"] > 0 and min(abs(a["hue"] - b["hue"]), 360 - abs(a["hue"] - b["hue"])) >= 30

    for run in runs:
        run = sorted(run, key=lambda g: heights[g])  # top to floor
        src = {g: dict(by_segment[g]) for g in run}
        for i, g in enumerate(run):
            prev = src[run[i - 1]] if i > 0 else None
            nxt = src[run[i + 1]] if i + 1 < len(run) else None
            if prev is None or nxt is None or not (far(src[g], prev) and far(src[g], nxt)):
                continue  # (an end segment, or part of a patch already)
            # Into the neighbour that is not itself part of a patch of its own.
            j = i + 1
            after = src[run[i + 2]] if i + 2 < len(run) else None
            if after is not None and not far(nxt, after):
                j = i - 1
            by_segment[run[j]] = dict(src[g])


def vary_legs(by_segment: dict, palette: list, positions: dict, heights: dict) -> None:
    """A leg that came out all the cover's main colour (its edge plain, as a black sky) is no
    layer of its own: its top takes the cover's second main colour, the floor end keeps the main
    one, so the legs frame the desk in the cover's two colours."""
    main = [c for c in sorted(palette, key=lambda c: -c["weight"]) if c["sat"] > 0 and not c.get("accent")]
    if len(main) < 2 or main[1]["weight"] < 0.12:
        return

    def near(a, b):
        return min(abs(a - b), 360 - abs(a - b)) < 30

    for left in (True, False):
        leg = [g for g in heights if (positions[g] < 0.5) == left]
        coloured = [g for g in leg if by_segment[g]["sat"] > 0]
        if not leg or len(coloured) < len(leg) or not all(near(by_segment[g]["hue"], main[0]["hue"]) for g in leg):
            continue
        for g in leg:
            if heights[g] <= LEG_SECOND_SHARE:
                by_segment[g] = {"hue": main[1]["hue"], "sat": main[1]["sat"], "v": 100}


def blend_back(by_segment: dict, positions: dict, upper: set, heights: dict) -> None:
    """The run behind the monitor as a gradient: each segment mixed with its neighbours (by colour
    on the colour wheel), so the cover's colours flow into each other instead of sitting in
    blocks. White and grey take no part (a colour never fades to white)."""
    import math

    back = sorted((seg for seg in positions if seg in upper and seg not in heights), key=lambda seg: positions[seg])
    src = {seg: dict(by_segment[seg]) for seg in back}
    for i, seg in enumerate(back):
        if src[seg]["sat"] == 0:
            continue
        xs = ys = w = sat = 0.0
        for j in range(max(0, i - BACK_BLEND), min(len(back), i + BACK_BLEND + 1)):
            c = src[back[j]]
            if c["sat"] == 0 or min(abs(c["hue"] - src[seg]["hue"]), 360 - abs(c["hue"] - src[seg]["hue"])) > BLEND_REACH:
                continue  # only neighbouring colours blend (blue and yellow would make a green not on the cover)
            k = (BACK_BLEND + 1 - abs(i - j)) * c["sat"] / 100
            xs += math.cos(math.radians(c["hue"])) * k
            ys += math.sin(math.radians(c["hue"])) * k
            sat += c["sat"] * k
            w += k
        if w and math.hypot(xs, ys) / w > 0.35:
            # (Two opposite colours side by side, blue and yellow, would mix to grey: kept as they are.)
            by_segment[seg] = {"hue": round(math.degrees(math.atan2(ys, xs)) % 360), "sat": round(sat / w), "v": 100}


def ensure_colours(by_segment: dict, palette: list, positions: dict, upper: set, heights: dict,
                   pixels: list = None, landmarks: dict = None, spans: dict = None) -> None:
    """Every colour of the cover's palette shows behind the monitor, as Apple's background shows
    each of a cover's colours as a glow of its own: one the cover map left out (thin lines, a
    small area) gets a patch of segments where it sits across the cover, its size by its share."""
    back = sorted((seg for seg in positions if seg in upper and seg not in heights), key=lambda seg: positions[seg])
    if not back:
        return
    taken = set()

    def shown(c):
        return any(by_segment[seg]["sat"] > 0 and min(abs(by_segment[seg]["hue"] - c["hue"]), 360 - abs(by_segment[seg]["hue"] - c["hue"])) < 30
                   for seg in back)

    # Only segments showing the run's commonest colour (or white) give way: a colour the map
    # already placed (the yellow of a cover's corner) is never painted over.
    hues = [round(by_segment[seg]["hue"] / 30) % 12 for seg in back if by_segment[seg]["sat"] > 0]
    common = max(set(hues), key=hues.count) if hues else None

    def free(seg):
        c = by_segment[seg]
        return seg not in taken and (c["sat"] == 0 or round(c["hue"] / 30) % 12 == common)

    for c in sorted((c for c in palette if c["sat"] > 0), key=lambda c: -c["weight"]):
        if shown(c):
            continue
        # An odd number of segments, centred on the one nearest where the colour sits (a colour
        # in the cover's middle is centred on the IR blaster, not off to one side).
        width = max(1, min(5, round(c["weight"] * len(back))))
        width += 1 - width % 2
        # Where the colour sits across the whole cover (its pixels' middle; the hotspot is only
        # its densest part): one about the middle is centred on the IR blaster, a big one
        # between the TV's stands.
        where = colour_middle(pixels, c) if pixels else None
        x = c["x"] if where is None else where
        centre = (landmarks or {}).get("irblaster")
        stands = (spans or {}).get("tvstands")
        if where is not None and abs(where - 0.5) <= CENTRED_REACH and centre in back:
            if stands and width >= 5:
                lo, hi = sorted(stands)
                near = [g for g in back if lo <= g <= hi and free(g)]
            else:
                k = back.index(centre)
                near = [back[i] for i in range(k - width // 2, k + width // 2 + 1) if 0 <= i < len(back) and free(back[i])]
            for seg in near:
                by_segment[seg] = {"hue": c["hue"], "sat": max(c["sat"], 85), "v": 100}
                taken.add(seg)
            continue
        middle = min(range(len(back)), key=lambda i: abs(positions[back[i]] - x))
        near = [back[i] for i in range(middle - width // 2, middle + width // 2 + 1)
                if 0 <= i < len(back) and free(back[i])]
        for seg in near:
            by_segment[seg] = {"hue": c["hue"], "sat": max(c["sat"], 85), "v": 100}
            taken.add(seg)


def colour_middle(pixels: list, colour: dict):
    """The middle (0-1 across) of a cover colour's pixels, or None when it has too few."""
    xs = [x for x, y, h, s_, v in pixels if s_ >= 0.3 and v >= 0.15 and hue_apart(h, colour["hue"]) < 25]
    if len(xs) < 12:
        return None
    # (A colour split between the two edges, as trees either side, is not in the middle.)
    if sum(1 for x in xs if 0.35 <= x <= 0.65) < 0.3 * len(xs):
        return None
    return sum(xs) / len(xs)


DEEP_NEAR = 80          # a near-black tint counts only this close in hue to a visible colour ..
DEEP_NEAR_SHARE = 0.01  # .. one on at least this much of the cover


QUAD_SIZE = 0.4     # each corner of the cover read this far in (of its width and height)
QUAD_APART = 35     # four corners this far apart in hue (each pair) make the four-quarter look


FIGURE_MIN_SAT = 0.35  # a figure's pixels at least this vivid


def figure_row(pixels: list):
    """For a cover that is mostly plain (white, grey or black) with three or more coloured
    shapes across it: x -> the colour of the nearest shape, so each keeps its own place and hue."""
    import math

    coloured = [(x, h) for x, y, h, s_, v in pixels if s_ >= FIGURE_MIN_SAT and v >= 0.15]
    if not pixels or len(coloured) > 0.4 * len(pixels) or len(coloured) < 12:
        return None
    # The rest plain: white / light grey or black, not a photo's soft tones.
    plain = sum(1 for x, y, h, s_, v in pixels if s_ < 0.15 and (v > 0.75 or v < 0.12))
    if plain < 0.55 * len(pixels):
        return None
    bins = {}
    for x, h in coloured:
        bins.setdefault(min(19, int(x * 20)), []).append(h)
    groups = []
    for b, hues in sorted(bins.items()):
        if len(hues) < 3:
            continue
        cx = sum(math.cos(math.radians(h)) for h in hues)
        cy = sum(math.sin(math.radians(h)) for h in hues)
        groups.append(((b + 0.5) / 20, round(math.degrees(math.atan2(cy, cx))) % 360))
    if not groups or groups[-1][0] - groups[0][0] < 0.5:
        return None
    # Separate shapes, with plain gaps between them (not one framed picture).
    first, last = min(bins), max(bins)
    if sum(1 for b in range(first, last + 1) if len(bins.get(b, [])) < 3) < 2:
        return None
    # Distinct shapes: neighbouring bins of one hue are one shape.
    distinct = [groups[0][1]]
    for _, h in groups[1:]:
        if min(abs(h - distinct[-1]), 360 - abs(h - distinct[-1])) >= 20:
            distinct.append(h)
    if len(distinct) < 3:
        return None

    def colour(x: float) -> dict:
        _, h = min(groups, key=lambda g: abs(g[0] - x))
        return {"hue": h, "sat": 100, "v": 100}

    return colour


def quadrant_colours(pixels: list, palette: list):
    """The cover's four corners, when each is its own distinct colour: {(top, left): colour}."""
    quads = {}
    for top in (True, False):
        for left in (True, False):
            x0, x1 = (0.0, QUAD_SIZE) if left else (1.0 - QUAD_SIZE, 1.0001)
            y0, y1 = (0.0, QUAD_SIZE) if top else (1.0 - QUAD_SIZE, 1.0001)
            c = map_colour(pixels, palette, x0, x1, y0, y1)
            if c.get("empty") or c["sat"] <= 0:
                return None
            quads[(top, left)] = {"hue": c["hue"], "sat": c["sat"], "v": 100}
    hues = [c["hue"] for c in quads.values()]
    for i in range(4):
        for j in range(i + 1, 4):
            d = abs(hues[i] - hues[j])
            if min(d, 360 - d) < QUAD_APART:
                return None
    return quads


def map_states(palette: list, field: dict, positions: dict, heights: dict, upper: set, landmarks: dict,
               angle: float = 0.0, total: int = STRIP_SEGMENTS, spans: dict = None):
    """The desk as the cover enlarged, left to right as on the cover and top to bottom: the run
    behind the monitor reads its upper half, the run under the desk its lower middle, each leg its
    edge from the top down. Accents are spots at the saved places; a slow sway moves it all."""
    import math

    pixels = (field or {}).get("pixels")
    if not palette or not pixels or not positions:
        return [], []
    # Near-black pixels count as a colour (a deep navy) only beside a colour the cover visibly
    # has: a black background's faint cast (magenta in a black JPEG) is black, not a new colour.
    seen = {}
    for x, y, h, s_, v in pixels:
        if v >= MAP_DARK and s_ >= 0.25:
            seen[int(h // 30) % 12] = seen.get(int(h // 30) % 12, 0) + 1
    shown = [b * 30 + 15 for b, n in seen.items() if n >= DEEP_NEAR_SHARE * len(pixels)]
    pixels = [
        (x, y, h, 0.0, v) if v < MAP_DARK and s_ >= DEEP_SAT and not any(hue_apart(h, k) <= DEEP_NEAR for k in shown)
        else (x, y, h, s_, v)
        for x, y, h, s_, v in pixels
    ]
    # Where each colour goes across the desk: decided from the whole cover. A colour whose pixels
    # sit about its middle (a pool across the cover's centre) goes in the middle, wherever its
    # densest part is; one off to a side keeps its place there.
    placed = []
    for c in palette:
        if c["sat"] > 0:
            where = colour_middle(pixels, c)
            if where is not None and abs(where - 0.5) <= CENTRED_REACH:
                c = {**c, "x": 0.5}
        placed.append(c)
    palette = placed
    cast = next((c for c in palette if c.get("cast")), None)
    if cast:
        # The cover's muted tint is its colour: its pixels read as that colour, not grey.
        def tinted(h):
            return min(abs(h - cast["hue"]), 360 - abs(h - cast["hue"])) < 40

        pixels = [
            (x, y, h, 0.6, max(v, 0.3)) if CAST_MIN_S <= s_ < 0.25 and v >= 0.12 and tinted(h) else (x, y, h, s_, v)
            for x, y, h, s_, v in pixels
        ]
    sway = (angle / BLOB_SWIRL if BLOB_SWIRL else 0.0) * MAP_SWAY
    by_segment = {}
    # The run under the desk is seen only as a wash of light: one colour, the cover's biggest.
    # The cover's detail goes where it is seen: the run behind the monitor (left to right) and the
    # legs, lighting the wall at the desk's sides (each its edge of the cover, top to bottom).
    wash = map_colour(pixels, palette, 0.0, 1.0001, 0.0, 1.0001, narrow=True)
    if wash.get("empty"):
        wash = {"hue": 0, "sat": 0, "v": wash.get("v", 100)}
    else:
        wash = {"hue": wash["hue"], "sat": max(wash["sat"], 70), "v": 100}
    main = max((c for c in palette if c["sat"] > 0), key=lambda c: c["weight"], default=None)
    main_hue = main["hue"] if main else None
    for seg, x in positions.items():
        cx = min(max(x + sway, 0.0), 1.0)
        if seg not in upper and seg not in heights:
            # Under the desk: a soft gradient of the cover's lower part, left to right (wide
            # windows, so neighbouring colours blend); table front adds the biggest colour over it.
            c = map_colour(pixels, palette, cx - UNDER_WINDOW, cx + UNDER_WINDOW, 0.35, 1.0001)
            by_segment[seg] = c
            continue
        if seg in heights:
            y = 0.15 + 0.85 * heights[seg]
            # The cover's very edge (a stripe down its side shows on that leg).
            # Lower down, the leg reads further in (as the cover's bottom spreads to the floor).
            reach = LEG_EDGE + LEG_FLARE * heights[seg]
            edge = map_colour(pixels, palette, *((0.0, LEG_EDGE) if x < 0.5 else (1.0 - LEG_EDGE, 1.0001)), y - 0.12, y + 0.12)
            if not edge.get("empty") and edge["sat"] > 0 and main_hue is not None and hue_apart(edge["hue"], main_hue) >= 40:
                # A stripe of its own down the cover's side (not its main colour): the leg is it.
                by_segment[seg] = edge
                continue
            x0, x1 = (0.0, reach) if x < 0.5 else (1.0 - reach, 1.0001)
            c = map_colour(pixels, palette, x0, x1, y - 0.12, y + 0.12)
            # A black or white edge (space, a border): the nearest colour inwards at that height,
            # so the leg still follows the cover top to bottom rather than taking its main colour.
            step = 0
            while c.get("empty") and step < 5:
                step += 1
                shift = step * 0.08 * (1 if x < 0.5 else -1)
                c = map_colour(pixels, palette, x0 + shift, x1 + shift, y - 0.12, y + 0.12)
        elif seg in upper:
            # The cover's upper part at that place across it (where its picture mostly is).
            c = map_colour(pixels, palette, cx - MAP_WINDOW, cx + MAP_WINDOW, 0.0, BACK_DEPTH)
        else:
            c = map_colour(pixels, palette, cx - MAP_WINDOW, cx + MAP_WINDOW, 0.4, 0.9)
            # A slow wave of brightness along the run under the desk.
            if ALBUM_MOTION:
                wave = 0.5 + 0.5 * math.cos(2 * math.pi * (x - sway * 4) / UNDER_WAVE_LENGTH)
                c["v"] = round(c.get("v", 100) * (1 - UNDER_WAVE_DEPTH * wave))
        by_segment[seg] = c
    quads = quadrant_colours(pixels, palette)
    row = None if quads else figure_row(pixels)
    if row:
        # A plain (white / black) cover with figures across it in their own colours: the whole
        # desk is that row, left to right (each leg its side's figure).
        for seg, x in positions.items():
            if seg in heights:
                x = 0.0 if x < 0.5 else 1.0
            by_segment[seg] = row(x)
    elif quads:
        # Four distinct corners: the desk in four quarters, as the cover's (the run behind the
        # monitor its top half, the run under the desk its bottom half, each leg its side's top
        # corner above and bottom corner below), split at the desk's middle.
        centre = (landmarks or {}).get("irblaster")
        for seg, x in positions.items():
            left = x < 0.5
            if seg in heights:
                top = heights[seg] < 0.5
            else:
                top = seg in upper
            by_segment[seg] = dict(quads[(top, left)])
        if centre in by_segment and centre in upper:
            # Behind the TV the split is at its centre (the IR blaster): that segment shades
            # between the two top corners, so neither side reaches past the middle.
            import math as _m
            a, b = quads[(True, True)], quads[(True, False)]
            hx = _m.cos(_m.radians(a["hue"])) + _m.cos(_m.radians(b["hue"]))
            hy = _m.sin(_m.radians(a["hue"])) + _m.sin(_m.radians(b["hue"]))
            by_segment[centre] = {"hue": round(_m.degrees(_m.atan2(hy, hx))) % 360, "sat": 100, "v": 100}
        LOG.debug("Table light: four corners %s", {k: v["hue"] for k, v in quads.items()})
    else:
        fill_empty(by_segment, palette, pixels)
        ensure_colours(by_segment, palette, positions, upper, heights, pixels, landmarks, spans)
        companion_share(by_segment, palette, positions, upper, heights)
        share_back(by_segment, palette, positions, upper, {**(landmarks or {}), "_spans": spans or {}})
        share_under(by_segment, palette, pixels, positions, upper, heights)
        if cast:
            # A tinted cover shows only its palette (not the faces' soft orange at its edges).
            for seg, c in by_segment.items():
                if c["sat"] > 0 and all(p["sat"] <= 0 or min(abs(c["hue"] - p["hue"]), 360 - abs(c["hue"] - p["hue"])) >= 40 for p in palette):
                    near = min((p for p in palette if p["sat"] > 0), key=lambda p: min(abs(c["hue"] - p["hue"]), 360 - abs(c["hue"] - p["hue"])))
                    by_segment[seg] = {"hue": near["hue"], "sat": near["sat"], "v": 100}
        blend_back(by_segment, positions, upper, heights)
        vary_legs(by_segment, palette, positions, heights)
        widen_leg_spots(by_segment, heights)
        shade_gradient(by_segment, pixels, positions, upper, heights)
        centre_back_patch(by_segment, positions, upper, landmarks)
        highlights = [c for c in palette if c.get("accent") and c["sat"] > 0]
        for seg, c in view_spots(highlights, positions, landmarks).items():
            by_segment[seg] = c
    snap_minor(by_segment, palette, pixels)
    level = cover_level(palette)
    states = [
        # Every segment at full brightness: the strip renders colours true only at 100%.
        [strip_hue(led_hue(c["hue"])), c["sat"], STRIP_LEVEL, 0]
        for c in (by_segment.get(seg) or by_segment[min(by_segment, key=lambda v: abs(v - seg))] for seg in range(total))
    ]
    shown = [{"place": name, "hue": states[seg][0], "sat": states[seg][1]} for name, seg in sorted((landmarks or {}).items(), key=lambda kv: positions.get(kv[1], 0)) if seg < total]
    return states, shown


MAP_SWAY = 0.015
BACK_DEPTH = 0.6  # the run behind the monitor reads the cover from its top down to this
UNDER_WINDOW = 0.25  # under the desk each segment reads this far either side (a soft gradient)  # how far the cover drifts side to side under the desk's places (of its width)


def cover_field(data: bytes) -> dict:
    """The cover as two rows of colours ("top" and "bottom" halves), FIELD_BANDS columns each,
    left to right; columns without colour take their neighbour's."""
    pixels = _cover_pixels_xy(data)
    field = {}
    for half, (y0, y1) in (("top", (0.0, 0.5)), ("bottom", (0.5, 1.0))):
        bands = []
        for i in range(FIELD_BANDS):
            x0, x1 = i / FIELD_BANDS, (i + 1) / FIELD_BANDS
            bands.append(_band_colour([(r, g, b) for x, y, r, g, b in pixels if x0 <= x < x1 and y0 <= y < y1]))
        field[half] = bands
    # Gaps: the nearest coloured column (the other half's when a half has none).
    for half, other in (("top", "bottom"), ("bottom", "top")):
        bands = field[half]
        known = [i for i, c in enumerate(bands) if c]
        if not known:
            field[half] = list(field[other])
            continue
        field[half] = [c or bands[min(known, key=lambda k: abs(k - i))] for i, c in enumerate(bands)]
    # The left and right edges, top to bottom (for the legs).
    for side, (x0, x1) in (("left", (0.0, 0.2)), ("right", (0.8, 1.0))):
        rows = []
        for i in range(EDGE_ROWS):
            y0, y1 = i / EDGE_ROWS, (i + 1) / EDGE_ROWS
            rows.append(_band_colour([(r, g, b) for x, y, r, g, b in pixels if x0 <= x < x1 and y0 <= y < y1]))
        known = [i for i, c in enumerate(rows) if c]
        field[side] = [c or rows[min(known, key=lambda k: abs(k - i))] for i, c in enumerate(rows)] if known else None
    if not any(field["top"]) and not any(field["bottom"]):
        field = {"top": [{"hue": 0, "sat": 0}] * FIELD_BANDS, "bottom": [{"hue": 0, "sat": 0}] * FIELD_BANDS}
    return field


BLOB_SIZE = 0.3  # how far a colour's glow reaches from its place (of the desk / cover)
BLOB_SWIRL = 0.5  # radians the colours turn around the centre at most (the slow movement)


def _rgb_of(c):
    import colorsys

    r, g, b = colorsys.hsv_to_rgb((c["hue"] % 360) / 360, c["sat"] / 100, 1.0)
    return r, g, b


def blob_colour(palette: list, x: float, y: float, angle: float = 0.0) -> dict:
    """The colour at a place on the desk (x 0 left - 1 right, y 0 top - 1 floor) when the cover's
    colours sit there as large soft glows, each at its place on the cover (turned by angle around
    the centre): mostly the nearest colour, blended smoothly where two meet."""
    import colorsys
    import math

    if not palette:
        return {"hue": 0, "sat": 0}
    if palette and all(c.get("anchor") is not None for c in palette):
        # Colours pinned to the desk's places: they stay there, their borders breathing a little
        # side to side (neighbouring places move opposite ways).
        sway = angle / BLOB_SWIRL if BLOB_SWIRL else 0.0
        weights, total = [], 0.0
        for c in palette:
            cx = c["x"] + ANCHOR_SWAY * sway * (1 if c["anchor"] % 2 else -1)
            d2 = (x - cx) ** 2 + ((y - c["y"]) * ANCHOR_HEIGHT) ** 2
            w = math.exp(-d2 / (2 * BLOB_SIZE * BLOB_SIZE)) ** 4
            weights.append(w)
            total += w
        return _two_colours(palette, weights, total)
    cos_a, sin_a = math.cos(angle), math.sin(angle)
    # The colours' places spread out to fill the desk (their directions from the centre kept):
    # covers often have their colours near the middle, which would blend them all together.
    offsets = [(c["x"] - 0.5, c.get("y", 0.5) - 0.5) for c in palette]
    if len(palette) > 1:
        # Colours on top of each other: put apart around the centre, biggest first.
        for i, (ox, oy) in enumerate(offsets):
            if math.hypot(ox, oy) < 0.03:
                turn = 2 * math.pi * i / len(palette)
                offsets[i] = (0.1 * math.cos(turn), 0.1 * math.sin(turn))
        far = max(math.hypot(ox, oy) for ox, oy in offsets) or 1
        offsets = [(ox * 0.42 / far, oy * 0.42 / far) for ox, oy in offsets]
    weights, total = [], 0.0
    for c, (cx, cy) in zip(palette, offsets):
        cx, cy = 0.5 + cx * cos_a - cy * sin_a, 0.5 + cx * sin_a + cy * cos_a
        d2 = (x - cx) ** 2 + (y - cy) ** 2
        # Bigger colours glow wider; the square makes the nearest colour clearly win.
        reach = BLOB_SIZE * (0.7 + 0.6 * math.sqrt(c["weight"]))
        w = (max(c["weight"], 0.1) * math.exp(-d2 / (2 * reach * reach))) ** 4
        weights.append(w)
        total += w
    return _two_colours(palette, weights, total)


def _two_colours(palette: list, weights: list, total: float) -> dict:
    """The colour where the two strongest glows meet: close hues blend, contrasting ones each keep
    their own colour and dim toward the border."""
    order = sorted(range(len(palette)), key=lambda i: -weights[i])
    i = order[0]
    first = palette[i]
    if total <= 0 or len(order) == 1:
        return {"hue": first["hue"], "sat": first["sat"], "v": 100}
    j = order[1]
    second = palette[j]
    wi, wj = weights[i], weights[j]
    share = wj / (wi + wj)  # 0: deep in the first colour, 0.5: on the border
    hue_gap = min(abs(first["hue"] - second["hue"]), 360 - abs(first["hue"] - second["hue"]))
    close = hue_gap < 70 or first["sat"] == 0 or second["sat"] == 0
    if close:
        # Neighbouring hues (or white): a smooth blend, full brightness.
        if first["sat"] == 0 or second["sat"] == 0:
            c = {"hue": (first if first["sat"] else second)["hue"],
                 "sat": round(first["sat"] + (second["sat"] - first["sat"]) * share)}
        else:
            c = _mix(first, second, share)
        c["v"] = 100
        return c
    # Contrasting hues never mix (orange and blue would make magenta): each keeps its own colour
    # and dims toward the border, as Apple's backgrounds go dark between their colours.
    return {"hue": first["hue"], "sat": first["sat"], "v": round(15 + 85 * (1 - 2 * share) ** 0.7)}


ANCHOR_SWAY = 0.05  # how far the borders between pinned colours move side to side (of the desk)
ANCHOR_HEIGHT = 0.6  # height counts less than width when finding a segment's nearest place


def desk_anchors(landmarks: dict, positions: dict, heights: dict, upper: set) -> list:
    """The desk's places colours are pinned to: the saved landmarks (Stream Deck, IR blaster, phone
    stand, charger ..) where they are on the desk, and the foot of each leg."""
    places = []
    for name, seg in sorted((landmarks or {}).items(), key=lambda kv: positions.get(kv[1], 0.5)):
        if seg not in positions:
            continue
        y = (0.3 + 0.7 * heights[seg]) if seg in heights else 0.2 if seg in upper else 0.6
        places.append((name, positions[seg], y))
    if places:
        # And the ends of the run under the desk, so its far ends have colours of their own.
        places += [("left leg", 0.0, 1.0), ("right leg", 1.0, 1.0), ("under left", 0.1, 0.6), ("under right", 0.9, 0.6)]
    return places


def anchor_palette(palette: list, places: list) -> list:
    """The cover's colours pinned to the desk's places: biggest colour first, each to the free place
    nearest where it is on the cover; places left over take the nearest colour, so every place,
    and so every segment, has a colour, and the borders between colours fall between the places."""
    import math

    if not palette or not places:
        return []
    colours = sorted(palette, key=lambda c: -c["weight"])[: len(places)]
    dist = lambda c, p: math.hypot(c["x"] - p[1], (c.get("y", 0.5) - p[2]) * ANCHOR_HEIGHT)
    owner, free = {}, list(range(len(places)))
    for c in colours:
        i = min(free, key=lambda k: dist(c, places[k]))
        owner[i] = c
        free.remove(i)
    for i in free:
        owner[i] = min(colours, key=lambda c: dist(c, places[i]) / (0.6 + c["weight"]))
    return [dict(owner[i], x=places[i][1], y=places[i][2], anchor=i, place=places[i][0]) for i in sorted(owner)]


UNDER_BASE = 0.2  # how strongly the dominant colour holds the run under the desk against the pools
UNDER_POOL = 0.13  # a pool's half-width under the desk (of the desk's width)
UNDER_WAVE_LENGTH = 0.5  # the brightness wave under the desk: one bright and one dim stretch this long
UNDER_WAVE_DEPTH = 0.15  # how dim its dim stretches get
UNDER_WAVE_TRAVEL = 0.5  # how far it travels either way as the look sways


EXTRA_LEVEL = 1.0  # the other lights (table front, Footwell): this share of full brightness unless set


FLOOR_DARK = 35  # the floor light goes off when the cover's bottom is darker than this (0-100)
ALBUM_STRIP_BRIGHTNESS = 100  # the Table strip's own brightness during the glow: full (segments dim only for effects)


NEUTRAL_ACCENT_SHARE = 0.1  # accents under this share of a colourless cover stay highlights
STRIP_LEVEL = 100  # the strip's segments always at full brightness (colours render true only there)
NEUTRAL_LEVEL = 1.0  # white and grey glow at this share (a grey cover is a soft background)


LED_HUES = [(100, 100), (132, 120), (175, 160), (190, 196), (205, 213), (230, 236), (250, 250)]


STRIP_YELLOWS = [(25, 27), (43, 53), (55, 60), (70, 72)]  # the table strip (L930) shows yellows orange


def strip_hue(h: int) -> int:
    """The table strip's own correction (on top of led_hue): its yellows and golds come out
    orange (a gold sent as 43 shows orange; the bulbs show it right), so they are sent further
    towards yellow."""
    pts = STRIP_YELLOWS
    if h <= pts[0][0] or h >= pts[-1][0]:
        return h
    for (a, a2), (b, b2) in zip(pts, pts[1:]):
        if a <= h <= b:
            return round(a2 + (b2 - a2) * (h - a) / (b - a))
    return h


def led_hue(hue: float) -> int:
    """A screen hue as the lights' hue: the LEDs show teals and blues differently from a screen."""
    h = hue % 360
    if h >= 348 or h <= 10:
        # Reds as pure red (a screen's slightly blue reds show as pink on the LEDs).
        h = 0
    # Measured against the desk: teal greens show bluer than on a screen (drawn toward green),
    # and sky to royal blues show cyan (drawn toward deep blue).
    for (a0, b0), (a1, b1) in zip(LED_HUES, LED_HUES[1:]):
        if a0 <= h <= a1:
            h = b0 + (b1 - b0) * (h - a0) / (a1 - a0)
            break
    return round(h) % 360


COVER_LEVEL_FLOOR = 0.5  # the glow for an all-black cover, as a share of full
WINDOW_DARK_DIM = 0.4    # how much a black part of the cover dims the segments it lights


def cover_level(palette: list) -> float:
    """How bright the glow is for a cover: full for a bright cover, down to an eighth for a mostly
    black one (Apple's background for it is dark too)."""
    lit = (palette[0].get("lit", 1.0) if palette else 1.0)
    return min(1.0, COVER_LEVEL_FLOOR + (1 - COVER_LEVEL_FLOOR) * (lit / 0.6) ** 1.5)


SPOT_WIDTH = 1  # an accent's spot: its place's segment and this many either side, along the run


def accent_places(accents: list, positions: dict, heights: dict, upper: set, landmarks: dict) -> list:
    """Each accent at the saved place (Stream Deck, IR blaster, phone stand, charger ..) nearest
    where it sits on the cover, biggest first, one accent a place."""
    import math

    places = []
    for name, seg in (landmarks or {}).items():
        if seg in positions and seg not in heights:
            places.append((name, seg, positions[seg], 0.2 if seg in upper else 0.75))
    out, free = [], list(places)
    for c in sorted(accents, key=lambda c: -c["weight"]):
        if not free:
            break
        p = min(free, key=lambda p: math.hypot(c["x"] - p[2], (c.get("y", 0.5) - p[3]) * ANCHOR_HEIGHT))
        free.remove(p)
        out.append(dict(c, place=p[0], seg=p[1]))
    return out


def accent_spots(accents: list, positions: dict, heights: dict, upper: set, landmarks: dict) -> dict:
    """segment -> colour for the accents' spots: full at the place, a little softer either side."""
    spots = {}
    for c in accent_places(accents, positions, heights, upper, landmarks):
        seg = c["seg"]
        run = [s for s in positions if s not in heights and ((s in upper) == (seg in upper))]
        near = sorted(run, key=lambda s: abs(positions[s] - positions[seg]))[: 1 + 2 * SPOT_WIDTH]
        for s in near:
            spots[s] = {"hue": c["hue"], "sat": c["sat"], "v": 100 if s == seg else 75}
    return spots


def desk_states(palette: list, positions: dict, heights: dict, upper: set, landmarks: dict,
                angle: float = 0.0, total: int = STRIP_SEGMENTS):
    """The desk's look for a cover: the run behind the monitor carries all the cover's colours,
    pinned to the saved places along it (Stream Deck, IR blaster, phone stand), with extra places
    between them so every colour has one; the run under the desk is a downglow of the dominant
    colour; each leg goes from the colour at its end of the back run down to the downglow.
    Returns (states, pinned) or ([], []) when the map has no back run."""
    import math

    back = sorted(seg for seg in positions if seg in upper and seg not in heights)
    if not palette or not back:
        return [], []
    # Accents (small strong colours: a sunset, a logo) are lit as spots at the desk's saved
    # places; the rest fill the runs.
    highlights = [c for c in palette if c.get("accent") and c["sat"] > 0]
    main = [c for c in palette if c not in highlights]
    if not [c for c in main if c["sat"] > 0]:
        if highlights and sum(c.get("share", 1) for c in highlights) < NEUTRAL_ACCENT_SHARE:
            # A black-and-white cover with a small strong colour (a red logo): the desk in a soft
            # neutral, the colour only as highlights, as Apple's grey background with its streak.
            main = [{"hue": 0, "sat": 0, "weight": 1.0, "x": 0.5, "y": 0.5, "lit": highlights[0].get("lit", 1.0)}]
        else:
            # The accents are the cover's only colours: they fill the runs instead.
            highlights, main = [], palette
    coloured = [c for c in main if c["sat"] > 0]
    dominant = max(coloured or main, key=lambda c: c["weight"])
    whites = [c for c in main if c["sat"] == 0]
    if whites and max(c["weight"] for c in whites) >= 0.5:
        # A mostly white or silver cover: a soft neutral under the desk, its colours as pools.
        dominant = max(whites, key=lambda c: c["weight"])
    colours = sorted(main, key=lambda c: -c["weight"])[:5]
    if len([c for c in colours if c["sat"] > 0]) <= 1 and colours[0]["sat"] > 0:
        # One colour: its neighbouring shades along the back run (as Apple's background turns a
        # single green into deep and light greens), so the desk is never one flat wash.
        base = max(colours, key=lambda c: c["sat"])
        colours = [dict(base, hue=(base["hue"] + turn) % 360, weight=base["weight"] / 3, x=x)
                   for turn, x in ((-14, 0.1), (0, 0.5), (-6, 0.9))] + [c for c in colours if c["sat"] == 0]
    # The back run's places: its landmarks, then midpoints until every colour has one.
    xs = sorted({positions[seg] for seg in (landmarks or {}).values() if seg in back})
    if not xs:
        xs = [positions[back[0]], positions[back[-1]]]
    places = [(f"x{x:.2f}", x, 0.2) for x in xs]
    while len(places) < len(colours):
        gaps = [(places[i + 1][1] - places[i][1], i) for i in range(len(places) - 1)]
        if not gaps:
            break
        _, i = max(gaps)
        mid = (places[i][1] + places[i + 1][1]) / 2
        places.insert(i + 1, (f"x{mid:.2f}", mid, 0.2))
    names = {positions[seg]: name for name, seg in (landmarks or {}).items() if seg in back}
    places = [(names.get(x, f"between {x:.2f}"), x, y) for _, x, y in places]
    # Every colour gets a place, in the cover's left-to-right order; extra places take the nearest.
    if len(colours) == len(places):
        # One colour a place: the cover's colours in their left-to-right order.
        pinned = [dict(c, x=p[1], y=p[2], anchor=i, place=p[0])
                  for i, (c, p) in enumerate(zip(sorted(colours, key=lambda c: c["x"]), places))]
    else:
        pinned = anchor_palette(colours, places)
    by_segment = {}
    for seg in back:
        by_segment[seg] = blob_colour(pinned, positions[seg], 0.2, angle)
    down = {"hue": dominant["hue"], "sat": dominant["sat"], "v": 100}
    # Under the desk: the dominant colour fills the run, with each other colour as a pool under
    # its place behind the monitor (dimming where contrasting colours meet), and a slow wave of
    # brightness travelling along it.
    accents = [c for c in pinned if (c["hue"], c["sat"]) != (dominant["hue"], dominant["sat"])]
    # Accents from the cover's lower half pool under the desk too, where they sit across it.
    accents += [dict(c, anchor=len(accents) + i) for i, c in enumerate(highlights) if c.get("y", 0.5) >= 0.5]
    wave_at = angle / BLOB_SWIRL * UNDER_WAVE_TRAVEL if BLOB_SWIRL else 0.0

    def under_colour(seg, x):
        sway = angle / BLOB_SWIRL * ANCHOR_SWAY if BLOB_SWIRL else 0.0
        entries, weights = [down], [UNDER_BASE]
        for c in accents:
            cx = c["x"] - sway * (1 if c["anchor"] % 2 else -1)
            entries.append(c)
            weights.append(math.exp(-((x - cx) ** 2) / (2 * UNDER_POOL * UNDER_POOL)))
        c = dict(_two_colours(entries, weights, sum(weights)))
        wave = 0.5 + 0.5 * math.cos(2 * math.pi * (x - wave_at) / UNDER_WAVE_LENGTH)
        c["v"] = max(10, round(c.get("v", 100) * (1 - UNDER_WAVE_DEPTH * wave)))
        return c

    ends = {0: blob_colour(pinned, positions[back[0]], 0.2, angle), 1: blob_colour(pinned, positions[back[-1]], 0.2, angle)}
    for seg, x in positions.items():
        if seg in by_segment:
            continue
        if seg in heights:
            top = dict(ends[0 if x < 0.5 else 1], v=100)
            # The floor end: the glow under the desk at that side (its pools included).
            floor = dict(under_colour(None, 0.0 if x < 0.5 else 1.0), v=100)
            h = heights[seg]
            w_top, w_down = math.exp(-(h / 0.45) ** 2), math.exp(-((1 - h) / 0.45) ** 2)
            by_segment[seg] = _two_colours([top, floor], [w_top, w_down], w_top + w_down)
        else:
            by_segment[seg] = under_colour(seg, x)
    spots = accent_spots(highlights, positions, heights, upper, landmarks)
    for seg, c in spots.items():
        by_segment[seg] = c
    if spots:
        pinned = pinned + [dict(c, place=f"spot {c['place']}") for c in accent_places(highlights, positions, heights, upper, landmarks)]
    # A mostly dark cover glows dimmer, as Apple's backgrounds do (never below a third).
    level = cover_level(palette)
    states = [
        [led_hue(c["hue"]), c["sat"], max(5, round(c.get("v", 100) * level * (NEUTRAL_LEVEL if c["sat"] == 0 else 1))), 0]
        for c in (by_segment.get(seg) or by_segment[min(by_segment, key=lambda v: abs(v - seg))] for seg in range(total))
    ]
    return states, pinned


def blob_states(palette: list, positions: dict, heights: dict, upper: set, angle: float = 0.0,
                total: int = STRIP_SEGMENTS) -> list:
    """One colour per segment from blob_colour, the desk taken as the cover enlarged: the run
    behind the monitor near its top, the run under the desk below the middle, the legs from the
    top down to the floor."""
    by_segment = {}
    for seg, x in positions.items():
        if seg in heights:
            y = 0.3 + 0.7 * heights[seg]
        elif seg in upper:
            y = 0.2
        else:
            y = 0.6
        by_segment[seg] = blob_colour(palette, x, y, angle)
    if not by_segment:
        return []
    return [
        [c["hue"], c["sat"], c.get("v", 100), 0]
        for c in (by_segment.get(seg) or by_segment[min(by_segment, key=lambda v: abs(v - seg))] for seg in range(total))
    ]


def cover_slices(data: bytes, ranges: list) -> list:
    """For each (top, bottom) range of the cover's height (0 top, 1 bottom), the whole width's
    strongest colour (None when it has none): for the single-colour lights."""
    pixels = _cover_pixels_xy(data)
    return [_band_colour([(r, g, b) for x, y, r, g, b in pixels if y0 <= y < y1]) for y0, y1 in ranges]


def _along(bands: list, at: float) -> dict:
    """The colour at a point 0-1 along a list of colours, blended between the two nearest."""
    at = min(max(at, 0.0), 1.0) * (len(bands) - 1)
    i = min(int(at), len(bands) - 2) if len(bands) > 1 else 0
    t = at - i
    a, b = bands[i], bands[min(i + 1, len(bands) - 1)]
    if a["sat"] == 0 or b["sat"] == 0:
        return {"hue": (a if a["sat"] else b)["hue"], "sat": round(a["sat"] + (b["sat"] - a["sat"]) * t)}
    return _mix(a, b, t)


def field_states(field: dict, positions: dict, upper: set, phase: float = 0.0, total: int = STRIP_SEGMENTS, heights: dict = None) -> list:
    """One colour per segment from the cover field: each segment's place across the desk (shifted
    by phase, for the slow drift) picks between the two nearest columns, blended; the upper run
    takes the cover's top half, the rest its bottom half."""
    by_segment = {}
    heights = heights or {}
    for seg, x in positions.items():
        edge = field.get("left" if x < 0.5 else "right")
        if seg in heights and edge:
            # A leg: the cover's edge on that side, top to bottom.
            by_segment[seg] = _along(edge, heights[seg])
            continue
        bands = field["top" if seg in upper else "bottom"]
        if not bands or not bands[0]:
            continue
        at = min(max(x + phase, 0.0), 1.0) * (len(bands) - 1)
        i = min(int(at), len(bands) - 2) if len(bands) > 1 else 0
        t = at - i
        a, b = bands[i], bands[min(i + 1, len(bands) - 1)]
        if a["sat"] == 0 or b["sat"] == 0:
            c = dict(a if t < 0.5 else b)
            c["sat"] = round(a["sat"] + (b["sat"] - a["sat"]) * t)
            c["hue"] = (a if a["sat"] else b)["hue"]
        else:
            c = _mix(a, b, t)
        by_segment[seg] = c
    if not by_segment:
        return []
    return [
        [c["hue"], c["sat"], 100, 0]
        for c in (by_segment.get(seg) or by_segment[min(by_segment, key=lambda v: abs(v - seg))] for seg in range(total))
    ]


def _mix(a, b, t):
    """Between two light colours (the hue the short way round)."""
    dh = ((b["hue"] - a["hue"] + 180) % 360) - 180
    return {"hue": round(a["hue"] + dh * t) % 360, "sat": round(a["sat"] + (b["sat"] - a["sat"]) * t)}


def placed_states(palette: list, positions: dict, total: int = STRIP_SEGMENTS) -> list:
    """Colours by where each segment sits across the desk (positions: segment -> 0 left to 1
    right, as seen from the seat; 0.5 the centre): the palette laid left to right as on the
    cover, each taking a width by how much of the cover it fills, blended where two meet."""
    colours = sorted(palette, key=lambda c: c["x"])
    if not colours or not positions:
        return []
    total_weight = sum(c["weight"] for c in colours) or 1
    # Each colour at least 8 % of the width.
    widths = [max(0.08, c["weight"] / total_weight) for c in colours]
    scale = 1 / sum(widths)
    edges, at = [], 0.0
    for w in widths[:-1]:
        at += w * scale
        edges.append(at)
    blend = 0.05

    def colour_at(x):
        i = sum(1 for e in edges if x >= e)
        c = colours[i]
        # Near an edge: part way to the neighbour.
        if i < len(edges) and edges[i] - x < blend:
            return _mix(c, colours[i + 1], 0.5 * (1 - (edges[i] - x) / blend))
        if i > 0 and x - edges[i - 1] < blend:
            return _mix(c, colours[i - 1], 0.5 * (1 - (x - edges[i - 1]) / blend))
        return c

    by_segment = {seg: colour_at(min(1.0, max(0.0, x))) for seg, x in positions.items()}
    states = []
    for seg in range(total):
        c = by_segment.get(seg) or by_segment[min(by_segment, key=lambda v: abs(v - seg))]
        states.append([c["hue"], c["sat"], 100, 0])
    return states


def strip_states(palette: list, rows: list, total: int = STRIP_SEGMENTS) -> list:
    """Every run of the strip (rows: each its visible segments, left to right from the seat)
    takes the same colours at the same place; other segments the nearest coloured one."""
    by_segment = {}
    for order in rows:
        states = _row_states(palette, order, total)
        for seg in order:
            by_segment[seg] = states[seg]
    if not by_segment:
        return []
    return [by_segment.get(seg) or by_segment[min(by_segment, key=lambda v: abs(v - seg))] for seg in range(total)]


def _row_states(palette: list, order: list, total: int = STRIP_SEGMENTS) -> list:
    """One colour per segment: the palette ordered as on the cover (left to right), each given a
    share of the visible segments (in order, as seen from the seat) by how much of the cover it
    fills, a soft blend where two meet; hidden segments take the nearest visible colour."""
    colours = sorted(palette, key=lambda c: c["x"])
    n = len(order)
    if not colours or not n:
        return []
    # Shares by weight (each at least two segments), by largest remainder.
    raw = [max(2, c["weight"] * n) for c in colours]
    scale = n / sum(raw)
    exact = [r * scale for r in raw]
    counts = [int(e) for e in exact]
    for i in sorted(range(len(exact)), key=lambda i: exact[i] - counts[i], reverse=True)[: n - sum(counts)]:
        counts[i] += 1
    along = []
    for c, count in zip(colours, counts):
        along += [c] * count
    # Blend over two segments either side of each meeting point.
    blended = list(along)
    edge = 0
    for i, count in enumerate(counts[:-1]):
        edge += count
        a, b = colours[i], colours[i + 1]
        for offset, t in ((-2, 0.2), (-1, 0.4), (0, 0.6), (1, 0.8)):
            j = edge + offset
            if 0 <= j < n and min(counts[i], counts[i + 1]) >= 4:
                blended[j] = _mix(a, b, t)
    by_segment = {seg: blended[i] for i, seg in enumerate(order)}
    visible = sorted(by_segment)
    states = []
    for seg in range(total):
        c = by_segment.get(seg) or by_segment[min(visible, key=lambda v: abs(v - seg))]
        states.append([c["hue"], c["sat"], 100, 0])
    return states


FLOOR_WHITE_SHARE = 0.003  # a one-colour cover with this much white: Footwell a dim white (else off)
FLOOR_WHITE_LEVEL = 0.4    # .. at this much of its usual level
UNDER_DISTINCT = 60  # glow colours under the desk this far apart in hue are separate colours


def hue_apart(a: float, b: float) -> float:
    return min(abs(a - b) % 360, 360 - abs(a - b) % 360)


def floor_colour(bottom: dict, front: dict, palette: list):
    """The Footwell's colour: a layer of its own under the desk's glow. The cover's bottom if that
    differs from the table front's colour; else the cover's next colour (Led Zeppelin II's
    yellow under its blue); else the bottom's colour as it is. None if there is none."""
    def far(a, b):
        return min(abs(a - b), 360 - abs(a - b)) > 40

    has_bottom = not bottom.get("empty") and bottom.get("sat", 0) > 0
    has_front = not front.get("empty") and front.get("sat", 0) > 0
    if has_bottom and (not has_front or far(bottom["hue"], front["hue"])):
        return {"hue": bottom["hue"], "sat": bottom["sat"]}
    if has_front:
        for c in sorted((c for c in palette if c["sat"] > 0), key=lambda c: -c["weight"]):
            if far(c["hue"], front["hue"]) and c["weight"] >= 0.05:
                return {"hue": c["hue"], "sat": max(c["sat"], 85 if 35 <= c["hue"] <= 75 else 70)}
    if has_bottom:
        return {"hue": bottom["hue"], "sat": bottom["sat"]}
    return None


class AlbumLight:
    """The table light in the colours of the Apple Music cover, under the scene look's conditions.

    strip-map.json (from the calibration) holds the visible segments in order from the seat's
    left to right; strip-test.json, while it exists, paints a calibration pattern instead.
    """

    def __init__(self, args, plugs, now_playing) -> None:
        folder = Path(args.lgtv_key_dir).expanduser()
        self.map_file = folder / "strip-map.json"
        self.test_file = folder / "strip-test.json"
        # Other lights taking a cover colour too: {"extra": [{"name": .., "colour": 1}, ..]}
        # (colour 1: the cover's main colour, 2: the next, ...).
        self.extra_file = folder / "album-lights.json"
        self.saved = {}  # light id -> its look before the album colours (None: it was off)
        self.active_scene = ""
        self.plugs = plugs
        self.np = now_playing
        self.active = False  # the album colours are on the light
        self.applied = None  # the artwork they are from
        self.cover_seen = None
        self.cover_since = 0.0
        self.paused_since = None
        self.last_change = 0.0
        self.palettes = {}  # artwork id -> palette
        self.fields = {}  # artwork id -> cover field
        self.sent_states = None
        self.drift_at = 0.0
        self.test_shown = None  # the test pattern on the light (its file's text)
        self.pinned_logged = None
        self.waiting_logged = None
        self.darkened = set()  # other lights turned off for a dark cover (on again afterwards)
        self.held_logged = None
        # Lights the glow turned off itself, with their looks before, kept across restarts (so a
        # restart does not take them for lights someone turned off).
        self.dark_file = folder / "album-darkened.json"
        try:
            kept = json.loads(self.dark_file.read_text())
            self.kept_dark = {str(k): v for k, v in (kept.get("looks") or {}).items()}
        except (OSError, ValueError, AttributeError):
            self.kept_dark = {}

    def _positions(self) -> dict:
        """strip-map.json "positions": segment -> 0 (left) to 1 (right) from the seat."""
        try:
            saved = json.loads(self.map_file.read_text()).get("positions") or {}
            return {int(seg): float(x) for seg, x in saved.items()}
        except (OSError, ValueError, AttributeError):
            return {}

    def _heights(self) -> dict:
        """strip-map.json "heights": leg segments -> 0 (top) to 1 (floor)."""
        try:
            return {int(seg): float(h) for seg, h in (json.loads(self.map_file.read_text()).get("heights") or {}).items()}
        except (OSError, ValueError, AttributeError):
            return {}

    def _upper(self) -> set:
        try:
            return {int(seg) for seg in json.loads(self.map_file.read_text()).get("upper") or []}
        except (OSError, ValueError, AttributeError):
            return set()

    def _landmarks(self) -> dict:
        """strip-map.json "landmarks": name -> segment (Stream Deck, IR blaster, phone stand ..)."""
        try:
            return {str(k): int(v) for k, v in (json.loads(self.map_file.read_text()).get("landmarks") or {}).items()}
        except (OSError, ValueError, AttributeError):
            return {}

    def _spans(self) -> dict:
        """strip-map.json "spans": name -> [first, last] segment (tvstands: between the TV's stands)."""
        try:
            return {str(k): [int(v[0]), int(v[1])] for k, v in (json.loads(self.map_file.read_text()).get("spans") or {}).items()}
        except (OSError, ValueError, AttributeError, TypeError, IndexError):
            return {}

    def _states(self, palette: list, field=None, phase: float = 0.0) -> list:
        positions = self._positions()
        if positions:
            heights, upper = self._heights(), self._upper()
            states, pinned = map_states(palette, field, positions, heights, upper, self._landmarks(), phase * BLOB_SWIRL / ALBUM_DRIFT_SWING, spans=self._spans())
            if not states:
                states, pinned = desk_states(palette, positions, heights, upper, self._landmarks(), phase * BLOB_SWIRL / ALBUM_DRIFT_SWING)
            if states:
                if pinned != self.pinned_logged:
                    self.pinned_logged = pinned
                    under = states[min(positions, key=lambda seg: abs(positions[seg] - 0.5) + (seg in upper or seg in heights))]
                    LOG.info("Table light: at %s; under the desk h%s s%s",
                             ", ".join(f"{c['place']} h{c['hue']}" + (f" s{c['sat']}" if "sat" in c else "") for c in pinned), under[0], under[1])
                return states
            places = desk_anchors(self._landmarks(), positions, heights, upper)
            pinned = anchor_palette(palette, places)
            if pinned and pinned != self.pinned_logged:
                self.pinned_logged = pinned
                LOG.info("Table light: colours at %s", ", ".join(f"{c['place']} h{c['hue']}" for c in pinned))
            return blob_states(pinned or palette, positions, heights, upper, phase * BLOB_SWIRL / ALBUM_DRIFT_SWING)
        return placed_states(palette, positions) if positions else strip_states(palette, self._rows())

    def _rows(self) -> list:
        """The strip's runs, each its visible segments left to right from the seat (strip-map.json:
        "rows": [[..], [..]], or one "order")."""
        try:
            saved = json.loads(self.map_file.read_text())
            rows = saved.get("rows") or ([saved["order"]] if saved.get("order") else None)
            if rows:
                return [[int(seg) for seg in row] for row in rows if row]
        except (OSError, ValueError):
            pass
        return [list(range(STRIP_SEGMENTS))]

    def _rule(self, light, look, states, name) -> dict:
        template = self.plugs.segment_template(light, look)
        return {
            **template,
            "name": name,
            "custom": 1,
            "enable": 1,
            # The glow sets its own brightness per segment (dark covers dimmer), so the strip
            # itself runs at least near full, not at the scene look's lower level.
            "brightness": ALBUM_STRIP_BRIGHTNESS,
            "type": "none",
            "speed": 0,
            "carousel": 0,
            "segments": list(range(len(states))),
            "states": states,
            "display_colors": states[:: max(1, len(states) // 4)][:4],
        }

    def _under_hues(self, states: list) -> list:
        """The glow under the desk as its distinct colours, [(hue, sat)] biggest first: hues at
        least UNDER_DISTINCT apart, each on at least a quarter of the run."""
        positions, upper, heights = self._positions(), self._upper(), self._heights()
        under = [g for g in positions if g not in upper and g not in heights and g < len(states)]
        groups = []
        for g in under:
            h, sat = states[g][0], states[g][1]
            if sat <= 0:
                continue
            group = next((gr for gr in groups if hue_apart(gr[0], h) < UNDER_DISTINCT), None)
            if group:
                group[2] += 1
            else:
                groups.append([h, sat, 1])
        big = [gr for gr in sorted(groups, key=lambda gr: -gr[2]) if gr[2] >= 0.25 * max(len(under), 1)]
        return [(gr[0], gr[1]) for gr in big]

    def _extras(self) -> list:
        """(light id, colour rank, (top, bottom) of the cover or None) for the other lights that
        follow the cover: a "band" takes that slice of the cover's height, else the rank-th colour."""
        try:
            listed = json.loads(self.extra_file.read_text()).get("extra") or []
        except (OSError, ValueError, AttributeError):
            return []
        out = []
        for entry in listed:
            light = self.plugs.light_named(str(entry.get("name", "")))
            if light:
                band = entry.get("band")
                band = (float(band[0]), float(band[1])) if isinstance(band, list) and len(band) == 2 else None
                level = entry.get("level")
                level = min(1.0, max(0.05, float(level))) if isinstance(level, (int, float)) else EXTRA_LEVEL
                out.append((light, max(1, int(entry.get("colour", 1))), band, level))
        return out

    def _keep_dark(self) -> None:
        """Saves the lights the glow has turned off, with their looks before it."""
        try:
            looks = {k: self.saved.get(k) for k in self.darkened if self.saved.get(k) is not None}
            if looks:
                self.dark_file.write_text(json.dumps({"looks": looks}))
            else:
                self.dark_file.unlink(missing_ok=True)
        except (OSError, TypeError, ValueError) as exc:
            LOG.debug("Table light: darkened lights not kept: %s", exc)

    async def _hand_back(self, plug_session, table, why) -> None:
        if not self.active:
            return
        self.active = False
        self.applied = None
        light, scene = table.setup.get("light"), table.album_scene
        LOG.info("Table light: album colours off (%s)", why)
        saved, self.saved = self.saved, {}
        darkened, self.darkened = self.darkened, set()
        self._keep_dark()
        # Another scene now: it sets its own lights, so nothing is put back over them.
        if scene != self.active_scene or (why == "conditions" and not scene):
            return
        for light_id, look in saved.items():
            if look is None:
                continue
            try:
                if light_id == light and scene and table.album_gate:
                    try:
                        await self.plugs.apply_look(plug_session, light, scene)
                        continue
                    except KeyError:
                        pass
                if light_id in darkened:
                    # Turned off for a dark cover: on again first, then its look back.
                    await self.plugs.set_light_on(plug_session, light_id, True)
                await self.plugs.apply_saved(plug_session, light_id, look, "the look before the album colours")
            except Exception as exc:
                LOG.warning("Table light: %s not set back: %s", light_id, exc)

    async def _test(self, plug_session, table, light) -> bool:
        """A calibration pattern while strip-test.json exists (True: one is shown)."""
        try:
            text = self.test_file.read_text()
        except OSError:
            if self.test_shown is not None:
                self.test_shown = None
                LOG.info("Table light: test pattern off")
                scene = table.album_scene
                if scene:
                    try:
                        await self.plugs.apply_look(plug_session, light, scene)
                    except Exception as exc:
                        LOG.warning("Table light: scene look not set back: %s", exc)
            return False
        if text == self.test_shown:
            return True
        try:
            test = json.loads(text)
        except ValueError:
            return True
        pattern = test.get("pattern")
        blocks = [(0, 100), (30, 100), (60, 100), (120, 100), (180, 100), (220, 100), (270, 100), (300, 100), (330, 60), (0, 0)]
        states = []
        if pattern == "blocks":
            # 10 blocks of 5: red, orange, yellow, green, cyan, blue, purple, magenta, pink, white;
            # the first segment white and the last off mark the start and the end.
            for seg in range(STRIP_SEGMENTS):
                hue, sat = blocks[min(seg // 5, 9)]
                states.append([hue, sat, 100, 0])
            states[0] = [0, 0, 100, 0]
            states[-1] = [0, 0, 1, 0]
        elif pattern == "markers":
            # The listed segments white, the rest dim blue.
            marked = {int(s) for s in test.get("segments", [])}
            states = [[0, 0, 100, 0] if seg in marked else [230, 100, 8, 0] for seg in range(STRIP_SEGMENTS)]
        elif pattern == "rainbow":
            # Red to violet across the visible segments, left to right from the seat (the map).
            positions = self._positions()
            if positions:
                palette = {seg: round(300 * min(1, max(0, x))) for seg, x in positions.items()}
            else:
                palette = {}
                for order in self._rows():
                    palette.update({seg: round(300 * i / max(1, len(order) - 1)) for i, seg in enumerate(order)})
            states = [[palette.get(seg, 0), 100 if seg in palette else 0, 100 if seg in palette else 1, 0] for seg in range(STRIP_SEGMENTS)]
        elif pattern == "spots":
            # Single segments in their own colours ({"spots": {"6": [hue, sat], ..}}), the rest off.
            spots = {int(k): v for k, v in (test.get("spots") or {}).items()}
            states = [[spots[seg][0], spots[seg][1], 100, 0] if seg in spots else [0, 0, 0, 0] for seg in range(STRIP_SEGMENTS)]
        elif pattern == "legs":
            # The legs only, red at the top to violet at the floor (the map's heights); the rest off.
            heights = self._heights()
            states = [[round(300 * heights[seg]), 100, 100, 0] if seg in heights else [0, 0, 0, 0] for seg in range(STRIP_SEGMENTS)]
        elif pattern == "split":
            # Each run's left half red, its right half white (as seen from the seat).
            colour = {}
            for seg, x in self._positions().items():
                colour[seg] = [0, 100, 100, 0] if x < 0.5 else [0, 0, 100, 0]
            for order in [] if colour else self._rows():
                half = len(order) // 2
                colour.update({seg: [0, 100, 100, 0] if i < half else [0, 0, 100, 0] for i, seg in enumerate(order)})
            states = [colour.get(seg, [0, 0, 1, 0]) for seg in range(STRIP_SEGMENTS)]
        else:
            return True
        rule = {**self._rule(light, table.album_scene, states, "Calibration"), "brightness": 100}
        try:
            if await self.plugs.apply_segments(plug_session, light, rule):
                self.test_shown = text
                self.active = False
                LOG.info("Table light: test pattern %s", pattern)
            else:
                LOG.info("Table light: off, turn it on for the test pattern")
        except Exception as exc:
            LOG.warning("Table light: test pattern failed: %s", exc)
        return True

    async def _drift(self, plug_session, table, light, cover, now) -> None:
        """The slow sway: every ALBUM_DRIFT_SECONDS the gradient shifts a little, back and forth
        (a full swing in about two minutes); sent only when a segment changes."""
        import math

        if not ALBUM_MOTION:
            return  # a still glow: it changes only with the cover
        field = self.fields.get(cover)
        if not self.palettes.get(cover) or now - self.drift_at < ALBUM_DRIFT_SECONDS or now - self.last_change < ALBUM_MIN_GAP_SECONDS:
            return
        self.drift_at = now
        phase = ALBUM_DRIFT_SWING * math.sin(2 * math.pi * now / ALBUM_DRIFT_PERIOD)
        states = self._states(self.palettes.get(cover) or [], field, phase)
        if states and self.sent_states:
            # Never a jump: each segment moves only a little toward where it is going.
            states = ease_states(self.sent_states, states, EASE_DRIFT)
        if not states or states == self.sent_states:
            return
        try:
            if await self.plugs.apply_segments(plug_session, light, self._rule(light, table.album_scene, states, "Album")):
                self.sent_states = states
                self.last_change = now
        except Exception as exc:
            LOG.debug("Table light: drift not sent: %s", exc)

    async def step(self, plug_session, table) -> None:
        light = table.setup.get("light")
        if not light:
            return
        if await self._test(plug_session, table, light):
            return
        now = time.monotonic()
        st = self.np
        if st.app_id is None and st.playing:
            # Just connected: the Apple TV names the app after its first update, not in it.
            st._refresh_app()
        music = _is_apple_music(st.app_id)
        playing = bool(st.playing and st.playing.device_state == DeviceState.Playing)
        held = ("conditions" if not table.album_gate else "not Apple Music" if not music
                else "light off" if table.light_on is False else "not playing" if not playing else None)
        if held != self.held_logged:
            self.held_logged = held
            if held:
                LOG.info("Table light: album colours held (%s; app %s)", held, st.app_id)
        if not table.album_gate or not music or table.light_on is False:
            self.paused_since = None
            await self._hand_back(plug_session, table, "conditions" if not table.album_gate else "not Apple Music" if not music else "light off")
            return
        if not playing:
            if self.active:
                if self.paused_since is None:
                    self.paused_since = now
                elif now - self.paused_since > ALBUM_HOLD_SECONDS:
                    self.paused_since = None
                    await self._hand_back(plug_session, table, "paused")
            return
        self.paused_since = None
        waiting = ("no cover yet" if not st.artwork or not st.artwork_id
                   else f"light is {table.light_on}" if table.light_on is not True else None)
        if waiting != self.waiting_logged:
            self.waiting_logged = waiting
            if waiting:
                LOG.info("Table light: album colours waiting (%s)", waiting)
        if waiting:
            return
        cover = st.artwork_id
        if cover != self.cover_seen:
            self.cover_seen, self.cover_since = cover, now
        if cover == self.applied and self.active:
            await self._drift(plug_session, table, light, cover, now)
            return
        if now - self.cover_since < ALBUM_SETTLE_SECONDS:
            return
        if now - self.last_change < ALBUM_MIN_GAP_SECONDS:
            return
        palette = self.palettes.get(cover)
        if palette is None:
            try:
                # The cover last used, kept for checking how it was read.
                (self.map_file.parent / "last-cover.img").write_bytes(st.artwork[0])
            except Exception:
                pass
            try:
                palette = await asyncio.get_running_loop().run_in_executor(None, cover_palette, st.artwork[0])
            except Exception as exc:
                LOG.warning("Table light: cover colours not read: %s", exc)
                self.applied = cover
                return
            if len(self.palettes) > 50:
                self.palettes.clear()
            self.palettes[cover] = palette
        field = self.fields.get(cover)
        if field is None:
            try:
                field = await asyncio.get_running_loop().run_in_executor(None, cover_map, st.artwork[0])
            except Exception as exc:
                LOG.info("Table light: cover field not read: %s", exc)
                field = None
            if len(self.fields) > 50:
                self.fields.clear()
            self.fields[cover] = field
        self.drift_at = now
        states = self._states(palette, field)
        if ALBUM_MOTION and self.active and self.sent_states:
            # A new cover while the glow is on: a first step toward it, the drift eases the rest.
            states = ease_states(self.sent_states, states, EASE_NEW_COVER)
        self.sent_states = states
        if not states:
            return
        self.last_change = now
        extras = self._extras()
        if not self.active:
            # What every light looks like now, to put back afterwards.
            self.active_scene = table.album_scene
            self.saved = {}
            for light_id in [light] + [e[0] for e in extras]:
                try:
                    self.saved[light_id] = await self.plugs.snapshot(plug_session, light_id)
                except Exception as exc:
                    LOG.info("Table light: %s look not read: %s", light_id, exc)
                if self.saved.get(light_id) is None and light_id in self.kept_dark:
                    # Off only because the glow turned it off (before a restart): its look then.
                    self.saved[light_id] = self.kept_dark[light_id]
                    self.darkened.add(light_id)
                    self._keep_dark()
            self.kept_dark = {}
        by_weight = sorted(palette, key=lambda c: -c["weight"])
        level = cover_level(palette)
        for light_id, rank, band, extra_level in extras:
            if self.saved.get(light_id) is None:
                LOG.info("Table light: %s left alone (it was off)", self.plugs.lights.get(light_id, {}).get("name", light_id))
                continue  # it was off: left alone
            c = (blob_colour(palette, 0.5, (band[0] + band[1]) / 2) if band else None) or by_weight[min(rank, len(by_weight)) - 1]
            if rank == 1 and field and field.get("pixels") and not neutral_cover(palette):
                # Table front lights the floor under the desk with the run there: the cover's
                # biggest colour, which the gradient on that run mixes with.
                whole = map_colour(field["pixels"], palette, 0.0, 1.0001, 0.0, 1.0001, narrow=True)
                if not whole.get("empty") and whole["sat"] > 0:
                    c = {"hue": whole["hue"], "sat": max(whole["sat"], 70)}
            neutral = neutral_cover(palette)
            if rank == 1 and not neutral:
                # Table front washes over the glow under the desk: it takes that glow's own colour,
                # and is off when the glow there is two or more colours (it would drown them).
                under_hues = self._under_hues(states)
                if len(under_hues) >= 2:
                    if light_id not in self.darkened:
                        try:
                            await self.plugs.set_light_on(plug_session, light_id, False)
                            self.darkened.add(light_id)
                            self._keep_dark()
                            LOG.info("Table light: %s off (the glow under the desk is %d colours)",
                                     self.plugs.lights.get(light_id, {}).get("name", light_id), len(under_hues))
                        except Exception as exc:
                            LOG.info("Table light: %s not turned off: %s", light_id, exc)
                    continue
                if under_hues and hue_apart(c["hue"], under_hues[0][0]) >= 40:
                    c = {"hue": under_hues[0][0], "sat": under_hues[0][1]}
            if neutral:
                # A black-and-white cover: soft white, and the floor dark when its bottom is.
                c = {"hue": 0, "sat": 0}
            if band and band[0] >= 0.6 and field and field.get("pixels"):
                # The floor light (Footwell): a layer under the legs and the glow under the desk,
                # the cover's bottom across its width; off where the cover's bottom is dark.
                bottom = map_colour(field["pixels"], palette, 0.0, 1.0001, band[0], 1.0001)
                if bottom.get("v", 100) < FLOOR_DARK:
                    if light_id not in self.darkened:
                        try:
                            await self.plugs.set_light_on(plug_session, light_id, False)
                            self.darkened.add(light_id)
                            self._keep_dark()
                            LOG.info("Table light: %s off (the cover's bottom is dark)", light_id)
                        except Exception as exc:
                            LOG.info("Table light: %s not turned off: %s", light_id, exc)
                    continue
                coloured = [p for p in palette if p["sat"] > 0]
                if not neutral and len(coloured) == 1:
                    # A one-colour cover: the floor is not more of it. Its white (a logo, a
                    # title) as a dim white when it has some; otherwise the floor is off.
                    px_ = field["pixels"]
                    white = sum(1 for _x, _y, _h, s_, v in px_ if s_ < 0.15 and v > 0.7) / max(len(px_), 1)
                    if white < FLOOR_WHITE_SHARE:
                        if light_id not in self.darkened:
                            try:
                                await self.plugs.set_light_on(plug_session, light_id, False)
                                self.darkened.add(light_id)
                                self._keep_dark()
                                LOG.info("Table light: %s off (a one-colour cover)", light_id)
                            except Exception as exc:
                                LOG.info("Table light: %s not turned off: %s", light_id, exc)
                        continue
                    c = {"hue": 0, "sat": 0}
                    extra_level = extra_level * FLOOR_WHITE_LEVEL
                    neutral = True  # (kept white below)
                front = map_colour(field["pixels"], palette, 0.0, 1.0001, 0.0, 1.0001, narrow=True)
                other = floor_colour(bottom, front, palette)
                if neutral:
                    pass
                elif other:
                    c = other
                elif field and field.get("pixels"):
                    whole = map_colour(field["pixels"], palette, 0.0, 1.0001, 0.0, 1.0001, narrow=True)
                    if not whole.get("empty") and whole["sat"] > 0:
                        c = {"hue": whole["hue"], "sat": max(whole["sat"], 70)}
            # Each light at its "level" of full brightness (table front full, Footwell lower).
            try:
                if light_id in self.darkened:
                    await self.plugs.set_light_on(plug_session, light_id, True)
                    self.darkened.discard(light_id)
                    self._keep_dark()
                done = await self.plugs.set_colour(plug_session, light_id, led_hue(c["hue"]), c["sat"],
                                                   round(100 * extra_level * (NEUTRAL_LEVEL if c["sat"] == 0 else 1)))
                LOG.info("Table light: %s %s", self.plugs.lights.get(light_id, {}).get("name", light_id),
                         f"h{led_hue(c['hue'])} s{c['sat']}" if done else "off, not set")
            except Exception as exc:
                LOG.info("Table light: %s colour not set: %s", light_id, exc)
        try:
            if await self.plugs.apply_segments(plug_session, light, self._rule(light, table.album_scene, states, "Album")):
                self.active = True
                self.applied = cover
                LOG.info(
                    "Table light: album glow, %d colours across the strip; cover colours %s",
                    len({(st_[0], st_[1]) for st_ in states}),
                    ", ".join(f"h{c['hue']} s{c['sat']} {round(c['weight'] * 100)}%" for c in sorted(palette, key=lambda c: c["x"])),
                )
        except Exception as exc:
            LOG.warning("Table light: album colours failed: %s", exc)


# Direct plug readings --------------------------------------------------------

POWER_CACHE_SECONDS = 2  # one device read serves every action polling it at the same time
TUYA_CLOUD_SECONDS = 90  # Tuya cloud sensors: each call counts against the project quota
SENSOR_CACHE_SECONDS = 5  # hub sensors report every ~16 s, so a short cache loses nothing
MOTION_LOG_SECONDS = 20  # how often a motion sensor's trigger log is read (at once when it changes)
POWER_RESCAN_SECONDS = 600  # how often to look for plugs again
ENERGY_TODAY_SECONDS = 60  # Tapo's daily kWh changes slowly
NO_READINGS = {"watts": None, "volts": None, "amps": None, "kwh": None}


def _sha256(*parts: bytes) -> bytes:
    return hashlib.sha256(b"".join(parts)).digest()


def _pad(data: bytes) -> bytes:
    padder = sym_padding.PKCS7(128).padder()
    return padder.update(data) + padder.finalize()


def _unpad(data: bytes) -> bytes:
    unpadder = sym_padding.PKCS7(128).unpadder()
    return unpadder.update(data) + unpadder.finalize()


def _number(value, divisor):
    return value / divisor if isinstance(value, (int, float)) and not isinstance(value, bool) else None


class PlugError(Exception):
    pass


class TapoPlug:
    """A Tapo device spoken to over KLAP, its local protocol, with the Tapo account login."""

    def __init__(self, host: str, auth_hash: bytes) -> None:
        self.host = host
        self.auth = auth_hash
        self.key = None
        self.lock = asyncio.Lock()
        self.today = (float("-inf"), None)  # (time read, kWh today)

    async def _post(self, session, path, body, cookie=None):
        headers = {"Content-Type": "application/octet-stream"}
        if cookie:
            headers["Cookie"] = cookie
        async with session.post(f"http://{self.host}{path}", data=body, headers=headers) as response:
            return response.status, await response.read(), response.headers.getall("Set-Cookie", [])

    async def _handshake(self, session) -> None:
        local = os.urandom(16)
        status, body, cookies = await self._post(session, "/app/handshake1", local)
        if status != 200 or len(body) != 48:
            raise PlugError("not a Tapo device")
        cookie = None
        for header in cookies:
            match = re.search(r"TP_SESSIONID=[^;]+", header)
            if match:
                cookie = match.group(0)
        remote, server_hash = body[:16], body[16:]
        if _sha256(local, remote, self.auth) != server_hash:
            raise PlugError("the Tapo login does not match this device")
        status, _, _ = await self._post(session, "/app/handshake2", _sha256(remote, local, self.auth), cookie)
        if status != 200:
            raise PlugError(f"Tapo handshake failed ({status})")
        iv = _sha256(b"iv", local, remote, self.auth)
        self.cookie = cookie
        self.key = _sha256(b"lsk", local, remote, self.auth)[:16]
        self.iv = iv[:12]
        self.seq = struct.unpack(">i", iv[-4:])[0]
        self.sig = _sha256(b"ldk", local, remote, self.auth)[:28]
        self.session_at = time.monotonic()

    async def call(self, session, method: str, params: dict | None = None) -> dict:
        async with self.lock:
            for attempt in (0, 1):
                if self.key is None or time.monotonic() - self.session_at > 12 * 3600:
                    await self._handshake(session)
                self.seq = (self.seq + 1 + 2**31) % 2**32 - 2**31  # signed 32-bit, wraps
                seq = struct.pack(">i", self.seq)
                cipher = Cipher(algorithms.AES(self.key), modes.CBC(self.iv + seq))
                encryptor = cipher.encryptor()
                body = encryptor.update(_pad(json.dumps({"method": method, **({"params": params} if params else {})}).encode())) + encryptor.finalize()
                status, reply, _ = await self._post(
                    session, f"/app/request?seq={self.seq}", _sha256(self.sig, seq, body) + body, self.cookie
                )
                if status != 200:
                    self.key = None  # session expired: log in again once
                    if attempt == 0:
                        continue
                    raise PlugError(f"Tapo request failed ({status})")
                decryptor = cipher.decryptor()
                data = json.loads(_unpad(decryptor.update(reply[32:]) + decryptor.finalize()))
                if data.get("error_code", 0) != 0:
                    raise PlugError(f"Tapo {method}: error {data.get('error_code')}")
                return data.get("result") or {}
        raise PlugError("Tapo request failed")

    async def children(self, session) -> list:
        """A hub's paired devices (get_child_device_list, a page of 10 at a time)."""
        found = []
        while True:
            page = await self.call(session, "get_child_device_list", {"start_index": len(found)})
            batch = page.get("child_device_list") or []
            found += batch
            if not batch or len(found) >= int(page.get("sum", len(found))):
                return found

    async def read(self, session) -> dict:
        try:
            meter = await self.call(session, "get_emeter_data")
            readings = {
                "watts": _number(meter.get("power_mw"), 1000),
                "volts": _number(meter.get("voltage_mv"), 1000),
                "amps": _number(meter.get("current_ma"), 1000),
            }
        except PlugError:
            # Older firmware: power only.
            usage = await self.call(session, "get_energy_usage")
            readings = {"watts": _number(usage.get("current_power"), 1000), "volts": None, "amps": None}
        read_at, kwh = self.today
        if time.monotonic() - read_at > ENERGY_TODAY_SECONDS:
            try:
                usage = await self.call(session, "get_energy_usage")
                kwh = _number(usage.get("today_energy"), 1000)
            except PlugError:
                kwh = None
            self.today = (time.monotonic(), kwh)
        try:
            on = (await self.call(session, "get_device_info")).get("device_on")
        except PlugError:
            on = None
        return {**readings, "kwh": kwh, "on": on if isinstance(on, bool) else None}


class TuyaPlug:
    """A Tuya plug read over the local protocol (3.1 or 3.3) with its key from TuyaLan's config."""

    def __init__(self, conf: dict) -> None:
        self.dev_id = conf["id"]
        self.key = str(conf["key"]).encode()
        self.name = conf.get("name") or self.dev_id
        self.version = str(conf.get("version") or "3.3")
        self.ip = conf.get("ip")
        self.lock = asyncio.Lock()  # most Tuya plugs take few connections at a time
        outlets = conf.get("outletCount") if conf.get("type") == "MultiOutlet" else None
        self.power_dps = (
            [str(i) for i in range(1, int(outlets) + 1)] if outlets else [str(conf.get("dpPower") or 1)]
        )
        self.configured = (
            (conf.get("wattsId"), conf.get("wattsDivisor") or 10),
            (conf.get("voltsId"), conf.get("voltsDivisor") or 10),
            (conf.get("ampsId"), conf.get("ampsDivisor") or 1000),
        )

    def _frame(self, command: int = 10, seq: int = 1) -> bytes:
        """10: DP query. 18: UPDATEDPS, which makes the plug measure power again and push it;
        without it the plug answers DP queries with values it measured a while ago."""
        if command == 18:
            body = {"dpId": [18, 19, 20]}
        else:
            body = {"gwId": self.dev_id, "devId": self.dev_id, "uid": self.dev_id, "t": str(int(time.time())), "dps": {}}
        payload = json.dumps(body, separators=(",", ":")).encode()
        if self.version == "3.3":
            encryptor = Cipher(algorithms.AES(self.key), modes.ECB()).encryptor()
            payload = encryptor.update(_pad(payload)) + encryptor.finalize()
        head = struct.pack(">IIII", 0x000055AA, seq, command, len(payload) + 8)
        crc = zlib.crc32(head + payload) & 0xFFFFFFFF
        return head + payload + struct.pack(">II", crc, 0x0000AA55)

    def _decode(self, payload: bytes):
        if payload[:3] in (b"3.1", b"3.3"):
            payload = payload[15:]
        if not payload.startswith(b"{"):
            decryptor = Cipher(algorithms.AES(self.key), modes.ECB()).decryptor()
            try:
                payload = _unpad(decryptor.update(payload) + decryptor.finalize())
            except ValueError:
                return None  # wrong key
        try:
            return json.loads(payload)
        except ValueError:
            return None

    async def dps(self, host=None, refresh: bool = False) -> dict:
        """The device's data points, or PlugError. host: try this address instead of the known one.
        refresh: ask the plug to measure power again first (3.3 only)."""
        if self.version not in ("3.1", "3.3"):
            raise PlugError(f"Tuya protocol {self.version} is not supported")
        host = host or self.ip
        if not host:
            raise PlugError("Tuya plug not found on the network")
        async with self.lock:
            reader, writer = await asyncio.wait_for(asyncio.open_connection(host, 6668), 3)
            try:
                pushed = {}  # fresh values the plug pushes (command 8) after UPDATEDPS
                if refresh and self.version == "3.3":
                    writer.write(self._frame(18, 1))
                    await writer.drain()
                    await asyncio.sleep(0.4)  # measured: the push comes ~0.3 s later
                writer.write(self._frame(10, 2))
                await writer.drain()
                data = b""
                while True:
                    chunk = await asyncio.wait_for(reader.read(4096), 3)
                    if not chunk:
                        raise PlugError("Tuya plug closed the connection")
                    data += chunk
                    while len(data) >= 24:
                        start = data.find(b"\x00\x00\x55\xaa")
                        if start < 0:
                            data = b""
                            break
                        _, command, length = struct.unpack(">III", data[start + 4 : start + 16])
                        end = start + 16 + length
                        if end > len(data):
                            break
                        body = data[start + 20 : end - 8]  # after the return code, before CRC and suffix
                        data = data[end:]
                        if not body:
                            continue  # an empty acknowledgement
                        decoded = self._decode(body)
                        if isinstance(decoded, dict) and isinstance(decoded.get("dps"), dict):
                            if command == 10:
                                return {**decoded["dps"], **pushed}
                            pushed.update(decoded["dps"])
                            continue
                        if decoded is None:
                            raise PlugError("Tuya plug did not accept the key")
            finally:
                writer.close()

    def readings(self, dps: dict) -> dict:
        if any(dp in dps for dp in ("18", "19", "20")):
            # Standard Tuya power DPs: current mA, power W x10, voltage V x10.
            return {
                "watts": _number(dps.get("19"), 10),
                "volts": _number(dps.get("20"), 10),
                "amps": _number(dps.get("18"), 1000),
                "kwh": None,
            }
        (w, wd), (v, vd), (a, ad) = self.configured
        return {
            "watts": _number(dps.get(str(w)), wd) if w else None,
            "volts": _number(dps.get(str(v)), vd) if v else None,
            "amps": _number(dps.get(str(a)), ad) if a else None,
            "kwh": None,
        }

    def is_on(self, dps: dict):
        """On when its power DP is on (a strip: any outlet). None when the plug does not say."""
        states = [dps.get(dp) for dp in self.power_dps]
        states = [s for s in states if isinstance(s, bool)]
        return any(states) if states else None

    async def read(self, _session) -> dict:
        try:
            dps = await self.dps(refresh=True)
        except Exception:
            dps = await self.dps()  # a plug that does not take UPDATEDPS: values as they are
        return {**self.readings(dps), "on": self.is_on(dps)}


def _wiz_request(host: str, method: str) -> dict:
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sock:
        sock.settimeout(2)
        sock.sendto(json.dumps({"method": method, "params": {}}).encode(), (host, 38899))
        data, _ = sock.recvfrom(4096)
    return json.loads(data).get("result") or {}


class WizSocket:
    """A WiZ smart socket: power over its local UDP API (watts only)."""

    def __init__(self, host: str) -> None:
        self.host = host

    async def call(self, method: str) -> dict:
        try:
            return await asyncio.get_running_loop().run_in_executor(None, _wiz_request, self.host, method)
        except OSError as exc:
            raise PlugError(f"WiZ socket did not answer: {exc}") from exc

    async def read(self, _session) -> dict:
        result = await self.call("getPower")
        try:
            state = (await self.call("getPilot")).get("state")
        except PlugError:
            state = None
        return {
            **NO_READINGS,
            "watts": _number(result.get("power"), 1000),
            "on": state if isinstance(state, bool) else None,
        }


class HapPlug:
    """A Homebridge accessory with Eve power characteristics, on a bridge on this Mac."""

    def __init__(self, hap, port: int, aid: int) -> None:
        self.hap, self.port, self.aid = hap, port, aid

    async def read(self, session) -> dict:
        try:
            data = await self.hap.accessories(session, "127.0.0.1", self.port)
        except web.HTTPException as exc:
            raise PlugError(exc.text) from exc
        on = None
        for accessory in data.get("accessories", []):
            if accessory.get("aid") == self.aid:
                for service in accessory.get("services", []):
                    for c in service.get("characteristics", []):
                        if str(c.get("type", "")).upper() in ("25", "00000025-0000-1000-8000-0026BB765291"):
                            on = bool(c.get("value")) if c.get("value") is not None else None
        return {**power_of(data, self.aid), "on": on}


def local_subnet() -> str:
    """This Mac's /24, from the address it would use to reach the LAN."""
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sock:
        sock.connect(("10.255.255.255", 1))  # no packet is sent
        address = sock.getsockname()[0]
    return str(ipaddress.ip_network(f"{address}/24", strict=False))


async def open_hosts(hosts, port: int) -> list:
    """The hosts that accept a TCP connection on port, tried a few dozen at a time."""
    gate = asyncio.Semaphore(48)  # launchd's default limit is 256 open files

    async def probe(host):
        async with gate:
            try:
                _, writer = await asyncio.wait_for(asyncio.open_connection(host, port), 0.8)
                writer.close()
                return host
            except (OSError, asyncio.TimeoutError):
                return None

    return [h for h in await asyncio.gather(*(probe(h) for h in hosts)) if h]


TUYA_ENDPOINTS = {
    "in": "https://openapi.tuyain.com",
    "us": "https://openapi.tuyaus.com",
    "us-e": "https://openapi-ueaz.tuyaus.com",
    "eu": "https://openapi.tuyaeu.com",
    "eu-w": "https://openapi-weaz.tuyaeu.com",
    "cn": "https://openapi.tuyacn.com",
    "sg": "https://openapi-sg.iotbing.com",
}


class TuyaCloud:
    """The Tuya cloud API of a cloud project (the access id and secret of the Homebridge Tuya
    plugins), for battery sensors, which sleep and so cannot be asked over the LAN."""

    def __init__(self, access_id: str, secret: str, endpoint: str) -> None:
        self.access_id = access_id
        self.secret = secret
        self.endpoint = endpoint.rstrip("/")
        self.token = None
        self.token_until = 0.0

    async def _request(self, session, path: str, token: str = "") -> dict:
        now = str(int(time.time() * 1000))
        nonce = os.urandom(8).hex()
        string_to_sign = f"GET\n{hashlib.sha256(b'').hexdigest()}\n\n{path}"
        sign = hmac.new(
            self.secret.encode(), (self.access_id + token + now + nonce + string_to_sign).encode(), hashlib.sha256
        ).hexdigest().upper()
        headers = {"client_id": self.access_id, "sign": sign, "t": now, "sign_method": "HMAC-SHA256", "nonce": nonce}
        if token:
            headers["access_token"] = token
        async with session.get(self.endpoint + path, headers=headers) as response:
            data = await response.json(content_type=None)
        if not data.get("success"):
            raise PlugError(f"Tuya cloud: {data.get('msg') or data.get('code')}")
        return data.get("result") or {}

    async def _token(self, session) -> str:
        if self.token is None or time.time() > self.token_until:
            result = await self._request(session, "/v1.0/token?grant_type=1")
            self.token = result["access_token"]
            self.token_until = time.time() + int(result.get("expire_time", 7200)) - 120
        return self.token

    async def devices(self, session) -> list:
        """Every device of the project's linked app accounts, with its status codes."""
        found, last = [], ""
        for _ in range(20):
            path = "/v1.0/iot-01/associated-users/devices?size=100" + (f"&last_row_key={last}" if last else "")
            try:
                result = await self._request(session, path, await self._token(session))
            except PlugError:
                self.token = None  # an expired token is the usual cause: log in again next time
                raise
            found += result.get("devices") or []
            last = result.get("last_row_key") or ""
            if not result.get("has_more") or not last:
                break
        return found


def tuya_sensor(device: dict, source: str):
    """A /sensors entry for a Tuya cloud device that is a door sensor or a temperature /
    humidity sensor, else None."""
    status = {item.get("code"): item.get("value") for item in device.get("status") or []}

    def number(*codes, scale=1):
        for code in codes:
            value = status.get(code)
            if isinstance(value, (int, float)) and not isinstance(value, bool):
                return value / scale
        return None

    common = {
        "id": f"tuya:{device.get('id')}",
        "name": (device.get("name") or "").strip() or "Tuya sensor",
        "model": device.get("product_name") or device.get("category"),
        "hub": source,
        "online": bool(device.get("online")),
        "unit": "celsius",
        "lowBattery": status.get("battery_state") == "low" or (number("battery_percentage") or 100) <= 15,
    }
    if "doorcontact_state" in status:
        opened = status["doorcontact_state"]
        return {**common, "kind": "contact", "temp": None, "humidity": None, "open": opened is True or str(opened).lower() == "true"}
    temp = number("va_temperature", "temp_current", scale=10)
    if temp is not None:
        return {**common, "kind": "climate", "temp": temp, "humidity": number("va_humidity", "humidity_value"), "open": None}
    return None


class PowerDevices:
    """The plugs the helper can read, found from Homebridge's config and the network."""

    def __init__(self, args, hap: HapReader) -> None:
        self.args = args
        self.hap = hap
        self.devices = {}  # id -> {"name", "kind", "model", "plug"}
        self.cache = {}  # id -> (time read, readings)
        self.scanned_at = None
        self.scan_lock = asyncio.Lock()
        self.hubs = {}  # id -> {"name", "plug"}: Tapo hubs, whose paired sensors /sensors reads
        self.sensor_cache = (float("-inf"), None)  # (time read, answer)
        self.sensor_lock = asyncio.Lock()
        self.hub_children = {}  # hub id -> its last good child list
        self.tuya_cloud_cache = (float("-inf"), [])  # (time read, sensors)
        self.motion_seen = {}  # sensor id -> when motion was last seen (epoch seconds)
        self.motion_log_read = {}  # sensor id -> (monotonic time its trigger log was read, detected then)
        self.motion_log_broken = set()  # sensors whose hub does not answer get_trigger_logs
        self.lights = {}  # id -> {"name", "model", "plug"}: Tapo bulbs and light strips
        self.looks_file = Path(args.lgtv_key_dir).expanduser() / "light-looks.json"

    def _config(self) -> dict:
        try:
            return json.loads(Path(self.args.homebridge_config).expanduser().read_text())
        except (OSError, ValueError) as exc:
            LOG.warning("Cannot read %s for plugs: %s", self.args.homebridge_config, exc)
            return {}

    @staticmethod
    def _platforms(config: dict, *names):
        return [p for p in config.get("platforms", []) if p.get("platform") in names]

    def _tapo_login(self, config: dict):
        user, password = os.environ.get("TAPO_USERNAME"), os.environ.get("TAPO_PASSWORD")
        if user and password:
            return user, password
        for platform in self._platforms(config, "TapoP100", "HomebridgeTPLinkTapo"):
            user = platform.get("username") or platform.get("email")
            if user and platform.get("password"):
                return user, platform["password"]
        return None

    async def scan(self, session) -> None:
        async with self.scan_lock:
            config = self._config()
            found = {}
            subnet = self.args.power_subnet or local_subnet()
            hosts = [str(ip) for ip in ipaddress.ip_network(subnet, strict=False).hosts()]

            # Tapo: any host that answers the KLAP handshake with the account login.
            login = self._tapo_login(config)
            if login:
                auth = _sha256(hashlib.sha1(login[0].encode()).digest(), hashlib.sha1(login[1].encode()).digest())
                known = {d["plug"].host: d["plug"] for d in self.devices.values() if isinstance(d["plug"], TapoPlug)}
                known.update({h["plug"].host: h["plug"] for h in self.hubs.values()})
                known.update({light["plug"].host: light["plug"] for light in self.lights.values()})
                hubs = {}
                lights = {}

                async def try_tapo(host):
                    plug = known.get(host) or TapoPlug(host, auth)
                    try:
                        info = await plug.call(session, "get_device_info")
                    except Exception:
                        return None
                    try:
                        name = base64.b64decode(info.get("nickname", "")).decode()
                    except ValueError:
                        name = info.get("nickname") or ""
                    mac = re.sub(r"[^0-9a-f]", "", str(info.get("mac", host)).lower())
                    if "HUB" in str(info.get("type", "")).upper():
                        hubs[f"tapo:{mac}"] = {"name": name or f"Tapo {info.get('model')}", "plug": plug}
                        return None
                    if "BULB" in str(info.get("type", "")).upper():
                        lights[f"tapo:{mac}"] = {"name": name or f"Tapo {info.get('model')}", "model": info.get("model"), "plug": plug}
                        return None
                    try:
                        await plug.call(session, "get_energy_usage")  # only plugs that measure power
                    except Exception:
                        return None
                    return f"tapo:{mac}", {"name": name or f"Tapo {info.get('model')}", "kind": "Tapo", "model": info.get("model"), "plug": plug}

                for result in await asyncio.gather(*(try_tapo(h) for h in await open_hosts(hosts, 80))):
                    if result:
                        found[result[0]] = result[1]
                # A plug that missed this scan (busy, Wi-Fi blip) stays listed; reads report it.
                for key, device in self.devices.items():
                    if device["kind"] == "Tapo" and key not in found:
                        found[key] = device
                # Same for a hub (its sensors are read through it).
                for key, hub in self.hubs.items():
                    hubs.setdefault(key, hub)
                self.hubs = hubs
                if hubs:
                    LOG.info("Tapo hubs: %s", ", ".join(h["name"] for h in hubs.values()))
                for key, light in self.lights.items():
                    lights.setdefault(key, light)
                self.lights = lights
                if lights:
                    LOG.info("Tapo lights: %s", ", ".join(f"{l['name']} ({l['model']})" for l in lights.values()))
            else:
                LOG.info("No Tapo login (Tapo platform in config.json or $TAPO_USERNAME/$TAPO_PASSWORD): Tapo plugs skipped")

            # Tuya: TuyaLan devices with power DPs; an address that is not configured is found by
            # asking each host with the Tuya port open, since only the right key gets an answer.
            tuya = []
            for platform in self._platforms(config, "TuyaLan"):
                for conf in platform.get("devices", []):
                    if conf.get("id") and conf.get("key") and (conf.get("wattsId") or conf.get("voltsId") or conf.get("ampsId")):
                        old = self.devices.get(f"tuya:{conf['id']}")
                        plug = TuyaPlug(conf)
                        plug.ip = plug.ip or (old["plug"].ip if old else None)
                        tuya.append(plug)
            if tuya:
                missing = [p for p in tuya if not p.ip]
                if missing:
                    for host in await open_hosts(hosts, 6668):
                        for plug in [p for p in missing if not p.ip]:
                            try:
                                await plug.dps(host)
                                plug.ip = host
                            except Exception:
                                pass
                for plug in tuya:
                    found[f"tuya:{plug.dev_id}"] = {"name": plug.name, "kind": "Tuya", "model": plug.version, "plug": plug}

            # WiZ: the configured hosts that are sockets.
            for platform in self._platforms(config, "WizSmarthome"):
                for conf in platform.get("devices", []):
                    host = conf.get("host")
                    if not host:
                        continue
                    wiz = WizSocket(host)
                    try:
                        system = await wiz.call("getSystemConfig")
                    except PlugError:
                        continue
                    if "SOCKET" in str(system.get("moduleName", "")).upper():
                        mac = str(system.get("mac", host)).lower()
                        found[f"wiz:{mac}"] = {"name": conf.get("name") or f"WiZ socket {mac[-4:]}", "kind": "WiZ", "model": system.get("moduleName"), "plug": wiz}

            # Homebridge accessories with Eve power characteristics, on the bridges in config.json.
            ports = {config.get("bridge", {}).get("port")}
            for section in ("platforms", "accessories"):
                for entry in config.get(section, []):
                    ports.add((entry.get("_bridge") or {}).get("port"))
            for port in sorted(p for p in ports if isinstance(p, int)):
                try:
                    data = await self.hap.accessories(session, "127.0.0.1", port)
                except Exception:
                    continue
                for accessory in data.get("accessories", []):
                    readings = power_of(data, accessory.get("aid"))
                    if all(value is None for value in readings.values()):
                        continue
                    name = next(
                        (
                            c.get("value")
                            for s in accessory.get("services", [])
                            for c in s.get("characteristics", [])
                            if str(c.get("type", "")).upper() in ("23", "00000023-0000-1000-8000-0026BB765291")
                        ),
                        f"Accessory {accessory.get('aid')}",
                    )
                    found[f"hap:{port}:{accessory.get('aid')}"] = {"name": name, "kind": "Homebridge", "model": None, "plug": HapPlug(self.hap, port, accessory.get("aid"))}

            self.devices = found
            self.scanned_at = time.time()
            LOG.info("Plugs found: %s", ", ".join(f"{d['name']} ({d['kind']})" for d in found.values()) or "none")

    async def scan_loop(self, session) -> None:
        while True:
            try:
                await self.scan(session)
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                LOG.warning("Plug scan failed: %s", exc)
            await asyncio.sleep(POWER_RESCAN_SECONDS)

    # Lights ----------------------------------------------------------------

    # What makes a light's look, as get_device_info reports it.
    LOOK_KEYS = ("brightness", "hue", "saturation", "color_temp", "lighting_effect", "segment_effect", "dynamic_light_effect_enable", "dynamic_light_effect_id")

    def _looks(self) -> dict:
        try:
            return json.loads(self.looks_file.read_text())
        except (OSError, ValueError):
            return {}

    def light_listing(self) -> dict:
        looks = self._looks()
        return {
            "lights": [
                {"id": key, "name": light["name"], "model": light["model"]}
                for key, light in sorted(self.lights.items(), key=lambda item: item[1]["name"].lower())
            ],
            "looks": {key: sorted(looks.get(key, {})) for key in self.lights},
        }

    def _light(self, light_id: str):
        light = self.lights.get(light_id)
        if light is None:
            raise KeyError(light_id)
        return light

    async def light_is_on(self, session, light_id: str) -> bool:
        """Whether the light is on now (KeyError: no such light)."""
        info = await self._light(light_id)["plug"].call(session, "get_device_info")
        return bool(info.get("device_on"))

    async def snapshot(self, session, light_id: str):
        """The light's look now (None when it is off), as a saved look holds it."""
        light = self._light(light_id)
        info = await light["plug"].call(session, "get_device_info")
        if not info.get("device_on"):
            return None
        saved = {key: info[key] for key in self.LOOK_KEYS if key in info}
        for key, method in (("segment_effect", "get_segment_effect_rule"), ("lighting_effect", "get_lighting_effect")):
            try:
                rule = await light["plug"].call(session, method)
                if rule:
                    saved[key] = rule
            except Exception:
                pass
        return saved

    def light_named(self, name: str):
        """A light's id by its name (case ignored), or None."""
        return next((key for key, light in self.lights.items() if light["name"].lower() == name.lower()), None)

    async def set_light_on(self, session, light_id: str, on: bool) -> None:
        """Turns a light on or off (its look kept)."""
        await self._light(light_id)["plug"].call(session, "set_device_info", {"device_on": bool(on)})

    async def set_colour(self, session, light_id: str, hue: int, sat: int, brightness: int = None) -> bool:
        """One colour on a light that is on (its brightness kept unless given; an effect turned off)."""
        plug = self._light(light_id)["plug"]
        info = await plug.call(session, "get_device_info")
        if not info.get("device_on"):
            return False
        if (info.get("lighting_effect") or {}).get("enable"):
            try:
                await plug.call(session, "set_lighting_effect", {**info["lighting_effect"], "enable": 0})
            except Exception:
                pass
        params = {"hue": hue, "saturation": sat, "color_temp": 0}
        if brightness is not None:
            params["brightness"] = max(1, min(100, int(brightness)))
        if info.get("dynamic_light_effect_enable"):
            params["dynamic_light_effect_enable"] = False
        await plug.call(session, "set_device_info", params)
        return True

    async def apply_saved(self, session, light_id: str, saved: dict, what_for: str = "") -> bool:
        """Puts back a look from snapshot(); only when the light is on."""
        light = self._light(light_id)
        info = await light["plug"].call(session, "get_device_info")
        if not info.get("device_on"):
            return False
        await self._apply(session, light, info, saved, what_for or "its earlier look")
        return True

    async def learn_look(self, session, light_id: str, look: str) -> dict:
        """Saves the light's current look (it must be on) under that name."""
        light = self._light(light_id)
        info = await light["plug"].call(session, "get_device_info")
        if not info.get("device_on"):
            raise PlugError("the light is off: turn it on with the look first")
        saved = {key: info[key] for key in self.LOOK_KEYS if key in info}
        # Light strips: the full effect definitions (get_device_info gives only their names):
        # a segment effect (colours per segment, e.g. the Tapo app's moods) or a lighting effect.
        for key, method in (("segment_effect", "get_segment_effect_rule"), ("lighting_effect", "get_lighting_effect")):
            try:
                rule = await light["plug"].call(session, method)
                if rule:
                    saved[key] = rule
            except Exception:
                pass  # not a strip, or no such effect on this model
        looks = self._looks()
        looks.setdefault(light_id, {})[look] = saved
        self.looks_file.parent.mkdir(parents=True, exist_ok=True)
        self.looks_file.write_text(json.dumps(looks, indent=2))
        LOG.info("Light %s: look %s saved (%s)", light["name"], look, self._describe(saved))
        return saved

    @staticmethod
    def _describe(look: dict) -> str:
        for key, kind in (("segment_effect", "segment effect"), ("lighting_effect", "effect")):
            effect = look.get(key) or {}
            if effect.get("enable"):
                return f"{kind} {effect.get('name') or effect.get('id')}"
        return f"colour h{look.get('hue')} s{look.get('saturation')} b{look.get('brightness')} ct{look.get('color_temp')}"

    def look_brightness(self, light_id: str, look: str) -> int:
        """A saved look's brightness (100 when unknown)."""
        saved = self._looks().get(light_id, {}).get(look) or {}
        for value in ((saved.get("segment_effect") or {}).get("brightness"), saved.get("brightness")):
            if isinstance(value, (int, float)) and value > 0:
                return int(value)
        return 100

    def segment_template(self, light_id: str, look: str) -> dict:
        """A saved segment effect to build on (the look's own, else any saved for the light)."""
        looks = self._looks().get(light_id, {})
        for saved in [looks.get(look) or {}] + list(looks.values()):
            rule = saved.get("segment_effect") or {}
            if rule.get("segments") is not None:
                return rule
        return {}

    async def apply_segments(self, session, light_id: str, rule: dict) -> bool:
        """Sets colours per segment (a segment effect rule); only when the light is on."""
        plug = self._light(light_id)["plug"]
        info = await plug.call(session, "get_device_info")
        if not info.get("device_on"):
            return False
        await plug.call(session, "apply_segment_effect_rule", {**rule, "enable": 1})
        return True

    async def apply_look(self, session, light_id: str, look: str) -> bool:
        """Sets a saved look; only when the light is on (False: it is off, nothing done)."""
        light = self._light(light_id)
        saved = self._looks().get(light_id, {}).get(look)
        if saved is None:
            raise KeyError(look)
        info = await light["plug"].call(session, "get_device_info")
        if not info.get("device_on"):
            LOG.info("Light %s: off, look %s not set", light["name"], look)
            return False
        await self._apply(session, light, info, saved, f"look {look}")
        return True

    async def _apply(self, session, light, info, saved: dict, what_for: str) -> None:
        plug = light["plug"]
        segments = saved.get("segment_effect") or {}
        effect = saved.get("lighting_effect") or {}
        if segments.get("enable"):
            # apply_segment_effect_rule, with the rule as flat params (the L930 accepts other
            # setters too, but ignores them).
            await plug.call(session, "apply_segment_effect_rule", {**segments, "enable": 1})
            what = f"segment effect {segments.get('name') or segments.get('id')}"
        elif effect.get("enable"):
            try:
                await plug.call(session, "set_lighting_effect", {**effect, "enable": 1})
            except PlugError:
                await plug.call(session, "set_device_info", {"lighting_effect": {**effect, "enable": 1}})
            what = f"effect {effect.get('name') or effect.get('id')}"
        else:
            if (info.get("lighting_effect") or {}).get("enable"):
                try:
                    await plug.call(session, "set_lighting_effect", {**info["lighting_effect"], "enable": 0})
                except Exception as exc:
                    LOG.info("Light %s: effect not turned off: %s", light["name"], exc)
            params = {key: saved[key] for key in ("brightness", "hue", "saturation", "color_temp") if key in saved}
            if saved.get("dynamic_light_effect_enable"):
                params.update(dynamic_light_effect_enable=True, dynamic_light_effect_id=saved.get("dynamic_light_effect_id"))
            await plug.call(session, "set_device_info", params)
            what = "colour"
        LOG.info("Light %s: %s set (%s)", light["name"], what_for, what)

    def listing(self) -> dict:
        return {
            "devices": [
                {"id": key, "name": d["name"], "kind": d["kind"], "model": d["model"]}
                for key, d in sorted(self.devices.items(), key=lambda item: (item[1]["kind"], item[1]["name"].lower()))
            ],
            "scannedAt": self.scanned_at,
        }

    async def read(self, session, device_id: str, fresh: bool = False) -> dict:
        """fresh: read the plug now (a press on the action), not from the 2 s cache."""
        device = self.devices.get(device_id)
        if device is None:
            raise PlugError("Plug not found by the helper" if self.scanned_at else "Helper still looking for plugs")
        cached = self.cache.get(device_id)
        if cached and not fresh and time.monotonic() - cached[0] < POWER_CACHE_SECONDS:
            return cached[1]
        readings = {"name": device["name"], **await device["plug"].read(session)}
        self.cache[device_id] = (time.monotonic(), readings)
        return readings


    def _tuya_clouds(self) -> list:
        """(source name, TuyaCloud) for each Tuya cloud project in Homebridge's config."""
        clouds, seen = [], set()
        for platform in self._platforms(self._config(), "TuyaDoorCloud", "TuyaPlatform"):
            o = platform.get("options") or {}
            access_id = o.get("access_id") or o.get("accessId")
            secret = o.get("secret_id") or o.get("accessKey")
            endpoint = o.get("endpoint") or TUYA_ENDPOINTS.get(str(o.get("cloudCode", "")).lower())
            if access_id and secret and endpoint and access_id not in seen:
                seen.add(access_id)
                clouds.append((access_id, TuyaCloud(access_id, secret, endpoint)))
        return clouds

    async def _tuya_sensors(self, session, fresh: bool) -> list:
        """Tuya cloud door / climate sensors. Asked at most every TUYA_CLOUD_SECONDS (every
        call counts against the cloud project's quota); fresh asks again after 15 s."""
        read_at, cached = self.tuya_cloud_cache
        age = time.monotonic() - read_at
        if age < (15 if fresh else TUYA_CLOUD_SECONDS):
            return cached
        if not hasattr(self, "tuya_clouds"):
            self.tuya_clouds = {key: cloud for key, cloud in self._tuya_clouds()}
            if self.tuya_clouds:
                LOG.info("Tuya cloud projects for sensors: %d", len(self.tuya_clouds))
        found = {}
        for key, cloud in self.tuya_clouds.items():
            try:
                for device in await cloud.devices(session):
                    sensor = tuya_sensor(device, "Tuya cloud")
                    if sensor:
                        found.setdefault(sensor["id"], sensor)
            except Exception as exc:
                LOG.warning("Tuya cloud sensors: %s", exc)
                if cached:
                    self.tuya_cloud_cache = (time.monotonic() - TUYA_CLOUD_SECONDS + 15, cached)  # retry in 15 s
                    return cached
        sensors = list(found.values())
        self.tuya_cloud_cache = (time.monotonic(), sensors)
        return sensors

    async def _motion_log(self, session, plug, sensor_id: str, child: dict) -> None:
        """The last motion from the sensor's trigger log on the hub, so motion between two reads
        (the sensor reports "detected" only for a few seconds) still counts. Read every
        MOTION_LOG_SECONDS, and at once when "detected" changes."""
        if sensor_id in self.motion_log_broken:
            return
        detected = bool(child.get("detected"))
        read_at, was = self.motion_log_read.get(sensor_id, (float("-inf"), None))
        if was == detected and time.monotonic() - read_at < MOTION_LOG_SECONDS:
            return
        self.motion_log_read[sensor_id] = (time.monotonic(), detected)
        try:
            result = await plug.call(
                session,
                "control_child",
                {
                    "device_id": child.get("device_id"),
                    "requestData": {"method": "get_trigger_logs", "params": {"page_size": 5, "start_id": 0}},
                },
            )
        except PlugError as exc:
            if "error" in str(exc):  # the hub answered, but not this request
                LOG.info("Motion sensor trigger log not readable (%s): last motion from reads only", exc)
                self.motion_log_broken.add(sensor_id)
            return
        except Exception as exc:
            LOG.debug("Motion trigger log: %s", exc)
            return
        data = (result.get("responseData") or {}).get("result") or {}
        now = time.time()
        times = []
        for log in data.get("logs") or []:
            stamp = log.get("timestamp")
            if not isinstance(stamp, (int, float)) or isinstance(stamp, bool):
                continue
            if stamp > now + 120:  # local time rather than UTC
                stamp -= time.localtime().tm_gmtoff
            if stamp <= now + 120:
                times.append(min(stamp, now))
        if times:
            latest = max(times)
            if latest > self.motion_seen.get(sensor_id, 0):
                self.motion_seen[sensor_id] = latest

    async def sensors(self, session, fresh: bool = False) -> dict:
        """The temperature / humidity, door (contact) and motion sensors paired with the Tapo hubs
        (H100, H110...). One call per hub, kept for a few seconds for every action polling.
        A motion sensor's last motion comes from its trigger log on the hub (with a read that
        sees it detecting as a fallback)."""
        async with self.sensor_lock:
            read_at, answer = self.sensor_cache
            if answer is not None and not fresh and time.monotonic() - read_at < SENSOR_CACHE_SECONDS:
                return answer
            sensors, failed = [], 0
            for hub_id, hub in self.hubs.items():
                try:
                    children = await hub["plug"].children(session)
                    self.hub_children[hub_id] = children
                    stale = False
                except Exception as exc:
                    LOG.warning("Tapo hub %s: %s", hub["name"], exc)
                    children, stale = self.hub_children.get(hub_id, []), True
                    failed += 1
                for child in children:
                    category = str(child.get("category", ""))
                    if "temp-hmdt" in category:
                        kind = "climate"
                    elif "contact" in category:
                        kind = "contact"
                    elif "motion" in category:
                        kind = "motion"
                    else:
                        continue  # buttons, IR remotes...
                    try:
                        name = base64.b64decode(child.get("nickname", "")).decode()
                    except ValueError:
                        name = child.get("nickname") or ""
                    sensor_id = f"tapo:{child.get('device_id')}"
                    if kind == "motion" and child.get("detected") and not stale:
                        self.motion_seen[sensor_id] = time.time()
                    if kind == "motion" and not stale:
                        await self._motion_log(session, hub["plug"], sensor_id, child)
                    sensors.append(
                        {
                            "id": sensor_id,
                            "name": name or child.get("model") or "Sensor",
                            "kind": kind,
                            "model": child.get("model"),
                            "hub": hub["name"],
                            "online": child.get("status") == "online" and not stale,
                            "lowBattery": bool(child.get("at_low_battery")),
                            "temp": child.get("current_temp") if kind == "climate" else None,
                            "unit": child.get("temp_unit") or "celsius",
                            "humidity": child.get("current_humidity") if kind == "climate" else None,
                            "open": bool(child.get("open")) if kind == "contact" else None,
                            "motion": bool(child.get("detected")) if kind == "motion" else None,
                            "lastMotion": self.motion_seen.get(sensor_id) if kind == "motion" else None,
                        }
                    )
            sensors += await self._tuya_sensors(session, fresh)
            if self.hubs and failed == len(self.hubs) and not sensors:
                raise PlugError("Tapo hub unreachable")
            answer = {
                "sensors": sorted(sensors, key=lambda s: (s["kind"], s["name"].lower())),
                "hubs": len(self.hubs) + len(getattr(self, "tuya_clouds", {})),
                "scannedAt": self.scanned_at,
            }
            self.sensor_cache = (time.monotonic(), answer)
            return answer


# LG webOS TV status ----------------------------------------------------------
#
# A persistent connection to each LG TV in Homebridge's webostv platform (port 3001,
# the TV's self-signed certificate), with subscriptions, so changes arrive at once.
# Reads, plus input switching (POST /tv/input). What the network API gives on a C3 (checked live): power state, the
# foreground app (com.webos.app.hdmiN for an HDMI input), the TV's input names, and
# the picture settings. The picture mode is kept per dynamic range, so its name tells
# SDR / HDR / Dolby Vision, and "...game" means Game Optimizer (which ALLM switches to).
# Tone mapping gives HGIG. The signal format (resolution, refresh, chroma, bit depth)
# and ALLM itself are not readable without root.

TV_RECONNECT_SECONDS = 10
TV_IDLE_SECONDS = 30  # silence before checking that the TV is still there
TV_PAIR_SECONDS = 120  # how long the pairing prompt waits for Allow on the TV
TV_INPUTS_SECONDS = 10  # how often the input list is read again (a device turning on or off)
TV_OFF_STATES = {"Suspend", "Active Standby", "Power Off"}  # connected, but the TV is off

# The standard manifest open-source webOS clients pair with (LG's public test signature).
LGTV_MANIFEST = {
    "appVersion": "1.1",
    "manifestVersion": 1,
    "deviceName": "Stream Deck helper",
    "permissions": [
        "LAUNCH", "LAUNCH_WEBAPP", "APP_TO_APP", "CLOSE", "TEST_OPEN", "TEST_PROTECTED",
        "CONTROL_AUDIO", "CONTROL_DISPLAY", "CONTROL_INPUT_JOYSTICK", "CONTROL_INPUT_MEDIA_RECORDING",
        "CONTROL_INPUT_MEDIA_PLAYBACK", "CONTROL_INPUT_TV", "CONTROL_POWER", "CONTROL_TV_SCREEN",
        "READ_APP_STATUS", "READ_CURRENT_CHANNEL", "READ_INPUT_DEVICE_LIST", "READ_NETWORK_STATE",
        "READ_RUNNING_APPS", "READ_TV_CHANNEL_LIST", "WRITE_NOTIFICATION_TOAST", "READ_POWER_STATE",
        "READ_COUNTRY_INFO", "CONTROL_INPUT_TEXT", "CONTROL_MOUSE_AND_KEYBOARD", "READ_INSTALLED_APPS",
        "READ_SETTINGS", "READ_STORAGE_DEVICE_LIST",
    ],
    "signatures": [{
        "signature": (
            "eyJhbGdvcml0aG0iOiJSU0EtU0hBMjU2Iiwia2V5SWQiOiJ0ZXN0LXNpZ25pbmctY2VydCIsInNpZ25hdHVyZVZlcnNpb24iOjF9"
            ".hrVRgjCwXVvE2OOSpDZ58hR+59aFNwYDyjQgKk3auukd7pcegmE2CzPCa0bJ0ZsRAcKkCTJrWo5iDzNhMBWRyaMOv5zWSrthlf7G1"
            "28qvIlpMT0YNY+n/FaOHE73uLrS/g7swl3/qH/BGFG2Hu4RlL48eb3lLKqTt2xKHdCs6Cd4RMfJPYnzgvI4BNrFUKsjkcu+WD4OO2A2"
            "7Pq1n50cMchmcaXadJhGrOqH5YmHdOCj5NSHzJYrsW0HPlpuAx/ECMeIZYDh6RMqaFM2DXzdKX9NmmyqzJ3o/0lkk/N97gfVRLW5hA2"
            "9yeAwaCViZNCP8iC9aO0q9fQojoa7NQnAtw=="
        ),
        "signatureVersion": 1,
    }],
    "signed": {
        "appId": "com.lge.test",
        "created": "20140509",
        "localizedAppNames": {"": "LG Remote App"},
        "localizedVendorNames": {"": "LG Electronics"},
        "permissions": [
            "TEST_SECURE", "CONTROL_INPUT_TEXT", "CONTROL_MOUSE_AND_KEYBOARD", "READ_INSTALLED_APPS",
            "READ_LGE_SDX", "READ_NOTIFICATIONS", "SEARCH", "WRITE_SETTINGS", "WRITE_NOTIFICATION_ALERT",
            "CONTROL_POWER", "READ_CURRENT_CHANNEL", "READ_RUNNING_APPS", "READ_UPDATE_INFO",
            "UPDATE_FROM_REMOTE_APP", "READ_LGE_TV_INPUT_EVENTS", "READ_TV_CURRENT_TIME",
        ],
        "serial": "2f930e2d2cfe083771f68e4fe7bb07",
        "vendorId": "com.lge",
    },
}

# What the plugin is told, per subscription.
# eARC setting (on / off) and where the sound goes (tv_speaker, external_arc, external_optical, ...).
TV_SOUND_KEYS = ["eArcSupport", "soundOutput"]
TV_PICTURE_KEYS = ["pictureMode", "hdrDynamicToneMapping", "peakBrightness", "colorGamut", "backlight"]


def dynamic_range(picture_mode):
    """SDR / HDR / Dolby Vision from the picture mode's name (LG keeps one mode per range)."""
    mode = (picture_mode or "").lower()
    if not mode:
        return None
    if mode.startswith("dolby"):
        return "Dolby Vision"
    if mode.startswith("hlg"):
        return "HLG"
    if mode.startswith("hdr") or mode.startswith("technicolor"):
        return "HDR"
    return "SDR"


# webOS system apps that are not in the launch points, so have no name from the TV.
WEBOS_APP_NAMES = {
    "com.webos.app.home": "Home",
    "com.webos.app.homeconnect": "Home Dashboard",
    "com.webos.app.livetv": "Live TV",
    "com.webos.app.browser": "Web Browser",
    "com.webos.app.photovideo": "Photo & Video",
    "com.webos.app.music": "Music",
    "com.webos.app.discovery": "LG Content Store",
    "com.webos.app.miracast": "Screen Share",
    "com.webos.app.screensaver": "Screen Saver",
    "com.webos.app.connectionwizard": "Setup",
    "com.webos.app.softwareupdate": "Software Update",
    "com.webos.app.inputcommon": "Inputs",
    "com.palm.app.settings": "Settings",
    "com.webos.app.settings": "Settings",
    "com.webos.app.tvuserguide": "User Guide",
    "airplay": "AirPlay",
}


def app_label(app_id, apps: dict) -> str:
    """The name of the foreground app: the TV's, a known system app's, else a tidied id
    (com.webos.app.sportsportal: "Sportsportal")."""
    if not app_id:
        return ""
    if apps.get(app_id):
        return apps[app_id]
    if app_id in WEBOS_APP_NAMES:
        return WEBOS_APP_NAMES[app_id]
    last = app_id.rsplit(".", 1)[-1]
    return last[:1].upper() + last[1:] if last else app_id


class LgTv:
    """One LG webOS TV: keeps a connection and the latest status."""

    def __init__(self, ip: str, mac: str, name: str, key_dir: Path) -> None:
        self.ip = ip
        self.mac = mac
        self.name = name
        self.id = "lgtv:" + (re.sub(r"[^0-9a-f]", "", mac.lower()) or ip)
        self.key_file = key_dir / f"{self.id.replace(':', '-')}.key"
        self.connected = False
        self.pairing = False
        self.power = None  # Active, Screen Off, Active Standby, Suspend, ...
        self.processing = None
        self.app_id = None
        self.picture = {}
        self.inputs = []  # [{id, label, appId, connected}]
        self.apps = {}  # appId -> title
        self.app_icon_urls = {}  # appId -> the icon's URL on the TV (from its launch points)
        self.app_icon_cache = {}  # appId -> (bytes, content type)
        self.volume = None  # 0-100, also when the sound goes to eARC
        self.sound = {}  # eArcSupport, soundOutput
        self.muted = None
        self.updated_at = None
        self.error = None
        self._next_id = 0
        self._ws = None  # the open connection, for switching inputs

    def _key(self):
        try:
            return self.key_file.read_text().strip() or None
        except OSError:
            return None

    async def _request(self, ws, uri: str, payload=None, kind: str = "request", req_id=None):
        req_id = req_id or f"r{self._next_id}"
        self._next_id += 1
        message = {"type": kind, "id": req_id, "uri": f"ssap://{uri}"}
        if payload is not None:
            message["payload"] = payload
        await ws.send_str(json.dumps(message))
        return req_id

    def _on_message(self, message: dict) -> None:
        req_id, payload = message.get("id"), message.get("payload") or {}
        if message.get("type") == "error":
            LOG.debug("TV %s: %s failed: %s", self.name, req_id, message.get("error"))
            return
        if req_id == "power":
            self.power, self.processing = payload.get("state"), payload.get("processing")
        elif req_id == "app":
            self.app_id = payload.get("appId") or None
        elif req_id == "picture":
            self.picture.update(payload.get("settings") or {})
        elif req_id == "sound":
            self.sound.update(payload.get("settings") or {})
        elif req_id == "inputs" and "devices" in payload:
            inputs = [
                {"id": d.get("id"), "label": d.get("label"), "appId": d.get("appId"), "connected": bool(d.get("connected"))}
                for d in payload.get("devices", [])
            ]
            live = [i["id"] for i in inputs if i["connected"]]
            if self.inputs and live != [i["id"] for i in self.inputs if i["connected"]]:
                LOG.info("TV %s: inputs connected: %s", self.name, ", ".join(live) or "none")
            self.inputs = inputs
        elif req_id == "volume":
            status = payload.get("volumeStatus") or payload  # webOS 5+ nests it; older ones do not
            if isinstance(status.get("volume"), (int, float)):
                self.volume = status["volume"]
            muted = status.get("muteStatus", status.get("muted"))
            if isinstance(muted, bool):
                self.muted = muted
            if status.get("soundOutput"):
                self.sound["soundOutput"] = status["soundOutput"]
        elif req_id == "apps":
            for point in payload.get("launchPoints", []) or []:
                if point.get("id") and point.get("title"):
                    self.apps[point["id"]] = point["title"]
                icon = point.get("largeIcon") or point.get("icon")
                if point.get("id") and isinstance(icon, str) and icon.startswith("http"):
                    self.app_icon_urls[point["id"]] = icon
        else:
            return
        self.updated_at = time.time()

    async def _session(self, session) -> None:
        async with session.ws_connect(f"wss://{self.ip}:3001", ssl=False) as ws:
            register = {"forcePairing": False, "pairingType": "PROMPT", "manifest": LGTV_MANIFEST}
            key = self._key()
            if key:
                register["client-key"] = key
            await ws.send_str(json.dumps({"type": "register", "id": "register", "payload": register}))

            deadline = time.monotonic() + TV_PAIR_SECONDS
            while True:
                left = deadline - time.monotonic()
                if left <= 0:
                    raise PlugError("pairing not accepted on the TV")
                try:
                    message = await ws.receive(timeout=left)
                except asyncio.TimeoutError:
                    raise PlugError("pairing not accepted on the TV") from None
                if message.type != WSMsgType.TEXT:
                    raise PlugError(f"connection closed ({message.type})")
                data = json.loads(message.data)
                if data.get("type") == "registered":
                    new_key = (data.get("payload") or {}).get("client-key")
                    if new_key and new_key != key:
                        self.key_file.parent.mkdir(parents=True, exist_ok=True)
                        self.key_file.write_text(new_key)
                        os.chmod(self.key_file, 0o600)
                        LOG.info("TV %s: paired (key saved in %s)", self.name, self.key_file)
                    break
                if data.get("type") == "error":
                    raise PlugError(f"pairing refused: {data.get('error')}")
                if (data.get("payload") or {}).get("pairingType"):
                    self.pairing = True
                    LOG.warning("TV %s: accept the 'Stream Deck helper' prompt on the TV", self.name)

            self.pairing = False
            self.connected = True
            self._ws = ws
            self.error = None
            LOG.info("TV %s: connected", self.name)
            await self._request(ws, "com.webos.service.tvpower/power/getPowerState", kind="subscribe", req_id="power")
            await self._request(ws, "com.webos.applicationManager/getForegroundAppInfo", kind="subscribe", req_id="app")
            await self._request(
                ws, "settings/getSystemSettings", {"category": "picture", "keys": TV_PICTURE_KEYS}, kind="subscribe", req_id="picture"
            )
            await self._request(ws, "audio/getVolume", kind="subscribe", req_id="volume")
            await self._request(
                ws, "settings/getSystemSettings", {"category": "sound", "keys": TV_SOUND_KEYS}, kind="subscribe", req_id="sound"
            )
            # The inputs, kept current: a device turning on or off (connected) changes the list.
            await self._request(ws, "tv/getExternalInputList", kind="subscribe", req_id="inputs")
            await self._request(ws, "com.webos.applicationManager/listLaunchPoints", req_id="apps")

            # Read the list again now and then too, in case the TV does not tell of a change.
            async def reread_inputs():
                while True:
                    await asyncio.sleep(TV_INPUTS_SECONDS)
                    await self._request(ws, "tv/getExternalInputList", req_id="inputs")

            rereading = asyncio.ensure_future(reread_inputs())
            try:
                await self._receive(ws)
            finally:
                rereading.cancel()

    async def _receive(self, ws) -> None:
        """The TV's messages, until it closes or stops answering."""
        # A TV that loses power may not close the connection: after TV_IDLE_SECONDS of
        # silence ask it something, and give up on it if that gets no answer either.
        asked = False
        while True:
            try:
                message = await ws.receive(timeout=TV_IDLE_SECONDS)
            except asyncio.TimeoutError:
                if asked:
                    return
                asked = True
                await self._request(ws, "com.webos.service.tvpower/power/getPowerState", req_id="alive")
                continue
            asked = False
            if message.type != WSMsgType.TEXT:
                break
            data = json.loads(message.data)
            self._on_message(data)
            # A new input may have been plugged in or renamed: read the list again.
            if data.get("id") == "app":
                await self._request(ws, "tv/getExternalInputList", req_id="inputs")

    async def run(self, session) -> None:
        while True:
            try:
                await self._session(session)
                self.error = "TV closed the connection"
            except asyncio.CancelledError:
                raise
            except PlugError as exc:
                self.error = str(exc)
                LOG.warning("TV %s: %s", self.name, exc)
            except Exception as exc:
                # The TV is off (or asleep) most of the time this happens: not worth a warning.
                self.error = "TV off or unreachable"
                LOG.debug("TV %s: %s", self.name, exc)
            self.connected = False
            self.pairing = False
            self._ws = None
            await asyncio.sleep(TV_RECONNECT_SECONDS)

    async def switch_input(self, input_id: str) -> None:
        """Switches to one of the TV's inputs (HDMI_1, ...)."""
        if not self._ws or not self.connected:
            raise PlugError("TV off or not connected")
        if not any(i["id"] == input_id for i in self.inputs):
            raise PlugError("No such input on the TV")
        await self._request(self._ws, "tv/switchInput", {"inputId": input_id}, req_id="switch")

    async def set_volume(self, level: int) -> None:
        """Sets the TV's own volume (0-100): the TV Status dial when the sound is on the TV speakers."""
        if not self._ws or not self.connected:
            raise PlugError("TV off or not connected")
        level = max(0, min(100, int(level)))
        await self._request(self._ws, "audio/setVolume", {"volume": level}, req_id="setvolume")
        self.volume = level  # the subscription confirms it

    def status(self) -> dict:
        # Screen Off: the TV is on with its picture off (still shown as on, with screenOff).
        on = self.connected and self.power not in TV_OFF_STATES
        current = next((i for i in self.inputs if i["appId"] and i["appId"] == self.app_id), None)
        picture_mode = self.picture.get("pictureMode")
        return {
            "id": self.id,
            "name": self.name,
            "connected": self.connected,
            "pairing": self.pairing,
            "error": None if self.connected else self.error,
            "on": bool(on),
            "power": self.power,
            "screenOff": self.power == "Screen Off",
            "appId": self.app_id,
            # An HDMI (or AV) input: its id and the TV's name for it. Otherwise the app.
            "input": current["id"] if current else self.app_id,
            "inputLabel": current["label"] if current else app_label(self.app_id, self.apps),
            "inputKind": "input" if current else "app",
            "inputs": self.inputs,
            "pictureMode": picture_mode,
            "dynamicRange": dynamic_range(picture_mode),
            "gameOptimizer": "game" in (picture_mode or "").lower() if picture_mode else None,
            "toneMapping": self.picture.get("hdrDynamicToneMapping"),
            "peakBrightness": self.picture.get("peakBrightness"),
            # OLED Pixel Brightness on OLEDs (0-100).
            "backlight": self.picture.get("backlight"),
            "volume": self.volume,
            "muted": self.muted,
            # eARC setting ("on" / "off") and the sound output (external_arc: to the eARC device).
            "eArc": self.sound.get("eArcSupport"),
            "soundOutput": self.sound.get("soundOutput"),
            "updatedAt": self.updated_at,
        }


def lg_tvs(args) -> list:
    """The TVs of Homebridge's webostv platform, plus --lgtv-ip."""
    key_dir = Path(args.lgtv_key_dir).expanduser()
    tvs = []
    try:
        config = json.loads(Path(args.homebridge_config).expanduser().read_text())
    except (OSError, ValueError):
        config = {}
    for platform in config.get("platforms", []):
        if platform.get("platform") != "webostv":
            continue
        for device in platform.get("devices", []) or []:
            if device.get("ip"):
                tvs.append(LgTv(device["ip"], device.get("mac", ""), device.get("name") or "LG TV", key_dir))
    for ip in args.lgtv_ip or []:
        if not any(tv.ip == ip for tv in tvs):
            tvs.append(LgTv(ip, "", f"LG TV {ip}", key_dir))
    return tvs


def build_app(state: NowPlaying, args, credentials: dict) -> web.Application:
    session_holder = {}
    countries = list(dict.fromkeys([args.country, "us"]))  # your store first, then US

    # Basic auth: the exact Authorization header a client must send, or None for no login.
    expected_auth = None
    if args.username:
        token = base64.b64encode(f"{args.username}:{args.password or ''}".encode()).decode()
        expected_auth = f"Basic {token}"

    @web.middleware
    async def cors(request, handler):
        # The Stream Deck plugin runs in a browser page, so it needs CORS headers.
        # Preflight (OPTIONS) carries no login, so it is answered without one.
        if request.method == "OPTIONS":
            response = web.Response()
        elif expected_auth and not hmac.compare_digest(
            request.headers.get("Authorization", "").encode(), expected_auth.encode()
        ):
            # No WWW-Authenticate header: the plugin's hidden page must not pop up a login box.
            response = web.Response(status=401, text="Helper login wrong")
        else:
            response = await handler(request)
        response.headers["Access-Control-Allow-Origin"] = "*"
        response.headers["Access-Control-Allow-Methods"] = "GET, POST, OPTIONS"
        response.headers["Access-Control-Allow-Headers"] = "Authorization"
        response.headers["Cache-Control"] = "no-store"
        return response

    def tv_muted(tv) -> bool:
        """The TV's own mute, or (sound on an eARC device) the Apple TV's volume at 0: a mute
        from the Apple TV remote goes to the eARC device, which the TV never hears about."""
        on_speakers = str(tv.sound.get("soundOutput") or "").startswith("tv_speaker")
        return bool(tv.muted) or (not on_speakers and tv.power not in TV_OFF_STATES and state.atv_muted())

    async def nowplaying(_request):
        info = state.to_json()
        # The Apple TV's volume buttons drive the TV over HDMI-CEC, so the volume heard is
        # the TV's: taken from the first LG TV that is on (none: no volume shown).
        tv = next((t for t in tvs if t.connected and t.volume is not None and t.power not in TV_OFF_STATES), None)
        if tv is not None:
            info["volume"] = tv.volume
            info["muted"] = tv_muted(tv)
        info["helperVersion"] = HELPER_VERSION
        return web.json_response(info)

    async def artwork(_request):
        if not state.artwork:
            return web.Response(status=404)
        data, mimetype = state.artwork
        return web.Response(body=data, content_type=mimetype)

    async def appicon(request):
        # The plugin asks for a specific app, so an app switch mid-request
        # cannot hand it another app's icon.
        bundle_id = request.query.get("v") or state.app_id
        if not bundle_id or not BUNDLE_ID.match(bundle_id):
            return web.Response(status=404)
        # Shielded: the lookup finishes and is cached even if the plugin gives up waiting.
        icon = await asyncio.shield(state.app_icon(session_holder["session"], bundle_id, countries))
        if not icon:
            return web.Response(status=404)
        data, mimetype = icon
        return web.Response(body=data, content_type=mimetype)

    async def command(request):
        name = request.match_info["name"]
        if state.atv is None:
            return web.Response(status=503, text="Apple TV not connected")

        # Skips take ?seconds=N (default 10, kept between 1 and 600).
        try:
            seconds = float(request.query.get("seconds", "10"))
        except ValueError:
            seconds = 10.0
        seconds = max(1.0, min(600.0, seconds))

        actions = {
            "play_pause": lambda: state.atv.remote_control.play_pause(),
            "next": lambda: state.atv.remote_control.next(),
            "previous": lambda: state.atv.remote_control.previous(),
            "skip_forward": lambda: state.atv.remote_control.skip_forward(seconds),
            "skip_backward": lambda: state.atv.remote_control.skip_backward(seconds),
            "volume_up": lambda: state.atv.audio.volume_up(),
            "volume_down": lambda: state.atv.audio.volume_down(),
            "shuffle": lambda: state.atv.remote_control.set_shuffle(
                ShuffleState.Songs if state.shuffle_repeat()["shuffle"] in (None, "off") else ShuffleState.Off),
            "repeat": lambda: state.atv.remote_control.set_repeat(
                {"off": RepeatState.All, "all": RepeatState.Track}.get(state.shuffle_repeat()["repeat"], RepeatState.Off)),
        }
        if name not in actions:
            return web.Response(status=404, text=f"Unknown command {name}")

        try:
            await actions[name]()
        except Exception as exc:
            LOG.warning("Command %s failed: %s", name, exc)
            return web.Response(status=502, text=str(exc))
        return web.Response(status=204)

    hap = HapReader(args)
    plugs = PowerDevices(args, hap)
    table = TableAuto(args, hap, plugs)
    table.album = AlbumLight(args, plugs, state)
    table.spot = SupplySpot(plugs, Path(args.lgtv_key_dir).expanduser())
    tvs = [] if args.no_lgtv else lg_tvs(args)

    async def tv_status(request):
        wanted = request.query.get("tv")
        apple_tv = state.brief()
        listed = [
            {**tv.status(), "muted": tv_muted(tv), "appleTv": apple_tv}
            for tv in tvs
            if not wanted or tv.id == wanted
        ]
        return web.json_response({"tvs": listed, "helperVersion": HELPER_VERSION})

    async def tv_appicon(request):
        """A TV app's icon (webOS launch point), fetched from the TV once and kept."""
        tv = next((t for t in tvs if t.id == request.query.get("tv")), None) or (tvs[0] if tvs else None)
        app_id = request.query.get("app", "")
        if tv is None or not app_id:
            return web.Response(status=404)
        cached = tv.app_icon_cache.get(app_id)
        if cached is None:
            url = tv.app_icon_urls.get(app_id)
            if not url:
                return web.Response(status=404)
            try:
                # The TV serves its icons itself, with its own self-signed certificate.
                async with session_holder["session"].get(url, timeout=ClientTimeout(total=8), ssl=False) as response:
                    if response.status != 200:
                        LOG.info("TV %s: app icon %s: HTTP %s", tv.name, app_id, response.status)
                        return web.Response(status=404)
                    cached = (await response.read(), response.headers.get("Content-Type", "image/png"))
            except Exception as exc:
                LOG.info("TV %s: app icon %s: %s", tv.name, app_id, exc)
                return web.Response(status=502)
            tv.app_icon_cache[app_id] = cached
        data, content_type = cached
        return web.Response(body=data, content_type=content_type.split(";")[0])

    async def tv_input(request):
        tv = next((t for t in tvs if t.id == request.query.get("tv")), None) or (tvs[0] if tvs else None)
        if tv is None:
            return web.Response(status=404, text="No LG TV")
        try:
            await tv.switch_input(request.query.get("input", ""))
        except PlugError as exc:
            return web.Response(status=409, text=str(exc))
        except Exception as exc:
            LOG.warning("TV %s: input switch failed: %s", tv.name, exc)
            return web.Response(status=502, text="TV did not take the command")
        return web.Response(status=204)

    async def tv_volume(request):
        tv = next((t for t in tvs if t.id == request.query.get("tv")), None) or (tvs[0] if tvs else None)
        if tv is None:
            return web.Response(status=404, text="No LG TV")
        try:
            await tv.set_volume(int(float(request.query.get("level", ""))))
        except ValueError:
            return web.Response(status=400, text="level: 0-100")
        except PlugError as exc:
            return web.Response(status=409, text=str(exc))
        except Exception as exc:
            LOG.warning("TV %s: volume failed: %s", tv.name, exc)
            return web.Response(status=502, text="TV did not take the command")
        return web.Response(status=204)

    async def power_devices(request):
        if request.query.get("rescan"):
            try:
                await asyncio.shield(plugs.scan(session_holder["plugs"]))
            except Exception as exc:
                LOG.warning("Plug scan failed: %s", exc)
        elif plugs.scanned_at is None:
            async with plugs.scan_lock:  # the first scan is running: wait for it
                pass
        return web.json_response(plugs.listing())

    async def sensors(request):
        if plugs.scanned_at is None:
            async with plugs.scan_lock:  # the first scan is running: wait for it
                pass
        try:
            return web.json_response(
                await plugs.sensors(session_holder["plugs"], request.query.get("fresh") == "1")
            )
        except PlugError as exc:
            return web.Response(status=502, text=str(exc))
        except Exception as exc:
            LOG.warning("Sensor read failed: %s", exc)
            return web.Response(status=502, text="Hub unreachable")

    async def power(request):
        device_id = request.query.get("device")
        if device_id:
            try:
                fresh = request.query.get("fresh") == "1"
                return web.json_response(await plugs.read(session_holder["plugs"], device_id, fresh))
            except PlugError as exc:
                return web.Response(status=502, text=str(exc))
            except Exception as exc:
                LOG.warning("Plug %s read failed: %s", device_id, exc)
                return web.Response(status=502, text="Plug unreachable")

        host, _, port = request.query.get("bridge", "").rpartition(":")
        try:
            aid = int(request.query.get("aid", ""))
            port = int(port)
            if not ipaddress.ip_address(host).is_private:
                raise ValueError("not a private address")
        except ValueError:
            return web.Response(status=400, text="Bad bridge or aid")
        try:
            data = await hap.accessories(session_holder["session"], host, port)
        except web.HTTPException as exc:
            # Returned, not raised, so the CORS middleware adds its headers.
            return web.Response(status=exc.status, text=exc.text)
        except Exception as exc:
            LOG.warning("Bridge %s:%s read failed: %s", host, port, exc)
            return web.Response(status=502, text="Bridge unreachable")
        return web.json_response(power_of(data, aid))

    async def lights(request):
        if plugs.scanned_at is None:
            async with plugs.scan_lock:  # the first scan is running: wait for it
                pass
        return web.json_response(plugs.light_listing())

    async def light_learn(request):
        light_id, look = request.query.get("light", ""), request.query.get("look", "")
        if not light_id or not look:
            return web.Response(status=400, text="light and look needed")
        try:
            await plugs.learn_look(session_holder["plugs"], light_id, look)
        except KeyError:
            return web.Response(status=404, text="No such light")
        except PlugError as exc:
            return web.Response(status=409, text=str(exc))
        except Exception as exc:
            LOG.warning("Light %s: saving look failed: %s", light_id, exc)
            return web.Response(status=502, text="Light unreachable")
        return web.Response(status=204)

    async def light_apply(request):
        light_id, look = request.query.get("light", ""), request.query.get("look", "")
        try:
            done = await plugs.apply_look(session_holder["plugs"], light_id, look)
        except KeyError:
            return web.Response(status=404, text="No such light or look")
        except PlugError as exc:
            LOG.warning("Light %s: setting look %s failed: %s", light_id, look, exc)
            return web.Response(status=502, text=str(exc))
        except Exception as exc:
            LOG.warning("Light %s: setting look %s failed: %s", light_id, look, exc)
            return web.Response(status=502, text="Light unreachable")
        return web.Response(status=204 if done else 409, text=None if done else "The light is off")

    async def light_auto(request):
        if request.method == "GET":
            return web.json_response(table.setup)
        # Only the Stream Deck on this Mac sets it up: one on another Mac (its own settings) is
        # ignored, so it can neither change nor clear this setup.
        try:
            local = ipaddress.ip_address(request.remote or "").is_loopback
        except ValueError:
            local = False
        if not local:
            if request.remote not in table.ignored:
                table.ignored.add(request.remote)
                LOG.info("Table light: setup from %s ignored (only this Mac's Stream Deck sets it)", request.remote)
            return web.Response(status=204)
        try:
            setup = await request.json()
            if not isinstance(setup, dict):
                raise ValueError("not an object")
        except ValueError:
            return web.Response(status=400, text="JSON object expected")
        table.configure(setup)
        return web.Response(status=204)

    # Smart Panels on several Stream Decks: one shared state. Each part with a time ("at", epoch
    # ms) keeps the newest; the event marks keep the latest of each.
    smart = {"layout": None, "flash": None, "order": None, "marks": {}}
    # Times every Stream Deck shows the same (the power supply's since / last outage, when each
    # scene setup's scene was set): {key: {value, since, extra}}, the newest since winning.
    # Kept in a file, so a helper restart keeps them.
    times_file = Path(args.lgtv_key_dir).expanduser() / "shared-times.json"
    try:
        smart["times"] = json.loads(times_file.read_text())
        if not isinstance(smart["times"], dict):
            smart["times"] = {}
    except (OSError, ValueError):
        smart["times"] = {}

    async def smart_sync(request):
        try:
            body = await request.json()
            if not isinstance(body, dict):
                raise ValueError("not an object")
        except ValueError:
            return web.Response(status=400, text="JSON object expected")
        for part in ("layout", "flash", "order"):
            mine = body.get(part)
            if isinstance(mine, dict) and isinstance(mine.get("at"), (int, float)) and mine["at"] > 0:
                kept = smart[part]
                if kept is None or mine["at"] > kept.get("at", 0):
                    smart[part] = mine
        times = body.get("times")
        if isinstance(times, dict):
            changed = False
            for key, mine in list(times.items())[:50]:
                if not (isinstance(key, str) and isinstance(mine, dict)):
                    continue
                since, value = mine.get("since"), mine.get("value")
                if not (isinstance(since, (int, float)) and since > 0 and isinstance(value, str)):
                    continue
                kept = smart["times"].get(key)
                if kept is None or since > kept.get("since", 0):
                    extra = mine.get("extra")
                    # The power back after a cut some Stream Deck saw start: the cut's length is
                    # worked out here, from when it started (a Stream Deck that started during
                    # the cut only knows part of it).
                    if key == "supply" and kept and kept.get("value") == "off" and value == "on":
                        extra = round((since - kept.get("since", since)) / 1000, 2)
                    smart["times"][key] = {
                        "value": value[:500],
                        "since": since,
                        "extra": extra if isinstance(extra, (int, float)) else 0,
                    }
                    changed = True
            if changed:
                try:
                    times_file.parent.mkdir(parents=True, exist_ok=True)
                    times_file.write_text(json.dumps(smart["times"]))
                except OSError as exc:
                    LOG.warning("Shared times not saved: %s", exc)
        marks = body.get("marks")
        if isinstance(marks, dict):
            for key, value in marks.items():
                if isinstance(value, (int, float)) and value > smart["marks"].get(key, 0):
                    smart["marks"][key] = value
        return web.json_response({**smart, "table": {"on": table.light_on}})

    async def on_startup(_app):
        session_holder["session"] = ClientSession(timeout=ClientTimeout(total=10))
        session_holder["connector"] = asyncio.create_task(
            connect_loop(state, args.id, credentials)
        )
        # Plugs get their own session: Tapo's session cookie is sent by hand, not from a jar.
        session_holder["plugs"] = ClientSession(timeout=ClientTimeout(total=5), cookie_jar=DummyCookieJar())
        session_holder["scanner"] = asyncio.create_task(plugs.scan_loop(session_holder["plugs"]))
        session_holder["table"] = asyncio.create_task(table.run(session_holder["session"], session_holder["plugs"]))
        # TVs: long-lived connections, so only connecting is timed (10 s), not the whole session.
        session_holder["tv"] = ClientSession(timeout=ClientTimeout(total=None, sock_connect=10))
        session_holder["tvs"] = [asyncio.create_task(tv.run(session_holder["tv"])) for tv in tvs]
        if tvs:
            LOG.info("LG TVs: %s", ", ".join(f"{tv.name} ({tv.ip})" for tv in tvs))

    async def on_cleanup(_app):
        session_holder["connector"].cancel()
        session_holder["scanner"].cancel()
        session_holder["table"].cancel()
        for task in session_holder.get("tvs", []):
            task.cancel()
        await session_holder["session"].close()
        await session_holder["plugs"].close()
        await session_holder["tv"].close()
        state.detach()

    app = web.Application(middlewares=[cors])
    app.router.add_get("/nowplaying", nowplaying)
    app.router.add_get("/artwork", artwork)
    app.router.add_get("/appicon", appicon)
    app.router.add_post("/command/{name}", command)
    app.router.add_get("/power", power)
    app.router.add_get("/power/devices", power_devices)
    app.router.add_get("/sensors", sensors)
    app.router.add_get("/tv", tv_status)
    app.router.add_get("/tv/appicon", tv_appicon)
    app.router.add_post("/tv/input", tv_input)
    app.router.add_post("/tv/volume", tv_volume)
    app.router.add_post("/smart/sync", smart_sync)
    app.router.add_get("/lights", lights)
    app.router.add_post("/lights/learn", light_learn)
    app.router.add_post("/lights/apply", light_apply)
    app.router.add_get("/lights/auto", light_auto)
    app.router.add_post("/lights/auto", light_auto)
    app.router.add_route("OPTIONS", "/{tail:.*}", nowplaying)  # answered by the middleware
    app.on_startup.append(on_startup)
    app.on_cleanup.append(on_cleanup)
    return app


class QuietAccessLogger(AccessLogger):
    """The access log without the Smart Panel syncs (every Stream Deck, every second)."""

    def log(self, request, response, time):
        if request.path == "/smart/sync" and response.status == 200:
            return
        super().log(request, response, time)


# AutoPlay (the Apple TV's "queue end action") -------------------------------
#
# Readable from the Apple TV's now playing state (ChangeQueueEndAction, 135: its current action,
# 3 = AutoPlay). Not settable from a remote: probed with every option field 32-99 (helper 1.57.0),
# the Apple TV never answered the command.

QUEUE_END_COMMAND = 135
QUEUE_END_NONE, QUEUE_END_RESET, QUEUE_END_AUTOPLAY = 1, 2, 3


def _mrp_remote(atv):
    try:
        return atv.remote_control.get(Protocol.MRP)
    except Exception:
        return None


def queue_end_info(atv):
    """(current queue end action, supported ones) from the Apple TV's now playing state, or None."""
    rc = _mrp_remote(atv) if atv is not None else None
    if rc is None:
        return None
    try:
        info = rc.psm.playing.command_info(QUEUE_END_COMMAND)
    except Exception:
        return None
    if info is None:
        return None
    return (info.currentQueueEndAction if info.HasField("currentQueueEndAction") else None,
            list(info.supportedEndQueueActions), bool(info.enabled) if info.HasField("enabled") else None)


def main() -> None:
    parser = argparse.ArgumentParser(description="Serve Apple TV now playing info for Stream Deck.")
    parser.add_argument("--id", required=True, help="Apple TV identifier, e.g. its MAC address")
    parser.add_argument("--credentials-file", help="File with companion credentials (Apple TV Enhanced's credentials.txt)")
    parser.add_argument("--companion-credentials", help="Companion credentials (overrides the file)")
    parser.add_argument("--airplay-credentials", help="AirPlay credentials, if metadata needs them")
    parser.add_argument("--host", default="0.0.0.0", help="Address to listen on (default: all)")
    parser.add_argument("--port", type=int, default=8765, help="Port to listen on (default: 8765)")
    parser.add_argument("--country", default="in", help="App Store country for app icons (default: in)")
    parser.add_argument("--hap-pin", help="Homebridge bridge PIN for /power (default: from --homebridge-config)")
    parser.add_argument(
        "--homebridge-config",
        default="~/.homebridge/config.json",
        help="Homebridge config, for the bridge PIN and the plugs (default: ~/.homebridge/config.json)",
    )
    parser.add_argument(
        "--power-subnet",
        help="Network to look for Tapo and Tuya plugs on, e.g. 192.168.1.0/24 (default: this Mac's /24)",
    )
    parser.add_argument(
        "--username",
        default=os.environ.get("NOWPLAYING_HELPER_USERNAME"),
        help="Require this Basic auth user (default: $NOWPLAYING_HELPER_USERNAME; none: no login)",
    )
    parser.add_argument(
        "--password",
        default=os.environ.get("NOWPLAYING_HELPER_PASSWORD"),
        help="Password for --username (default: $NOWPLAYING_HELPER_PASSWORD)",
    )
    parser.add_argument("--lgtv-ip", action="append", help="An LG webOS TV to read (repeatable; default: the TVs of Homebridge's webostv platform)")
    parser.add_argument("--lgtv-key-dir", default="~/.nowplaying-helper", help="Where the TV pairing keys are kept (default: ~/.nowplaying-helper)")
    parser.add_argument("--no-lgtv", action="store_true", help="Do not connect to LG TVs")
    parser.add_argument("--verbose", action="store_true", help="Debug logging")
    args = parser.parse_args()

    logging.basicConfig(
        level=logging.DEBUG if args.verbose else logging.INFO,
        format="%(asctime)s %(levelname)s %(message)s",
    )

    credentials = load_credentials(args)
    if not credentials:
        parser.error("no credentials: pass --credentials-file or --companion-credentials")

    if args.username and not args.password:
        parser.error("--username needs a password (--password or $NOWPLAYING_HELPER_PASSWORD)")
    if args.username:
        LOG.info("Helper %s. Login required (user %s)", HELPER_VERSION, args.username)
    else:
        LOG.warning("No login set: anyone on the network can use the helper (see --username)")

    state = NowPlaying()
    web.run_app(
        build_app(state, args, credentials),
        host=args.host,
        port=args.port,
        print=None,
        access_log_class=QuietAccessLogger,
    )


if __name__ == "__main__":
    main()
