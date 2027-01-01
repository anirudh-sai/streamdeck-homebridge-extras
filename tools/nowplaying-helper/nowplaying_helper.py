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

The file is in sections, each headed by a "# Name ----" comment: the Apple TV, Homebridge
over HAP, the table light (its scenes), the power spot at the Stream Deck, the album glow
(with the PC's RGB), the plugs and lights read directly (Tapo, Tuya, WiZ, Homebridge), the LG
TVs, the HTTP API, AutoPlay, and startup. Tests: tests/ (see the README).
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
import uuid
import zlib
from pathlib import Path

import pyatv
from aiohttp.web_log import AccessLogger
from aiohttp import ClientError, ClientSession, ClientTimeout, DummyCookieJar, UnixConnector, WSMsgType, web
from cryptography.hazmat.primitives import padding as sym_padding
from cryptography.hazmat.primitives.ciphers import Cipher, algorithms, modes
from pyatv.const import DeviceState, FeatureName, FeatureState, Protocol, RepeatState, ShuffleState
from pyatv.interface import AudioListener, DeviceListener, PushListener

LOG = logging.getLogger("nowplaying")

# Sent in /nowplaying and /tv, so the plugin can tell an outdated helper from a missing value.
HELPER_VERSION = "1.71.0"

# The Apple TV -----------------------------------------------------------------

RECONNECT_DELAY = 10  # seconds between connection attempts
ARTWORK_SIZE = 300  # pixels, requested from the Apple TV
ARTWORK_CHECK = 2  # seconds between looks for artwork that came after its item started
ARTWORK_TRIES = 5  # requests for artwork the Apple TV says it has but sent empty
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
        self.artwork_task = None
        self.app_icons = {}  # bundle id -> (icon or None, retry-after monotonic time or None)
        self.lost = asyncio.Event()
        self.cover_changed = asyncio.Event()  # a new cover arrived: the glow looks at once
        # The Apple TV's own volume (0-100). With the sound on an eARC device it follows that
        # device over HDMI-CEC, and is 0 while it is muted (a mute from the Apple TV remote goes
        # to the eARC device, not the TV, so the TV does not know).
        self.atv_volume = None
        self.last_app = None  # (name, bundle id): the last app the Apple TV reported
        self.youtube = None  # YouTubeCovers: covers for YouTube, which sends none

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
            self.artwork_task = asyncio.ensure_future(self._follow_artwork(playstatus.hash))
        elif self.youtube is not None:
            self.youtube.fill()  # the title may have changed (an ad ending) with the same item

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

    def _offered_artwork(self):
        """The id of the artwork the Apple TV has for this item (known here, nothing is sent)."""
        try:
            return self.atv.metadata.artwork_id
        except Exception:  # not connected, or not supported by the connected protocols
            return None

    def _forget_empty_artwork(self, artwork_id) -> None:
        """pyatv keeps an empty answer as the artwork: dropped, so asking again asks the Apple TV."""
        try:
            self.atv.metadata.get(Protocol.MRP).artwork_cache.data.pop(artwork_id, None)
        except Exception:
            pass

    async def _follow_artwork(self, requested) -> None:
        """Fetches the item's artwork, now and when it comes later.

        Some apps (JioHotstar) add the artwork a while after the item starts. The Apple TV's
        update for that changes nothing pyatv pushes, so its artwork id is looked at while the
        item stays the same.
        """
        offered = self._offered_artwork()
        got = await self._fetch_artwork(requested)
        tries = 1
        while True:
            await asyncio.sleep(ARTWORK_CHECK)
            if self.atv is None or requested != self.artwork_requested:
                return
            now = self._offered_artwork()
            if now is None:
                continue
            if now != offered:
                offered, got, tries = now, False, 0
            if got or tries >= ARTWORK_TRIES:
                continue
            tries += 1
            self._forget_empty_artwork(now)
            got = await self._fetch_artwork(requested, late=True)
            if got:
                LOG.info("Artwork came after the item started (%s)", self.app_name)

    async def _fetch_artwork(self, requested, late: bool = False) -> bool:
        """Puts the item's artwork up. True: it came. `late`: a miss leaves what is shown."""
        try:
            art = await self.atv.metadata.artwork(width=ARTWORK_SIZE, height=ARTWORK_SIZE)
        except Exception as exc:
            LOG.debug("No artwork: %s", exc)
            art = None

        if requested != self.artwork_requested:
            return False  # a newer item arrived while this one was loading

        if art and art.bytes:
            self.artwork = (art.bytes, art.mimetype or "image/png")
            new_id = hashlib.sha1(art.bytes).hexdigest()[:12]
            if new_id != self.artwork_id:
                self.cover_changed.set()
            self.artwork_id = new_id
            return True
        if not late:
            self.artwork = None
            self.artwork_id = None
            if self.youtube is not None:
                self.youtube.fill()
        return False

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


# Homebridge over HAP ----------------------------------------------------------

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
TABLE_LIGHT_SECONDS = 15  # how often the light's on / off is read from the light itself, when Homebridge
#                           does not show it (the Stream Decks' night blackout); from Homebridge: every poll
TABLE_DIRECT_CHECK_SECONDS = 60  # Homebridge showing the light off: confirmed with the light this often
TABLE_QUIET_SECONDS = 6  # after the light went on / off, nothing is sent to it this long (a scene still
#                          setting it: two writers at once can hang a Tapo strip)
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
        self.args = args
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
        self.light_hb = None  # the light's on / off as Homebridge shows it (None: not found there)
        self.scene_busy = False  # the scene logic running (its lock on, or "scene is set" off)
        self.light_changed_at = float("-inf")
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

    def quiet(self) -> bool:
        """The light went on / off a moment ago (a scene setting it): leave it alone for now."""
        return time.monotonic() - self.light_changed_at < TABLE_QUIET_SECONDS

    def _glow_need_off(self) -> list:
        try:
            path = Path(self.args.lgtv_key_dir).expanduser() / "album-lights.json"
            return [str(n) for n in json.loads(path.read_text()).get("glowNeedOff") or []]
        except (OSError, ValueError, AttributeError):
            return []

    @staticmethod
    def _named_on(bridges: dict, name: str) -> bool:
        """Whether the switch (or sensor) with this name is on, on any bridge read."""
        want = name.strip().lower()
        for data in bridges.values():
            for accessory in (data or {}).get("accessories", []):
                names, value = set(), None
                for service in accessory.get("services", []):
                    vals = {_short_type(c.get("type")): c.get("value") for c in service.get("characteristics", [])}
                    if vals.get("23"):
                        names.add(str(vals["23"]).strip().lower())
                    for kind in ACTIVE_TYPES:
                        if vals.get(kind) is not None and value is None:
                            value = bool(vals[kind])
                if want in names:
                    return bool(value)
        if bridges and want not in TableAuto._missing_logged:
            TableAuto._missing_logged.add(want)
            LOG.info("Table light: glow condition %s not found in Homebridge", name)
        return False

    _missing_logged = set()

    def _light_from_bridges(self, bridges: dict):
        """The light's on / off from Homebridge (a lightbulb named as the light), or None."""
        light = self.setup.get("light")
        name = (self.plugs.lights.get(light, {}) or {}).get("name", "").strip().lower() if light else ""
        if not name:
            return None
        for data in bridges.values():
            for accessory in (data or {}).get("accessories", []):
                names, on = set(), None
                for service in accessory.get("services", []):
                    values = {_short_type(c.get("type")): c.get("value") for c in service.get("characteristics", [])}
                    if values.get("23"):
                        names.add(str(values["23"]).strip().lower())
                    if _short_type(service.get("type")) == "43" and values.get("25") is not None:
                        on = bool(values["25"])
                if on is not None and name in names:
                    return on
        return None

    async def poll(self, session, plug_session) -> None:
        self.album_gate = False
        await self._poll_scene(session, plug_session)
        if self.scene_busy or self.quiet():
            # A scene is still setting the light: nothing read from or sent to it, and the album
            # colours step aside (nothing put back over the scene's lights).
            if self.album is not None:
                self.album.pause("the scene is being set")
            return
        if self.album is not None:
            await self.album.step(plug_session, self)
        # After the album colours (handed back in a power cut), so the spot goes over the look.
        if self.spot is not None and self.setup.get("light"):
            await self.spot.step(plug_session, self)

    async def _poll_scene(self, session, plug_session) -> None:
        """One read of the scene switches: the album glow's gate, and the scene's look on the
        light once the scene is completely set."""
        light = self.setup.get("light")
        if not light:
            return
        bridges = await self._states(session)
        if not bridges:
            return
        self.light_hb = self._light_from_bridges(bridges)
        on = lambda ref: self._active(bridges, ref)
        scenes_on = [s for s in self.setup.get("scenes", []) if on(s["ref"]) is True]
        scene = scenes_on[0]["look"] if len(scenes_on) == 1 else ""
        now = time.monotonic()
        locked = on(self.setup.get("executing")) is True
        is_set = on(self.setup.get("set")) is not False
        self.supply_on = on(self.setup.get("supply"))
        self._follow_scene_logic(locked, is_set, now)
        # Album colours: under the same conditions as the scene's look, once it is set (a
        # scene on and settled, power on, every "must be on / off" switch as it should be).
        self.album_scene = scene
        self._follow_album_switch(on)
        self._update_gate(bridges, on, scene, scenes_on, locked, is_set)
        self._follow_scene(scene, scenes_on, locked, is_set, now)
        if self.handled:
            return
        self.album_gate = False  # the scene's own look first
        if now - self.since > TABLE_WINDOW_SECONDS:
            self.handled = True
            LOG.info("Table light: %s not set: %s", scenes_on[0].get("name") or scene if scenes_on else scene,
                     self.why or "the scene did not finish setting")
            return
        if not self._scene_settled(locked, is_set, now) or self._conditions_unmet(on):
            return
        self.handled = True
        await self._set_look(plug_session, light, scene, scenes_on[0].get("name") or scene)

    def _follow_scene_logic(self, locked: bool, is_set: bool, now) -> None:
        """The scene logic running (its lock on, or "scene is set" off) and done, logged once each."""
        if locked or not is_set:
            self.quiet_from = None
        elif self.quiet_from is None:
            self.quiet_from = now
        if (locked or not is_set) and not self.scene_busy:
            LOG.info("Table light: scene setting (%s): the light left alone until it is set",
                     "scene logic running" if locked else "scene not set")
        elif self.scene_busy and not (locked or not is_set):
            LOG.info("Table light: scene set")
            if self.album is not None:
                # A scene reset done: the album colours again once its look is on (when their
                # switch is on and Apple Music plays), whatever paused them meanwhile (the scene
                # switching the lights off and on is not an outside change).
                self.album.paused_song = None
                self.album.applied = None
        self.scene_busy = locked or not is_set

    def _follow_album_switch(self, on) -> None:
        # The album colours' switch turned on: a pause after an outside change ends with it.
        album_on = on(self.setup.get("album"))
        if album_on is True and getattr(self, "album_switch_was", None) is False and self.album is not None:
            # Switched on: the colours now, whatever paused them (an outside change) and even for
            # the cover already drawn (the scene's look may be on the light meanwhile).
            self.album.paused_song = None
            self.album.applied = None
            LOG.info("Table light: album colours switched on: applying now")
        self.album_switch_was = album_on

    def _update_gate(self, bridges, on, scene, scenes_on, locked: bool, is_set: bool) -> None:
        """Whether the album glow may show (album_gate), and what holds it back (gate_why)."""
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
        # Switches named in album-lights.json "glowNeedOff" (the living room's FP2 off state):
        # on, the album colours do nothing at all.
        blockers = [name for name in self._glow_need_off() if self._named_on(bridges, name)]
        if blockers:
            self.album_gate = False
        # Which condition holds the album colours back (for the log).
        self.gate_why = ", ".join(why for why, bad in (
            (", ".join(blockers) + " on", bool(blockers)),
            (f"{len(scenes_on)} scenes on" if scenes_on else "no scene on", not scene),
            ("scene logic running", locked),
            ("scene not set", not is_set),
            ("power off", on(self.setup.get("supply")) is False),
            ("album switch off", on(self.setup.get("album")) is False),
            ("power spot showing", bool(self.spot and self.spot.busy)),
            ("a must-be-on switch off", not all(on(ref) is True for ref in self.setup.get("needOn", []))),
            ("a must-be-off switch on", not all(on(ref) is False for ref in self.setup.get("needOff", []))),
        ) if bad)

    def _follow_scene(self, scene, scenes_on, locked: bool, is_set: bool, now) -> None:
        """A new scene (or the same one set again) starts its window for the look."""
        if scene != self.seen:
            # The scene already on when the helper starts is left alone.
            self.handled = scene == "" or self.seen is None
            self.seen = scene
            self._start_window(now)
        elif self.handled and scene and (locked or not is_set):
            # The same scene set again (a reset): its lights are set again, so the look too.
            LOG.info("Table light: %s set again", scenes_on[0].get("name") or scene)
            self.handled = False
            self._start_window(now)

    def _start_window(self, now) -> None:
        self.since = now
        self.ran = False
        self.quiet_since = None
        self.why = ""

    def _scene_settled(self, locked: bool, is_set: bool, now) -> bool:
        """The look goes on only once the scene is completely set: the scene logic has run (its
        lock on, or "scene is set" off) and finished (lock off, "scene is set" on), plus a
        moment, so the scene's own lights do not overwrite it."""
        if locked or not is_set:
            self.ran = True
            self.quiet_since = None
            return False
        if self.quiet_since is None:
            self.quiet_since = now
        if self.ran:
            if now - self.quiet_since < TABLE_SETTLE_SECONDS:
                return False
        elif now - self.since < (TABLE_NO_LOCK_SECONDS if self.setup.get("executing") else TABLE_SETTLE_SECONDS):
            return False
        return not self.quiet()  # the light just went on / off: the scene may still be setting it

    def _conditions_unmet(self, on) -> bool:
        """Power off, or a "must be on / off" switch not as it should be (the reason kept for the
        log at the window's end)."""
        if on(self.setup.get("supply")) is False:
            self.why = "power cut"
            return True
        not_on = sum(1 for ref in self.setup.get("needOn", []) if on(ref) is not True)
        not_off = sum(1 for ref in self.setup.get("needOff", []) if on(ref) is not False)
        if not_on or not_off:
            self.why = f"{not_on} of the switches that must be on are not, {not_off} that must be off are not"
            return True
        return False

    async def _set_look(self, plug_session, light, look, name) -> None:
        try:
            done = await self.plugs.apply_look(plug_session, light, look)
            self.look_set_at = time.monotonic()
            LOG.info("Table light: %s", f"set to {name}" if done else f"off, {name} not set")
        except KeyError:
            if light not in self.plugs.lights:
                LOG.info("Table light: %s not set: the light is not known yet (not found on the network)", name)
            else:
                LOG.info("Table light: no look saved for %s", name)
        except Exception as exc:
            LOG.warning("Table light: %s failed: %s", name, exc)

    async def run(self, session, plug_session) -> None:
        if self.setup.get("light") and self._on_from():
            # Command only from the start (before the first network scan, which then skips it).
            self.plugs.no_read[self.setup["light"]] = lambda: self.light_on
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
            await self._rest()

    async def _rest(self) -> None:
        """Until the next look: TABLE_POLL_SECONDS, sooner when a new cover arrives or the glow
        asks to look again (a cover settling), so a new cover shows within a moment."""
        album = self.album
        wait = TABLE_POLL_SECONDS
        if album is not None and album.wake_at:
            wait = max(0.05, min(wait, album.wake_at - time.monotonic()))
            album.wake_at = 0.0
        changed = getattr(getattr(album, "np", None), "cover_changed", None)
        if changed is None:
            await asyncio.sleep(wait)
            return
        try:
            await asyncio.wait_for(changed.wait(), wait)
        except asyncio.TimeoutError:
            pass
        changed.clear()

    def _on_from(self) -> str:
        """The light whose on / off stands for this one's (album-lights.json "tableOnFrom")."""
        try:
            path = Path(self.args.lgtv_key_dir).expanduser() / "album-lights.json"
            mtime = path.stat().st_mtime
            cache = getattr(self, "on_from_cache", (None, None))
            if cache[0] != mtime:
                name = str(json.loads(path.read_text()).get("tableOnFrom") or "")
                if name != cache[1]:
                    LOG.info("Table light: on / off %s", f"from {name} (through Homebridge)" if name else "from the light")
                self.on_from_cache = (mtime, name)
            return self.on_from_cache[1]
        except (OSError, ValueError, AttributeError):
            return ""

    async def read_light(self, plug_session) -> None:
        """The light's on / off, for the Stream Decks (their night blackout)."""
        light = self.setup.get("light")
        if not light:
            self.light_on = None
            return
        if self.scene_busy:
            return  # no requests to the light while a scene sets it
        stand_in = self._on_from()
        if stand_in:
            self.plugs.no_read[light] = lambda: self.light_on
        else:
            self.plugs.no_read.pop(light, None)
        if stand_in:
            due, on = await self._on_from_stand_in(plug_session, stand_in)
        elif self.light_hb is not None:
            # Homebridge already reads it: no request to the light itself.
            due, on = True, self.light_hb
        else:
            due, on = await self._on_from_light(plug_session, light)
        if not due:
            return
        if on != self.light_on and on is not None:
            self._light_changed(light, on)
        self.light_on = on

    async def _on_from_stand_in(self, plug_session, stand_in):
        """Another light that goes on and off with it ("tableOnFrom" in album-lights.json), read
        through Homebridge: no request to this light at all. (due, on)"""
        if time.monotonic() - self.light_read_at < TABLE_POLL_SECONDS:
            return False, None
        self.light_read_at = time.monotonic()
        try:
            on = await self.plugs.homebridge_on(plug_session, stand_in)
        except Exception as exc:
            LOG.debug("Table light: %s not read: %s", stand_in, exc)
            on = None
        stand_id = self.plugs.light_named(stand_in)
        if on is False and self.album is not None and stand_id and (
                stand_id in self.album.darkened
                or stand_id in (getattr(self.album, "kept_dark", None) or {})
                or time.monotonic() - getattr(self.plugs, "own_onoff", {}).get(stand_id, float("-inf")) < TABLE_LIGHT_SECONDS + 5):
            # The album colours turned the stand-in off themselves (a cover dark below): the
            # Table is still on.
            on = True
        return True, on

    async def _on_from_light(self, plug_session, light):
        """Through Homebridge's Tapo bridge (no request to the light): every poll; else from the
        light itself, seldom. (due, on)"""
        every = TABLE_POLL_SECONDS if self.plugs.through_homebridge(light) else TABLE_LIGHT_SECONDS
        if time.monotonic() - self.light_read_at < every:
            return False, None
        self.light_read_at = time.monotonic()
        try:
            on = await self.plugs.light_is_on(plug_session, light)
            if on is False and self.plugs.through_homebridge(light) and \
                    time.monotonic() - getattr(self, "direct_check_at", float("-inf")) > TABLE_DIRECT_CHECK_SECONDS:
                on = await self._check_with_light(plug_session, light, on)
            elif on is False and getattr(self, "stale_on", None):
                on = True  # Homebridge still stale: the last direct reading stands
            elif on:
                self.stale_on = None
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            LOG.debug("Table light: state not read: %s", exc)
            on = None
        return True, on

    async def _check_with_light(self, plug_session, light, on):
        """Homebridge says off: checked with the light itself now and then (after a restart of
        the light, Homebridge's state can stay stale)."""
        self.direct_check_at = time.monotonic()
        direct = await self.plugs.light_is_on_direct(plug_session, light)
        if direct != on:
            if not getattr(self, "stale_logged", False):
                LOG.info("Table light: Homebridge shows it off, the light says on: going by the light")
                self.stale_logged = True
            on = direct
        self.stale_on = direct
        return on

    def _light_changed(self, light, on: bool) -> None:
        LOG.info("Table light: %s%s", "on" if on else "off", "" if self.light_hb is None else " (from Homebridge)")
        if self.light_on is not None:
            self.light_changed_at = time.monotonic()
            own = getattr(self.plugs, "own_onoff", {}).get(light, float("-inf"))
            # Only switching it off counts (on from outside: the glow simply takes it).
            if not on and time.monotonic() - own > TABLE_LIGHT_SECONDS + 5 and self.album is not None:
                # Switched from outside (the Home app, a switch, an automation): the album
                # colours leave it to that until the next song.
                self.album.pause("the light was switched from outside", until_next_song=True)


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

    def _rule(self, base, states, light: str = "") -> dict:
        # Built on a saved segment effect (the L930 refuses a rule without its effect id: -1008)
        # when the look before has none (the light was off, or is command-only and not read).
        rule = dict((base or {}).get("segment_effect") or self.plugs.segment_template(light, "") or {})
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
        done = await self.plugs.apply_segments(plug_session, light, self._rule(self.base, states, light),
                                               switched_on=self.base is None)
        if not done and not getattr(self, "not_shown_logged", False):
            LOG.info("Table light: power spot not shown (the light reads as off)")
        self.not_shown_logged = not done
        return done

    async def _restore(self, plug_session, light, table) -> None:
        if table.album_scene and (table.look_set_at > self.green_from_look or (self.base or {}).get("commandOnly")):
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
ALBUM_MIN_GAP_SECONDS = 1.0  # at most one change to the light this often
ALBUM_SIZE = 48  # the cover is read at this size (pixels a side)
ALBUM_DRIFT_SECONDS = 4  # the gradient's slow sway: one small step this often
ALBUM_DRIFT_SWING = 0.12  # how far it sways (of the desk's width), either way
ALBUM_MOTION = False  # the glow moves (sway, wave, eased changes); off: still, a new cover at once
ALBUM_DRIFT_PERIOD = 120  # seconds for a full swing back and forth


def _is_apple_music(app_id) -> bool:
    app = (app_id or "").lower()
    return app.startswith("com.apple.") and "music" in app


# The colours themselves come from the glow helper (tools/glow-helper, its own process): the cover
# goes to it over a Unix socket and the segment states and light colours come back.
GLOW_SOCKET = "glow.sock"  # in the helper's folder
GLOW_TIMEOUT = 10  # seconds for the engine to read a new cover
GLOW_RETRY_SECONDS = 10  # after the engine did not answer, wait this long before asking again
GLOW_CHECK_SECONDS = 5  # how often a showing glow asks whether the engine or the desk files changed
EXTRA_LEVEL = 1.0  # the other lights (table front, Footwell): this share of full brightness unless set
ALBUM_STRIP_BRIGHTNESS = 100  # the Table strip's own brightness during the glow: full (segments dim only for effects)


PC_ON_WATTS = 30  # the PC's plug drawing this much: the PC is on (less: shut down or asleep)
OPENRGB_TIMEOUT = 3  # seconds to reach the PC's OpenRGB server (it is not there while the PC sleeps)
OPENRGB_WATCH_SECONDS = 10  # while the glow shows: how often to look for an effect started over it
OPENRGB_RETRY_SECONDS = 30  # after it did not answer, wait this long before trying again


class OpenRgbGlow:
    """The PC's RGB (OpenRGB's SDK server) taking the album glow's colour for the PC light.

    album-lights.json: {"openrgb": {"host": "<PC address>", "port": 6742, "name": "PC",
    "devices": ["corsair", ..]}} (name: the light's name in "extra", default PC; devices: only
    those whose name contains one of these, default all) and an "extra" entry with that name
    (with "translator": "screen" for the cover's own hue). Needs `pip install openrgb-python`
    in the helper's Python. Effects running in OpenRGB's Effects plugin are stopped while the
    glow shows (they would paint over it; a scene can start them again, so it is checked) and
    started again afterwards; each zone's colours from before the glow are put back too (kept in
    pc-look.json; loading an OpenRGB profile over the network changes nothing).
    """

    def __init__(self, extra_file: Path) -> None:
        self.extra_file = extra_file
        self.look_file = extra_file.parent / "pc-look.json"  # the look before the glow, across restarts
        self.saved = self._load_look()  # [(device name, active mode index, {zone: colours})] before the glow
        self.retry_at = 0.0
        self.warned = None  # the last problem logged (so it is logged once)
        self.effects_file = extra_file.parent / "pc-effects.json"  # effects the glow stopped
        try:
            self.stopped = list(json.loads(self.effects_file.read_text()))
        except (OSError, ValueError, TypeError):
            self.stopped = []
        self.last = None  # (rgb, leds) last painted, to paint again over an effect
        self.watched_at = 0.0
        self.last_decision = None
        self.pending = None  # (decision, leds) not sent while the PC was off: sent once it is on
        self.power = None  # async () -> True / False / None: the PC on, from its plug's watts
        self.was_on = None

    def config(self):
        try:
            conf = json.loads(self.extra_file.read_text()).get("openrgb")
        except (OSError, ValueError, AttributeError):
            return None
        return conf if isinstance(conf, dict) and conf.get("host") else None

    def _load_look(self):
        try:
            return [(n, int(m), {z: [tuple(c) for c in cs] for z, cs in zones.items()})
                    for n, m, zones in json.loads(self.look_file.read_text())]
        except (OSError, ValueError, TypeError):
            return None

    def _keep_look(self) -> None:
        try:
            if self.saved is None:
                self.look_file.unlink(missing_ok=True)
            else:
                self.look_file.write_text(json.dumps(self.saved))
        except OSError as exc:
            LOG.debug("PC glow: look not kept: %s", exc)

    def name(self) -> str:
        return str((self.config() or {}).get("name") or "PC").lower()

    def _warn(self, text: str) -> None:
        if text != self.warned:
            self.warned = text
            LOG.warning("PC glow: %s", text)

    def _devices(self, client, conf: dict) -> list:
        wanted = [str(w).lower() for w in conf.get("devices") or []]
        return [d for d in client.devices if not wanted or any(w in d.name.lower() for w in wanted)]

    def _connect(self, conf: dict):
        from openrgb import OpenRGBClient  # pip install openrgb-python

        return OpenRGBClient(address=str(conf["host"]), port=int(conf.get("port", 6742)), name="Now Playing helper")

    def _keep_stopped(self) -> None:
        try:
            if self.stopped:
                self.effects_file.write_text(json.dumps(self.stopped))
            else:
                self.effects_file.unlink(missing_ok=True)
        except OSError as exc:
            LOG.debug("PC glow: stopped effects not kept: %s", exc)

    @staticmethod
    def _effects_plugin(client):
        for plugin in getattr(client, "plugins", None) or []:
            if hasattr(plugin, "effects") and hasattr(plugin, "stop_effect"):
                plugin.update()
                return plugin
        return None

    def _stop_effects(self, client) -> list:
        """Stops the Effects plugin's running effects (they paint over the glow); their names."""
        plugin = self._effects_plugin(client)
        if plugin is None:
            return []
        running = []
        for e in plugin.effects:
            if e.enabled and e.name not in running:
                running.append(e.name)
        for name in running:
            plugin.stop_effect(name)
        # The plugin stops an effect by its name, only the first of that name: a second effect
        # with the same name keeps running (each needs a name of its own).
        plugin.update()
        twins = sorted({e.name for e in plugin.effects if e.enabled})
        self.stuck = set(twins)  # not stopped by name: the watch does not paint again for these
        if twins:
            self._warn("effects still running (another effect has the same name; give each its own "
                       "name in the Effects plugin): " + ", ".join(twins))
        if running:
            self.stopped = self.stopped + [n for n in running if n not in self.stopped]
            self._keep_stopped()
        return running

    def _paint(self, conf: dict, rgb: tuple, leds=None) -> None:
        from openrgb.utils import RGBColor

        client = self._connect(conf)
        try:
            try:
                running = self._stop_effects(client)
                if running:
                    LOG.info("PC glow: effects stopped for the glow: %s", ", ".join(running))
            except Exception as exc:
                LOG.info("PC glow: effects not checked: %s", exc)
            devices = self._devices(client, conf)
            if self.saved is None:
                self.saved = [(d.name, d.active_mode, {z.name: [(c.red, c.green, c.blue) for c in z.colors] for z in d.zones})
                              for d in devices]
                self._keep_look()
            colour = RGBColor(*rgb)
            for d in devices:
                if str(d.modes[d.active_mode].name).lower() != "direct":
                    try:
                        d.set_mode("direct")
                    except Exception:
                        pass  # a device without Direct keeps its mode; the colour is still sent
                # Zone by zone: a whole-device update reaches only the first zone on some boards
                # (a Gigabyte's ARGB headers kept their colours). A zone the glow engine mapped
                # LED by LED (the cover at each LED's place) takes those; LEDs it does not place
                # (past the fans) are off; a zone it does not map takes the one colour.
                zones = [z for z in d.zones if z.leds]
                for z in zones:
                    mapped = (leds or {}).get(z.name)
                    if mapped:
                        z.set_colors([RGBColor(*mapped.get(str(i), (0, 0, 0))) for i in range(len(z.leds))], fast=True)
                    else:
                        z.set_color(colour, fast=True)
                if not zones:
                    d.set_color(colour)
        finally:
            client.disconnect()

    def _put_back(self, conf: dict) -> None:
        from openrgb.utils import RGBColor

        client = self._connect(conf)
        try:
            for d in self._devices(client, conf):
                before = next((s for s in self.saved or [] if s[0] == d.name), None)
                if before is None:
                    continue
                _name, mode, zones = before
                try:
                    d.set_mode(mode)
                    if str(d.modes[mode].name).lower() in ("direct", "custom"):
                        for z in d.zones:
                            colours = zones.get(z.name) or []
                            if z.leds and len(colours) == len(z.leds):
                                z.set_colors([RGBColor(*c) for c in colours], fast=True)
                except Exception as exc:
                    LOG.info("PC glow: %s not put back: %s", d.name, exc)
            if self.stopped:
                try:
                    plugin = self._effects_plugin(client)
                    for name in self.stopped:
                        plugin.start_effect(name)
                    LOG.info("PC glow: effects started again: %s", ", ".join(self.stopped))
                except Exception as exc:
                    LOG.info("PC glow: effects not started again: %s", exc)
                self.stopped = []
                self._keep_stopped()
        finally:
            client.disconnect()

    async def _on(self):
        """Whether the PC is on (its plug, "power" in the openrgb settings; None: unknown)."""
        if self.power is None:
            return None
        try:
            on = await self.power()
        except Exception:
            return None
        if on is not None and on != self.was_on:
            LOG.info("PC glow: the PC is %s", "on" if on else "off (nothing sent to it)")
            self.was_on = on
        return on

    async def show(self, decision, leds=None) -> None:
        """The PC light's decision ({"hue", "sat", "brightness"} or {"off": why}) on the PC, with
        the engine's LED by LED colours ({zone: {index: [r, g, b]}}) where it maps them. Nothing
        is sent while the PC is off: it is sent once the PC is on (watch)."""
        conf = self.config()
        if not conf or not decision:
            return
        if await self._on() is False:
            self.pending, self.last = (decision, leds), None
            self.watched_at = time.monotonic()
            return
        self.pending = None
        if time.monotonic() < self.retry_at:
            return
        if "off" in decision:
            rgb = (0, 0, 0)
        else:
            import colorsys

            r, g, b = colorsys.hsv_to_rgb((int(decision["hue"]) % 360) / 360, int(decision["sat"]) / 100, int(decision["brightness"]) / 100)
            rgb = (round(r * 255), round(g * 255), round(b * 255))
        try:
            await asyncio.wait_for(asyncio.to_thread(self._paint, conf, rgb, leds), OPENRGB_TIMEOUT * 3)
            self.last = (rgb, leds)
            self.last_decision = (decision, leds)
            self.watched_at = time.monotonic()
            self.warned = None
            if leds:
                LOG.info("PC glow: %s", "; ".join(f"{z} {len(set(tuple(c) for c in v.values()))} colours" for z, v in leds.items()))
            else:
                LOG.info("PC glow: rgb %s", rgb)
        except ImportError:
            self.retry_at = time.monotonic() + 3600
            self._warn("openrgb-python is not installed (pip install openrgb-python)")
        except Exception as exc:
            self.retry_at = time.monotonic() + OPENRGB_RETRY_SECONDS
            self._warn(f"OpenRGB at {conf['host']} not reached ({exc or type(exc).__name__}); the PC keeps its look")

    def _effect_running(self, conf: dict) -> bool:
        client = self._connect(conf)
        try:
            plugin = self._effects_plugin(client)
            stuck = getattr(self, "stuck", set())
            on = [e.name for e in plugin.effects if e.enabled] if plugin else []
            # A same-named second effect keeps running whatever is sent: only count it once more
            # than were left running (a scene started one again).
            return any(on.count(n) > (1 if n in stuck else 0) for n in set(on))
        finally:
            client.disconnect()

    async def watch(self) -> None:
        """While the glow shows: an effect started since (a scene starts one) is stopped and the
        glow painted again (checked every OPENRGB_WATCH_SECONDS)."""
        conf = self.config()
        now = time.monotonic()
        if not conf or now - self.watched_at < OPENRGB_WATCH_SECONDS:
            return
        if self.pending is not None:
            # The glow not sent while the PC was off: sent now it is on.
            self.watched_at = now
            if await self._on() is not False:
                decision, leds = self.pending
                self.retry_at = 0.0
                await self.show(decision, leds)
            return
        if self.last is None or now < self.retry_at:
            return
        self.watched_at = now
        if await self._on() is False:
            self.pending, self.last = self.last_decision, None  # off now: sent again once it is on
            return
        try:
            running = await asyncio.wait_for(asyncio.to_thread(self._effect_running, conf), OPENRGB_TIMEOUT * 2)
        except Exception:
            return  # the PC asleep: the next paint tries again
        if running:
            LOG.info("PC glow: an effect started over the glow: stopping it, the glow again")
            rgb, leds = self.last
            try:
                await asyncio.wait_for(asyncio.to_thread(self._paint, conf, rgb, leds), OPENRGB_TIMEOUT * 3)
            except Exception as exc:
                LOG.info("PC glow: not painted again: %s", exc)

    async def hand_back(self) -> None:
        """The PC's lighting as it was before the glow."""
        conf, saved = self.config(), self.saved
        self.last = self.pending = None
        if not conf or (saved is None and not self.stopped):
            return
        if await self._on() is False:
            return  # the PC off: its look kept, put back after a later glow
        try:
            await asyncio.wait_for(asyncio.to_thread(self._put_back, conf), OPENRGB_TIMEOUT * 3)
            self.saved = None
            self._keep_look()
            LOG.info("PC glow: put back")
        except Exception as exc:
            self.saved = None  # no retry loop: the PC is a side light
            self._keep_look()
            LOG.warning("PC glow: not put back (%s)", exc or type(exc).__name__)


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
        self.wake_at = 0.0  # when the glow wants to look again (0: the usual poll)
        self.renders = {}  # artwork id -> the glow engine's answer for it
        self.glow_socket = folder / GLOW_SOCKET
        self.engine_retry_at = 0.0
        self.engine_down = False
        self.engine_stamp = None
        self.engine_checked = 0.0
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
        self.pc = OpenRgbGlow(self.extra_file)  # the PC's RGB, when album-lights.json has "openrgb"
        self.pc.power = self._pc_powered
        self.plug_session = None  # for reading the PC's plug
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

    def _song(self) -> str:
        """The track playing, as title | artist | album ("" when unknown)."""
        playing = getattr(self.np, "playing", None)
        if not playing:
            return ""
        return "|".join(str(getattr(playing, k, "") or "") for k in ("title", "artist", "album")).strip("|")

    def pause(self, why: str, until_next_song: bool = False) -> None:
        """Steps aside without touching the lights (a scene or someone else is setting them):
        the looks saved are dropped, so nothing is put back over theirs. Until the scene is set
        (or with until_next_song, until the next song)."""
        if until_next_song:
            self.paused_song = self._song() or "?"
        if self.active or until_next_song:
            LOG.info("Table light: album colours paused (%s)%s", why, " until the next song" if until_next_song else "")
        # Lights the glow turned off stay remembered (with their looks before it): the next glow
        # puts them back, and the Table's stand-in is not mistaken for switched off.
        dark = {k: self.saved[k] for k in self.darkened if self.saved.get(k) is not None}
        self.kept_dark = {**(getattr(self, "kept_dark", None) or {}), **dark}
        try:
            if self.kept_dark:
                self.dark_file.write_text(json.dumps({"looks": self.kept_dark}))
        except (OSError, TypeError, ValueError) as exc:
            LOG.debug("Table light: darkened lights not kept: %s", exc)
        self.active = False
        self.applied = None
        self.saved = {}
        self.darkened = set()
        self.paused_since = None

    async def _pc_powered(self):
        """The PC on: its plug ("power" in the openrgb settings, default "PC main") on and
        drawing at least PC_ON_WATTS ("onWatts"); None: no such plug, or not read."""
        conf = self.pc.config() or {}
        name = str(conf.get("power", "PC main")).lower()
        found = next((k for k, d in self.plugs.devices.items() if d["name"].lower() == name), None)
        if found is None or self.plug_session is None:
            return None
        r = await self.plugs.read(self.plug_session, found)
        if r.get("on") is False:
            return False
        watts = r.get("watts")
        return None if watts is None else watts >= float(conf.get("onWatts", PC_ON_WATTS))

    async def _hand_back(self, plug_session, table, why) -> None:
        if not self.active:
            return
        self.active = False
        self.applied = None
        light, scene = table.setup.get("light"), table.album_scene
        LOG.info("Table light: album colours off (%s)", why)
        await self.pc.hand_back()  # nothing else sets the PC, so it goes back whatever scene follows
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
                # The scene's look back on the Table: when its conditions hold, or the album
                # colours were only switched off (the scene is still as it was).
                if light_id == light and scene and (table.album_gate or getattr(table, "album_switch_was", None) is False):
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
            await self._test_off(plug_session, table, light)
            return False
        if text == self.test_shown:
            return True
        try:
            test = json.loads(text)
        except ValueError:
            return True
        pattern = test.get("pattern")
        make = {"blocks": self._test_blocks, "markers": self._test_markers, "rainbow": self._test_rainbow,
                "spots": self._test_spots, "legs": self._test_legs, "split": self._test_split}.get(pattern)
        if make is None:
            return True
        rule = {**self._rule(light, table.album_scene, make(test), "Calibration"), "brightness": 100}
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

    async def _test_off(self, plug_session, table, light) -> None:
        """strip-test.json gone: the scene's look back (once)."""
        if self.test_shown is None:
            return
        self.test_shown = None
        LOG.info("Table light: test pattern off")
        scene = table.album_scene
        if scene:
            try:
                await self.plugs.apply_look(plug_session, light, scene)
            except Exception as exc:
                LOG.warning("Table light: scene look not set back: %s", exc)

    def _test_blocks(self, test) -> list:
        """10 blocks of 5: red, orange, yellow, green, cyan, blue, purple, magenta, pink, white;
        the first segment white and the last off mark the start and the end."""
        blocks = [(0, 100), (30, 100), (60, 100), (120, 100), (180, 100), (220, 100), (270, 100), (300, 100), (330, 60), (0, 0)]
        states = []
        for seg in range(STRIP_SEGMENTS):
            hue, sat = blocks[min(seg // 5, 9)]
            states.append([hue, sat, 100, 0])
        states[0] = [0, 0, 100, 0]
        states[-1] = [0, 0, 1, 0]
        return states

    def _test_markers(self, test) -> list:
        """The listed segments white, the rest dim blue."""
        marked = {int(s) for s in test.get("segments", [])}
        return [[0, 0, 100, 0] if seg in marked else [230, 100, 8, 0] for seg in range(STRIP_SEGMENTS)]

    def _test_rainbow(self, test) -> list:
        """Red to violet across the visible segments, left to right from the seat (the map)."""
        positions = self._positions()
        if positions:
            palette = {seg: round(300 * min(1, max(0, x))) for seg, x in positions.items()}
        else:
            palette = {}
            for order in self._rows():
                palette.update({seg: round(300 * i / max(1, len(order) - 1)) for i, seg in enumerate(order)})
        return [[palette.get(seg, 0), 100 if seg in palette else 0, 100 if seg in palette else 1, 0] for seg in range(STRIP_SEGMENTS)]

    def _test_spots(self, test) -> list:
        """Single segments in their own colours ({"spots": {"6": [hue, sat], ..}}), the rest off."""
        spots = {int(k): v for k, v in (test.get("spots") or {}).items()}
        return [[spots[seg][0], spots[seg][1], 100, 0] if seg in spots else [0, 0, 0, 0] for seg in range(STRIP_SEGMENTS)]

    def _test_legs(self, test) -> list:
        """The legs only, red at the top to violet at the floor (the map's heights); the rest off."""
        heights = self._heights()
        return [[round(300 * heights[seg]), 100, 100, 0] if seg in heights else [0, 0, 0, 0] for seg in range(STRIP_SEGMENTS)]

    def _test_split(self, test) -> list:
        """Each run's left half red, its right half white (as seen from the seat)."""
        colour = {}
        for seg, x in self._positions().items():
            colour[seg] = [0, 100, 100, 0] if x < 0.5 else [0, 0, 100, 0]
        for order in [] if colour else self._rows():
            half = len(order) // 2
            colour.update({seg: [0, 100, 100, 0] if i < half else [0, 0, 100, 0] for i, seg in enumerate(order)})
        return [colour.get(seg, [0, 0, 1, 0]) for seg in range(STRIP_SEGMENTS)]

    async def _engine(self, method: str, path: str, data: bytes = None):
        """A call to the glow engine (raises when it does not answer)."""
        connector = UnixConnector(path=str(self.glow_socket))
        async with ClientSession(connector=connector, timeout=ClientTimeout(total=GLOW_TIMEOUT)) as session:
            async with session.request(method, f"http://glow{path}", data=data) as resp:
                if resp.status != 200:
                    raise RuntimeError(f"engine answered {resp.status}: {(await resp.text())[:200]}")
                return await resp.json()

    async def _render(self, cover, data: bytes, now: float):
        """The engine's glow for this cover (kept per cover), or None while it is not there."""
        out = self.renders.get(cover)
        if out is not None:
            return out
        if now < self.engine_retry_at:
            return None
        try:
            out = await self._engine("POST", "/render", data)
        except Exception as exc:
            self.engine_retry_at = now + GLOW_RETRY_SECONDS
            if not self.engine_down:
                self.engine_down = True
                LOG.warning("Table light: glow engine not answering (%s); the light keeps its look", exc or type(exc).__name__)
            return None
        if self.engine_down:
            self.engine_down = False
            LOG.info("Table light: glow engine back")
        if len(self.renders) > 50:
            self.renders.clear()
        self.renders[cover] = out
        self.engine_stamp = out.get("stamp")
        return out

    async def _check_engine(self, now: float) -> None:
        """A new engine file or changed desk files: the showing cover is drawn again."""
        if now - self.engine_checked < GLOW_CHECK_SECONDS:
            return
        self.engine_checked = now
        try:
            stamp = (await self._engine("GET", "/health")).get("stamp")
        except Exception:
            return
        if stamp and self.engine_stamp and stamp != self.engine_stamp:
            LOG.info("Table light: glow engine or desk changed: drawing the cover again")
            self.renders.clear()
            self.applied = None
        self.engine_stamp = stamp or self.engine_stamp

    async def step(self, plug_session, table) -> None:
        """One pass: the glow follows the cover playing, or hands the lights back."""
        self.plug_session = plug_session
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
        if self._paused_until_next_song():
            return
        if not await self._may_glow(plug_session, table, now):
            return
        cover = st.artwork_id
        if not await self._cover_due(cover, light, now):
            return
        out = await self._render(cover, st.artwork[0], now)
        if out is None:
            return
        self._log_pinned(out)
        states = out.get("states") or []
        self.sent_states = states
        if not states:
            self.applied = cover
            return
        self.last_change = now
        extras = self._extras()
        if not self.active:
            await self._save_all_looks(plug_session, table, light, extras)
        else:
            await self._save_new_looks(plug_session, extras)
        await self._send(plug_session, table, light, cover, out, extras)

    def _paused_until_next_song(self) -> bool:
        """Switched off from outside: the glow waits for the next song."""
        paused_song = getattr(self, "paused_song", None)
        if paused_song is None:
            return False
        song = self._song()
        if song and song != paused_song:
            self.paused_song = None
            LOG.info("Table light: album colours back (next song)")
            return False
        return True

    async def _may_glow(self, plug_session, table, now) -> bool:
        """Whether the glow may show this cover now; when not, the lights handed back (or the
        glow paused) as the reason calls for."""
        st = self.np
        music = _is_apple_music(st.app_id)
        playing = bool(st.playing and st.playing.device_state == DeviceState.Playing)
        self._log_held(table, music, playing)
        if not table.album_gate and getattr(table, "album_switch_was", None) is not False:
            # The look's conditions not met (or the FP2 off state on): nothing at all for the
            # glow, not even putting lights back (whatever holds the scene sets them).
            if self.active:
                self.pause("conditions not met: " + (getattr(table, "gate_why", "") or "the scene look first"))
            return False
        if not table.album_gate or not music or table.light_on is False:
            self.paused_since = None
            await self._hand_back(plug_session, table, "conditions" if not table.album_gate else "not Apple Music" if not music else "light off")
            return False
        if not playing:
            await self._paused_hold(plug_session, table, now)
            return False
        self.paused_since = None
        return not self._waiting(table)

    def _log_held(self, table, music: bool, playing: bool) -> None:
        held = ((f"conditions: {getattr(table, 'gate_why', '') or 'the scene look first'}") if not table.album_gate else "not Apple Music" if not music
                else "light off" if table.light_on is False else "not playing" if not playing else None)
        if held != self.held_logged:
            self.held_logged = held
            if held:
                LOG.info("Table light: album colours held (%s; app %s)", held, self.np.app_id)

    async def _paused_hold(self, plug_session, table, now) -> None:
        """Paused: the album colours stay a while, then the scene's look."""
        if self.active:
            if self.paused_since is None:
                self.paused_since = now
            elif now - self.paused_since > ALBUM_HOLD_SECONDS:
                self.paused_since = None
                await self._hand_back(plug_session, table, "paused")

    def _waiting(self, table):
        """What the glow waits for (a cover, the light's state), logged once; None: nothing."""
        st = self.np
        waiting = ("no cover yet" if not st.artwork or not st.artwork_id
                   else f"light is {table.light_on}" if table.light_on is not True else None)
        if waiting != self.waiting_logged:
            self.waiting_logged = waiting
            if waiting:
                LOG.info("Table light: album colours waiting (%s)", waiting)
        return waiting

    async def _cover_due(self, cover, light, now) -> bool:
        """Whether to draw this cover now: a new one that has stayed a moment, not too soon after
        the last change. The cover already showing: the engine and the PC watched instead."""
        if cover != self.cover_seen:
            self.cover_seen, self.cover_since = cover, now
        if cover == self.applied and self.active:
            await self._check_engine(now)
            await self.pc.watch()
            return False
        if now - self.cover_since < ALBUM_SETTLE_SECONDS:
            self.wake_at = self.cover_since + ALBUM_SETTLE_SECONDS
            return False
        if now - self.last_change < ALBUM_MIN_GAP_SECONDS:
            self.wake_at = self.last_change + ALBUM_MIN_GAP_SECONDS
            return False
        return light in self.plugs.lights  # just started: the lights not found yet (all of them go together once they are)

    def _log_pinned(self, out) -> None:
        pinned = out.get("pinned") or []
        if pinned and pinned != self.pinned_logged:
            self.pinned_logged = pinned
            under = out.get("under") or ["?", "?"]
            LOG.info("Table light: at %s; under the desk h%s s%s",
                     ", ".join(f"{c['place']} h{c['hue']}" + (f" s{c['sat']}" if "sat" in c else "") for c in pinned), under[0], under[1])

    async def _save_all_looks(self, plug_session, table, light, extras) -> None:
        """The glow starting: what every light looks like now, to put back afterwards."""
        self.active_scene = table.album_scene
        self.saved = {}
        ids = [light] + [e[0] for e in extras]
        looks = await asyncio.gather(*(self.plugs.snapshot(plug_session, i) for i in ids), return_exceptions=True)
        for light_id, look in zip(ids, looks):
            if isinstance(look, Exception):
                LOG.info("Table light: %s look not read: %s", light_id, look)
            else:
                self.saved[light_id] = look
            if self.saved.get(light_id) is None and light_id in self.kept_dark:
                # Off only because the glow turned it off (before a restart): its look then.
                self.saved[light_id] = self.kept_dark[light_id]
                self.darkened.add(light_id)
                self._keep_dark()
        self.kept_dark = {}

    async def _save_new_looks(self, plug_session, extras) -> None:
        """A light off when the glow started (or added to the list since), switched on later:
        its look now, so the glow takes it in and puts it back afterwards."""
        for light_id in [e[0] for e in extras]:
            if self.saved.get(light_id) is None and light_id not in self.darkened:
                try:
                    self.saved[light_id] = await self.plugs.snapshot(plug_session, light_id)
                except Exception as exc:
                    LOG.info("Table light: %s look not read: %s", light_id, exc)

    async def _send(self, plug_session, table, light, cover, out, extras) -> None:
        """Every light at once (the strip, the PC and the other lights together), not one after
        another."""
        decisions = out.get("lights") or {}

        async def pc():
            await self.pc.show(decisions.get(self.pc.name()), out.get("pc"))

        started = time.monotonic()
        await asyncio.gather(self._glow_strip(plug_session, table, light, cover, out), pc(),
                             *(self._glow_extra(plug_session, e[0], decisions) for e in extras))
        LOG.info("Table light: glow sent to %d lights in %.1f s", 1 + len(extras), time.monotonic() - started)

    async def _glow_strip(self, plug_session, table, light, cover, out) -> None:
        states = out.get("states") or []
        palette = out.get("palette") or []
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

    async def _glow_extra(self, plug_session, light_id, decisions) -> None:
        """One of the other lights: the engine's colour for it, off for a dark cover, or left
        alone (it was off when the glow started)."""
        name = self.plugs.lights.get(light_id, {}).get("name", light_id)
        if self.saved.get(light_id) is None:
            LOG.info("Table light: %s left alone (it was off)", name)
            return  # it was off: left alone
        d = decisions.get(str(name).lower())
        if not d:
            return
        if "off" in d:
            if light_id not in self.darkened:
                try:
                    await self.plugs.set_light_on(plug_session, light_id, False)
                    self.darkened.add(light_id)
                    self._keep_dark()
                    LOG.info("Table light: %s off (%s)", name, d["off"])
                except Exception as exc:
                    LOG.info("Table light: %s not turned off: %s", name, exc)
            return
        try:
            if light_id in self.darkened:
                await self.plugs.set_light_on(plug_session, light_id, True)
                self.darkened.discard(light_id)
                self._keep_dark()
            done = await self.plugs.set_colour(plug_session, light_id, int(d["hue"]), int(d["sat"]), int(d["brightness"]))
            LOG.info("Table light: %s %s", name, f"h{d['hue']} s{d['sat']}" if done else "off, not set")
        except Exception as exc:
            LOG.info("Table light: %s colour not set: %s", name, exc)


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


TAPO_MIN_GAP = 0.3  # seconds between two requests to the same Tapo device
TAPO_REST_MIN, TAPO_REST_MAX = 30, 300  # a device not answering is left alone this long (doubling)


class TapoPlug:
    """A Tapo device spoken to over KLAP, its local protocol, with the Tapo account login."""

    def __init__(self, host: str, auth_hash: bytes) -> None:
        self.host = host
        self.auth = auth_hash
        self.key = None
        self.lock = asyncio.Lock()
        self.today = (float("-inf"), None)  # (time read, kWh today)
        self.last_call = float("-inf")
        self.rest_until = float("-inf")  # not answering: no requests until then
        self.rest_for = 0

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
            # Not answering lately: left alone for a while (retries would only load it more).
            if time.monotonic() < self.rest_until:
                raise PlugError(f"not answering, resting {round(self.rest_until - time.monotonic())} s")
            # One request at a time, a short gap between them: Tapo lights hang when flooded.
            gap = TAPO_MIN_GAP - (time.monotonic() - self.last_call)
            if gap > 0:
                await asyncio.sleep(gap)
            try:
                result = await self._call(session, method, params)
                if self.rest_for:
                    LOG.info("Tapo %s answering again", self.host)
                self.rest_for = 0
                return result
            except (asyncio.TimeoutError, OSError, ClientError) as exc:
                self.rest_for = min(TAPO_REST_MAX, max(TAPO_REST_MIN, self.rest_for * 2))
                self.rest_until = time.monotonic() + self.rest_for
                self.key = None
                LOG.info("Tapo %s not answering (%s): left alone %d s", self.host, type(exc).__name__, self.rest_for)
                raise PlugError("not answering") from exc
            finally:
                self.last_call = time.monotonic()

    async def _call(self, session, method: str, params: dict | None = None) -> dict:
        if True:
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


HAP_LIGHTS_SECONDS = 300  # how often the lights on Homebridge's Tapo bridge are looked up again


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
        # Command-only lights: never read (no status, no look, no probe), only sent commands;
        # id -> a function giving its on / off from elsewhere (the Table: the table front).
        self.no_read = {}
        self.looks_file = Path(args.lgtv_key_dir).expanduser() / "light-looks.json"

    def _remembered_lights(self) -> dict:
        try:
            return json.loads((Path(self.args.lgtv_key_dir).expanduser() / "known-lights.json").read_text())
        except (OSError, ValueError):
            return {}

    def _remember_lights(self) -> None:
        """The lights found, so a command-only light needs no probe after a restart."""
        data = {k: {"name": v["name"], "model": v.get("model"), "host": v["plug"].host} for k, v in self.lights.items()}
        try:
            (Path(self.args.lgtv_key_dir).expanduser() / "known-lights.json").write_text(json.dumps(data))
        except OSError:
            pass

    def no_read_on(self, light_id: str):
        """A command-only light's on / off, from its stand-in (None: not command-only or unknown)."""
        fn = self.no_read.get(light_id)
        return fn() if fn else None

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
        """Finds the plugs, hubs and lights: Tapo on the network, Tuya, WiZ and Homebridge from
        config.json."""
        async with self.scan_lock:
            config = self._config()
            found = {}
            subnet = self.args.power_subnet or local_subnet()
            hosts = [str(ip) for ip in ipaddress.ip_network(subnet, strict=False).hosts()]
            login = self._tapo_login(config)
            if login:
                hosts = await self._scan_tapo(session, login, hosts, found)
            else:
                LOG.info("No Tapo login (Tapo platform in config.json or $TAPO_USERNAME/$TAPO_PASSWORD): Tapo plugs skipped")
            await self._scan_tuya(config, hosts, found)
            await self._scan_wiz(config, found)
            await self._scan_homebridge(session, config, found)
            self.devices = found
            self.scanned_at = time.time()
            LOG.info("Plugs found: %s", ", ".join(f"{d['name']} ({d['kind']})" for d in found.values()) or "none")

    async def _scan_tapo(self, session, login, hosts, found) -> list:
        """Tapo: any host that answers the KLAP handshake with the account login. Plugs go into
        found, hubs and lights into self.hubs and self.lights. Returns the hosts left for the
        other scans (a command-only light's host is never probed)."""
        auth = _sha256(hashlib.sha1(login[0].encode()).digest(), hashlib.sha1(login[1].encode()).digest())
        known = {d["plug"].host: d["plug"] for d in self.devices.values() if isinstance(d["plug"], TapoPlug)}
        known.update({h["plug"].host: h["plug"] for h in self.hubs.values()})
        known.update({light["plug"].host: light["plug"] for light in self.lights.values()})
        hubs = {}
        lights, quiet_hosts = self._command_only_lights(known, auth)
        hosts = [h for h in hosts if h not in quiet_hosts]
        probes = (self._probe_tapo(session, known.get(h) or TapoPlug(h, auth), hubs, lights)
                  for h in await open_hosts(hosts, 80))
        for result in await asyncio.gather(*probes):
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
        self._remember_lights()
        if lights:
            LOG.info("Tapo lights: %s", ", ".join(f"{l['name']} ({l['model']})" for l in lights.values()))
        return hosts

    def _command_only_lights(self, known, auth):
        """Command-only lights (the Table): never probed; known from before (this run or the
        last one, known-lights.json). ({id: light}, their hosts)"""
        remembered = self._remembered_lights()
        lights, quiet_hosts = {}, set()
        for key in self.no_read:
            entry = self.lights.get(key) or remembered.get(key)
            if entry:
                host = entry["plug"].host if "plug" in entry else entry["host"]
                plug = known.get(host) or TapoPlug(host, auth)
                lights[key] = {"name": entry["name"], "model": entry.get("model"), "plug": plug}
                quiet_hosts.add(host)
        return lights, quiet_hosts

    async def _probe_tapo(self, session, plug, hubs, lights):
        """One host: a hub or a light (into hubs / lights), or a plug that measures power
        ((id, device)), or None."""
        try:
            info = await plug.call(session, "get_device_info")
        except Exception:
            return None
        try:
            name = base64.b64decode(info.get("nickname", "")).decode()
        except ValueError:
            name = info.get("nickname") or ""
        name = name or f"Tapo {info.get('model')}"
        mac = re.sub(r"[^0-9a-f]", "", str(info.get("mac", plug.host)).lower())
        if "HUB" in str(info.get("type", "")).upper():
            hubs[f"tapo:{mac}"] = {"name": name, "plug": plug}
            return None
        if "BULB" in str(info.get("type", "")).upper():
            lights[f"tapo:{mac}"] = {"name": name, "model": info.get("model"), "plug": plug}
            return None
        try:
            await plug.call(session, "get_energy_usage")  # only plugs that measure power
        except Exception:
            return None
        return f"tapo:{mac}", {"name": name, "kind": "Tapo", "model": info.get("model"), "plug": plug}

    async def _scan_tuya(self, config, hosts, found) -> None:
        """Tuya: TuyaLan devices with power DPs; an address that is not configured is found by
        asking each host with the Tuya port open, since only the right key gets an answer."""
        tuya = []
        for platform in self._platforms(config, "TuyaLan"):
            for conf in platform.get("devices", []):
                if conf.get("id") and conf.get("key") and (conf.get("wattsId") or conf.get("voltsId") or conf.get("ampsId")):
                    old = self.devices.get(f"tuya:{conf['id']}")
                    plug = TuyaPlug(conf)
                    plug.ip = plug.ip or (old["plug"].ip if old else None)
                    tuya.append(plug)
        if not tuya:
            return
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

    async def _scan_wiz(self, config, found) -> None:
        """WiZ: the configured hosts that are sockets."""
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

    async def _scan_homebridge(self, session, config, found) -> None:
        """Homebridge accessories with Eve power characteristics, on the bridges in config.json."""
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

    # Lights through Homebridge: its Tapo bridge already talks to them, so the helper does not
    # add a second writer. Light strips with segments (L93x) stay direct (their segments and
    # effects are not in HomeKit), but their on / off is read through Homebridge too.

    async def _hap_map(self, session) -> dict:
        """Light name (lower case) -> {"key": "host:port", "aid", "on", "hue", "sat", "bri"} from
        Homebridge's Tapo bridges (re-read every HAP_LIGHTS_SECONDS)."""
        cached = getattr(self, "hap_lights", None)
        if cached and time.monotonic() - cached[0] < HAP_LIGHTS_SECONDS:
            return cached[1]
        out = {}
        ports = []
        for platform in self._config().get("platforms", []):
            port = (platform.get("_bridge") or {}).get("port")
            if port and "tapo" in str(platform.get("platform", "")).lower():
                ports.append(int(port))
        for port in ports:
            try:
                data = await self.hap.accessories(session, "127.0.0.1", port)
            except Exception as exc:
                LOG.debug("Lights through Homebridge: bridge %s not read: %s", port, exc)
                continue
            for accessory in data.get("accessories", []):
                name, entry = "", None
                for service in accessory.get("services", []):
                    chars = {_short_type(c.get("type")): c for c in service.get("characteristics", [])}
                    if "23" in chars and chars["23"].get("value"):
                        name = name or str(chars["23"]["value"]).strip().lower()
                    if _short_type(service.get("type")) == "43" and "25" in chars:
                        entry = {"key": f"127.0.0.1:{port}", "aid": accessory.get("aid"),
                                 **{k: chars[t]["iid"] for k, t in (("on", "25"), ("hue", "13"), ("sat", "2F"), ("bri", "8")) if t in chars}}
                if name and entry:
                    out[name] = entry
        if out != (cached[1] if cached else None):
            LOG.info("Lights through Homebridge: %s", ", ".join(sorted(out)) or "none found")
        self.hap_lights = (time.monotonic(), out)
        return out

    def _hb_name(self, name: str) -> str:
        """A light's name in Homebridge (album-lights.json "homebridgeNames" maps differing ones)."""
        try:
            names = json.loads((Path(self.args.lgtv_key_dir).expanduser() / "album-lights.json").read_text()).get("homebridgeNames") or {}
        except (OSError, ValueError, AttributeError):
            names = {}
        names = {str(k).strip().lower(): str(v).strip().lower() for k, v in names.items()}
        return names.get(name.strip().lower(), name.strip().lower())

    async def _hap_light(self, session, light_id: str):
        light = self.lights.get(light_id)
        if not light:
            return None
        return (await self._hap_map(session)).get(self._hb_name(light["name"]))

    @staticmethod
    def _direct(light: dict) -> bool:
        """A strip with segments: its looks are set directly (not through Homebridge)."""
        return str(light.get("model", "")).upper().startswith("L93")

    async def _hap_values(self, session, entry: dict) -> dict:
        host, _, port = entry["key"].rpartition(":")
        data = await self.hap.accessories(session, host, int(port))
        values = {}
        for accessory in data.get("accessories", []):
            if accessory.get("aid") != entry["aid"]:
                continue
            for service in accessory.get("services", []):
                for c in service.get("characteristics", []):
                    for k in ("on", "hue", "sat", "bri"):
                        if entry.get(k) == c.get("iid"):
                            values[k] = c.get("value")
        return values

    async def _hap_put(self, session, entry: dict, values: dict) -> None:
        pin = homebridge_pin(self.args)
        if not pin:
            raise PlugError("no bridge PIN")
        body = {"characteristics": [{"aid": entry["aid"], "iid": entry[k], "value": v}
                                    for k, v in values.items() if entry.get(k) is not None]}
        async with session.put(f"http://{entry['key']}/characteristics", json=body,
                               headers={"Authorization": pin}) as response:
            if response.status not in (200, 204, 207):
                raise PlugError(f"Homebridge refused the change ({response.status})")
        self.hap.cache.pop(entry["key"], None)  # the next read sees it

    async def homebridge_on(self, session, name: str):
        """A light's on / off through Homebridge, by its name there (None when not found)."""
        entry = (await self._hap_map(session)).get(name.strip().lower())
        if not entry:
            return None
        on = (await self._hap_values(session, entry)).get("on")
        return None if on is None else bool(on)

    def through_homebridge(self, light_id: str) -> bool:
        """Whether this light's on / off is read through Homebridge (as last found)."""
        light = self.lights.get(light_id)
        cached = getattr(self, "hap_lights", None)
        return bool(light and cached and self._hb_name(light["name"]) in cached[1])

    async def light_is_on(self, session, light_id: str) -> bool:
        """Whether the light is on now (KeyError: no such light)."""
        if light_id in self.no_read:
            return bool(self.no_read_on(light_id))
        entry = await self._hap_light(session, light_id)
        if entry:
            values = await self._hap_values(session, entry)
            if values.get("on") is not None:
                return bool(values["on"])
        info = await self._light(light_id)["plug"].call(session, "get_device_info")
        return bool(info.get("device_on"))

    async def light_is_on_direct(self, session, light_id: str) -> bool:
        """Whether the light is on, from the light itself."""
        light = self._light(light_id)
        info = await light["plug"].call(session, "get_device_info")
        signal = (info.get("rssi"), info.get("signal_level"))
        if signal != light.get("signal_logged"):
            light["signal_logged"] = signal
            LOG.info("Light %s: Wi-Fi signal %s dBm (level %s of 3), on for %s s", light["name"],
                     signal[0], signal[1], info.get("on_time"))
        return bool(info.get("device_on"))

    async def snapshot(self, session, light_id: str):
        """The light's look now (None when it is off), as a saved look holds it."""
        light = self._light(light_id)
        if light_id in self.no_read:
            # Not read: put back afterwards as the scene's look.
            return {"commandOnly": True} if self.no_read_on(light_id) else None
        entry = None if self._direct(light) else await self._hap_light(session, light_id)
        if entry:
            values = await self._hap_values(session, entry)
            if not values.get("on"):
                return None
            return {"hap": {k: values[k] for k in ("hue", "sat", "bri") if values.get(k) is not None}}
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
        if not hasattr(self, "own_onoff"):
            self.own_onoff = {}
        self.own_onoff[light_id] = time.monotonic()  # the helper's own: not an outside change
        entry = await self._hap_light(session, light_id)
        if entry:
            await self._hap_put(session, entry, {"on": bool(on)})
            return
        await self._light(light_id)["plug"].call(session, "set_device_info", {"device_on": bool(on)})

    async def set_colour(self, session, light_id: str, hue: int, sat: int, brightness: int = None) -> bool:
        """One colour on a light that is on (its brightness kept unless given; an effect turned off)."""
        light = self._light(light_id)
        entry = None if self._direct(light) else await self._hap_light(session, light_id)
        if entry:
            if not (await self._hap_values(session, entry)).get("on"):
                return False
            values = {"hue": int(hue) % 360, "sat": max(0, min(100, int(sat)))}
            if brightness is not None:
                values["bri"] = max(1, min(100, int(brightness)))
            await self._hap_put(session, entry, values)
            return True
        plug = light["plug"]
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
        if saved.get("commandOnly"):
            return False  # nothing read, nothing to put back (the scene's look does that)
        if "hap" in saved:
            entry = await self._hap_light(session, light_id)
            if not entry or not (await self._hap_values(session, entry)).get("on"):
                return False
            await self._hap_put(session, entry, saved["hap"])
            return True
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

    async def apply_segments(self, session, light_id: str, rule: dict, switched_on: bool = False) -> bool:
        """switched_on: the caller has just turned the light on itself (its stand-in may still be
        off, as in a power cut that turned the desk's lights off): sent without the on check."""
        if light_id in self.no_read:
            if not switched_on and not self.no_read_on(light_id):
                return False
            await self._light(light_id)["plug"].call(session, "apply_segment_effect_rule", {**rule, "enable": 1})
            return True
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
        if light_id in self.no_read:
            # Command only: on / off from its stand-in, the look sent without reading the light.
            if not self.no_read_on(light_id):
                LOG.info("Light %s: off, look %s not set", light["name"], look)
                return False
            info = {}
        else:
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
                hub_sensors, stale = await self._hub_sensors(session, hub_id, hub)
                sensors += hub_sensors
                failed += stale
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

    async def _hub_sensors(self, session, hub_id, hub):
        """One hub's sensors, and whether they are stale (the hub not answering: its last list)."""
        try:
            children = await hub["plug"].children(session)
            self.hub_children[hub_id] = children
            stale = False
        except Exception as exc:
            LOG.warning("Tapo hub %s: %s", hub["name"], exc)
            children, stale = self.hub_children.get(hub_id, []), True
        sensors = []
        for child in children:
            sensor = await self._hub_sensor(session, hub, child, stale)
            if sensor:
                sensors.append(sensor)
        return sensors, stale

    async def _hub_sensor(self, session, hub, child, stale: bool):
        """A /sensors entry for one of a hub's devices, or None (buttons, IR remotes...)."""
        category = str(child.get("category", ""))
        if "temp-hmdt" in category:
            kind = "climate"
        elif "contact" in category:
            kind = "contact"
        elif "motion" in category:
            kind = "motion"
        else:
            return None
        try:
            name = base64.b64decode(child.get("nickname", "")).decode()
        except ValueError:
            name = child.get("nickname") or ""
        sensor_id = f"tapo:{child.get('device_id')}"
        if kind == "motion" and child.get("detected") and not stale:
            self.motion_seen[sensor_id] = time.time()
        if kind == "motion" and not stale:
            await self._motion_log(session, hub["plug"], sensor_id, child)
        return {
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


# YouTube covers ---------------------------------------------------------------
#
# The YouTube app sends the Apple TV no artwork and no video id. The video id comes from
# YouTube's "Watch on TV" link (the lounge API, as the phone app and iSponsorBlockTV use it),
# with a screen paired in iSponsorBlockTV; the cover is then the video's thumbnail. The helper
# joins as its own remote (its own device id, never the screen's), only while YouTube is the
# app playing, and never sends a goodbye: a goodbye, or a remote with the screen's id, drops
# iSponsorBlockTV's link too (seen 2026-12-14).

YOUTUBE_APP = "com.google.ios.youtube"
LOUNGE_API = "https://www.youtube.com/api/lounge"
YOUTUBE_REMOTE_NAME = "Stream Deck"
YOUTUBE_LEAVE_AFTER = 120  # seconds with YouTube not playing before the link is let go
YOUTUBE_RETRY = 30  # seconds between failed attempts
YOUTUBE_THUMBNAILS = ("maxresdefault", "mqdefault")  # 1280 x 720, else 320 x 180 (both 16:9)
YOUTUBE_KEPT = 30  # covers kept in memory
VIDEO_ID = re.compile(r"^[A-Za-z0-9_-]{11}$")
ISBTV_CONFIG = "~/Library/Application Support/iSponsorBlockTV/config.json"


def youtube_screen(path: str, name):
    """(name, screen id) of a YouTube screen paired in iSponsorBlockTV's config: the one named
    `name`, or the only one. None (and a log line) otherwise."""
    try:
        devices = json.loads(Path(path).expanduser().read_text()).get("devices") or []
    except FileNotFoundError:
        LOG.info("YouTube covers off: no iSponsorBlockTV config at %s", path)
        return None
    except Exception as exc:
        LOG.warning("YouTube covers off: %s unreadable: %s", path, exc)
        return None
    screens = [(d.get("name") or "", d.get("screen_id")) for d in devices if isinstance(d, dict) and d.get("screen_id")]
    if name:
        found = [s for s in screens if s[0] == name]
        if not found:
            LOG.warning("YouTube covers off: no screen named %r in %s (screens: %s)", name, path, ", ".join(n for n, _ in screens) or "none")
        return found[0] if found else None
    if len(screens) == 1:
        return screens[0]
    LOG.info("YouTube covers off: pick a screen with --youtube-screen (screens: %s)", ", ".join(n for n, _ in screens) or "none")
    return None


def same_title(lounge: str, atv: str) -> bool:
    """The video's title (from YouTube) is what the Apple TV shows: the cover is for this video."""
    def norm(t):
        return " ".join((t or "").casefold().split())
    a, b = norm(lounge), norm(atv)
    if not a or not b:
        return False
    # The Apple TV may cut a long title short.
    return a == b or (len(b) >= 20 and a.startswith(b))


async def lounge_events(lines):
    """Event batches from the lounge's stream: a length line, then a JSON array."""
    buf = None
    async for raw in lines:
        if buf is None:
            if raw.strip().isdigit():
                buf = ""
            continue
        buf += raw
        try:
            events = json.loads(buf)
        except ValueError:
            continue
        buf = None
        if isinstance(events, list):
            yield events


async def _as_lines(text: str):
    for line in text.splitlines(keepends=True):
        yield line


async def _stream_lines(content):
    while True:
        line = await content.readline()
        if not line:
            return
        yield line.decode("utf-8", "replace")


class YouTubeCovers:
    """The cover for the YouTube video playing: its thumbnail, by the video id YouTube's TV link
    reports. Shown only while the Apple TV's title is the video's title (not during an ad, nor
    for another screen's video), and only when the app sends no artwork of its own."""

    def __init__(self, np: "NowPlaying", screen_name: str, screen_id: str) -> None:
        self.np = np
        self.screen_name = screen_name
        self.screen_id = screen_id
        # Our own remote id, the same across restarts, never the screen's.
        self.device_id = str(uuid.uuid5(uuid.NAMESPACE_URL, "streamdeck-nowplaying-helper:" + screen_id))
        self.token = None
        self.sid = None
        self.gsession = None
        self.aid = None
        self.rid = 0
        self.video_id = None
        self.covers = {}  # video id -> (title, (bytes, mimetype)); None: none to be had
        self.remotes = None  # names of the remotes linked to the screen, last seen

    def youtube_playing(self) -> bool:
        return self.np.atv is not None and self.np.app_id == YOUTUBE_APP

    # The cover ------------------------------------------------------------------

    def fill(self) -> None:
        """Puts the video's cover up, or takes it down, as the Apple TV's state now calls for."""
        st = self.np
        mine = (st.artwork_id or "").startswith("yt-")
        if st.artwork is not None and not mine:
            return  # the app's own cover wins
        want = None
        playing = st.playing
        if self.youtube_playing() and playing is not None:
            cover = self.covers.get(self.video_id)
            if cover and same_title(cover[0], playing.title):
                want = cover[1]
        new_id = f"yt-{self.video_id}" if want else None
        if new_id == st.artwork_id:
            return
        if want:
            st.artwork, st.artwork_id = want, new_id
            st.cover_changed.set()
            LOG.info("YouTube cover: %s", self.video_id)
        elif mine:
            st.artwork, st.artwork_id = None, None

    async def _fetch_cover(self, session, video_id: str) -> None:
        if video_id in self.covers:
            return
        title = image = None
        try:
            url = f"https://www.youtube.com/watch?v={video_id}"
            async with session.get("https://www.youtube.com/oembed", params={"url": url, "format": "json"}) as resp:
                if resp.status == 200:
                    title = (await resp.json(content_type=None)).get("title")
            for name in YOUTUBE_THUMBNAILS:
                async with session.get(f"https://i.ytimg.com/vi/{video_id}/{name}.jpg") as resp:
                    if resp.status == 200:
                        data = await resp.read()
                        if len(data) > 1000:
                            image = (data, resp.content_type or "image/jpeg")
                            break
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            LOG.info("YouTube cover for %s not fetched: %s", video_id, exc)
            return  # tried again on the next change
        if len(self.covers) >= YOUTUBE_KEPT:
            self.covers.pop(next(iter(self.covers)))
        if title and image:
            self.covers[video_id] = (title, image)
        else:
            self.covers[video_id] = None
            LOG.info("YouTube cover for %s: none (%s)", video_id, "no title" if not title else "no thumbnail")

    async def _video(self, session, video_id) -> None:
        if not (isinstance(video_id, str) and VIDEO_ID.match(video_id)):
            return
        if video_id != self.video_id:
            self.video_id = video_id
            LOG.info("YouTube playing %s", video_id)
        await self._fetch_cover(session, video_id)
        self.fill()

    # The link -------------------------------------------------------------------

    async def _token(self, session) -> None:
        async with session.post(f"{LOUNGE_API}/pairing/get_lounge_token_batch", data={"screen_ids": self.screen_id}) as resp:
            resp.raise_for_status()
            screens = (await resp.json(content_type=None)).get("screens") or []
        self.token = screens[0].get("loungeToken") if screens else None
        if not self.token:
            raise RuntimeError("no lounge token (the screen's pairing may be gone: pair it again in iSponsorBlockTV)")

    def _params(self) -> dict:
        return {
            "name": YOUTUBE_REMOTE_NAME,
            "loungeIdToken": self.token,
            "SID": self.sid,
            "AID": self.aid,
            "gsessionid": self.gsession,
            "device": "REMOTE_CONTROL",
            "app": "youtube-desktop",
            "VER": "8",
            "v": "2",
        }

    async def _events(self, session, events) -> None:
        for event in events:
            try:
                event_id, (kind, *args) = event
            except (TypeError, ValueError):
                continue
            self.aid = event_id
            if kind == "c" and args:
                self.sid = args[0]
            elif kind == "S" and args:
                self.gsession = args[0]
            elif kind == "nowPlaying" and args and isinstance(args[0], dict):
                await self._video(session, args[0].get("videoId"))
            elif kind == "loungeStatus" and args and isinstance(args[0], dict):
                try:
                    devices = json.loads(args[0].get("devices") or "[]")
                    remotes = sorted(d.get("name", "?") for d in devices if d.get("type") != "LOUNGE_SCREEN")
                except Exception:
                    remotes = None
                if remotes != self.remotes:
                    self.remotes = remotes
                    LOG.info("YouTube remotes on %s: %s", self.screen_name, ", ".join(remotes or []) or "none")
            elif kind == "loungeScreenDisconnected":
                self.sid = None

    async def _bind(self, session) -> bool:
        body = {
            "app": "web",
            "mdx-version": "3",
            "name": YOUTUBE_REMOTE_NAME,
            "id": self.device_id,
            "device": "REMOTE_CONTROL",
            "capabilities": "que,dsdtr,atp,vsp",
            "magnaKey": "cloudPairedDevice",
            "ui": "false",
            "theme": "cl",
            "loungeIdToken": self.token,
        }
        self.sid = self.gsession = self.aid = None
        self.rid = 1
        url = f"{LOUNGE_API}/bc/bind?RID=1&VER=8&CVER=1&auth_failure_option=send_error"
        async with session.post(url, data=body) as resp:
            if resp.status == 401:
                self.token = None
                return False
            resp.raise_for_status()
            text = await resp.text()
        async for events in lounge_events(_as_lines(text)):
            await self._events(session, events)
        return self.sid is not None

    async def _ask_now_playing(self, session) -> None:
        self.rid += 1
        params = {k: v for k, v in {**self._params(), "RID": self.rid}.items() if v is not None}
        async with session.post(f"{LOUNGE_API}/bc/bind", params=params, data={"count": 1, "ofs": self.rid - 1, "req0__sc": "getNowPlaying"}) as resp:
            await resp.read()

    async def _listen(self, session) -> None:
        """One long poll of the screen's events, until it ends (YouTube ends it every few minutes)."""
        params = {k: v for k, v in {**self._params(), "RID": "rpc", "CI": "0", "TYPE": "xmlhttp"}.items() if v is not None}
        async with session.get(f"{LOUNGE_API}/bc/bind", params=params, timeout=ClientTimeout(total=None, sock_connect=10, sock_read=90)) as resp:
            if resp.status in (400, 404, 410):
                self.sid = None  # the session is gone: bind again
                return
            if resp.status == 401:
                self.sid = self.token = None
                return
            resp.raise_for_status()
            async for events in lounge_events(_stream_lines(resp.content)):
                await self._events(session, events)
                if self.sid is None:
                    return

    async def _linked(self, session) -> None:
        """Linked to the screen while YouTube plays; let go (no goodbye) once it has not for a while."""
        listen = None
        gone_since = None
        try:
            while True:
                if self.youtube_playing():
                    gone_since = None
                elif gone_since is None:
                    gone_since = time.monotonic()
                elif time.monotonic() - gone_since > YOUTUBE_LEAVE_AFTER:
                    LOG.info("YouTube link to %s let go (YouTube not playing)", self.screen_name)
                    return
                if listen is None or listen.done():
                    if listen is not None:
                        listen.result()  # its error, if any, ends the link
                    if self.sid is None:
                        return
                    listen = asyncio.create_task(self._listen(session))
                await asyncio.sleep(2)
        finally:
            if listen is not None and not listen.done():
                listen.cancel()
            self.sid = None

    async def run(self, session) -> None:
        LOG.info("YouTube covers: screen %s (as remote %r)", self.screen_name, YOUTUBE_REMOTE_NAME)
        while True:
            if not self.youtube_playing():
                await asyncio.sleep(2)
                continue
            try:
                if self.token is None:
                    await self._token(session)
                if not await self._bind(session):
                    if self.token is None:
                        continue  # the token expired: a new one at once
                    raise RuntimeError("the screen did not take the link")
                LOG.info("YouTube linked to %s", self.screen_name)
                await self._ask_now_playing(session)
                await self._linked(session)
                continue
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                LOG.info("YouTube link to %s: %s", self.screen_name, exc or type(exc).__name__)
            await asyncio.sleep(YOUTUBE_RETRY)


# The HTTP API -----------------------------------------------------------------


class HelperApi:
    """The helper's HTTP API for the Stream Deck plugin: one method per route, grouped by what
    it serves (the Apple TV, the LG TVs, power and sensors, the lights, the Smart Panels' shared
    state), with the objects they all use."""

    def __init__(self, state: NowPlaying, args, credentials: dict) -> None:
        self.state, self.args, self.credentials = state, args, credentials
        self.sessions = {}  # the HTTP sessions and background tasks, from startup to cleanup
        self.countries = list(dict.fromkeys([args.country, "us"]))  # your store first, then US
        # Basic auth: the exact Authorization header a client must send, or None for no login.
        self.expected_auth = None
        if args.username:
            token = base64.b64encode(f"{args.username}:{args.password or ''}".encode()).decode()
            self.expected_auth = f"Basic {token}"
        self.hap = HapReader(args)
        self.plugs = PowerDevices(args, self.hap)
        self.table = TableAuto(args, self.hap, self.plugs)
        self.table.album = AlbumLight(args, self.plugs, state)
        self.table.spot = SupplySpot(self.plugs, Path(args.lgtv_key_dir).expanduser())
        self.tvs = [] if args.no_lgtv else lg_tvs(args)
        self._load_smart()

    # Login and CORS ------------------------------------------------------------------------

    @web.middleware
    async def cors(self, request, handler):
        # The Stream Deck plugin runs in a browser page, so it needs CORS headers.
        # Preflight (OPTIONS) carries no login, so it is answered without one.
        if request.method == "OPTIONS":
            response = web.Response()
        elif self.expected_auth and not hmac.compare_digest(
            request.headers.get("Authorization", "").encode(), self.expected_auth.encode()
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

    # The Apple TV --------------------------------------------------------------------------

    async def nowplaying(self, _request):
        info = self.state.to_json()
        # The Apple TV's volume buttons drive the TV over HDMI-CEC, so the volume heard is
        # the TV's: taken from the first LG TV that is on (none: no volume shown).
        tv = next((t for t in self.tvs if t.connected and t.volume is not None and t.power not in TV_OFF_STATES), None)
        if tv is not None:
            info["volume"] = tv.volume
            info["muted"] = self.tv_muted(tv)
        info["helperVersion"] = HELPER_VERSION
        return web.json_response(info)

    async def artwork(self, _request):
        if not self.state.artwork:
            return web.Response(status=404)
        data, mimetype = self.state.artwork
        return web.Response(body=data, content_type=mimetype)

    async def appicon(self, request):
        # The plugin asks for a specific app, so an app switch mid-request
        # cannot hand it another app's icon.
        bundle_id = request.query.get("v") or self.state.app_id
        if not bundle_id or not BUNDLE_ID.match(bundle_id):
            return web.Response(status=404)
        # Shielded: the lookup finishes and is cached even if the plugin gives up waiting.
        icon = await asyncio.shield(self.state.app_icon(self.sessions["session"], bundle_id, self.countries))
        if not icon:
            return web.Response(status=404)
        data, mimetype = icon
        return web.Response(body=data, content_type=mimetype)

    async def command(self, request):
        name = request.match_info["name"]
        if self.state.atv is None:
            return web.Response(status=503, text="Apple TV not connected")
        actions = self._commands(request)
        if name not in actions:
            return web.Response(status=404, text=f"Unknown command {name}")
        try:
            await actions[name]()
        except Exception as exc:
            LOG.warning("Command %s failed: %s", name, exc)
            return web.Response(status=502, text=str(exc))
        return web.Response(status=204)

    def _commands(self, request) -> dict:
        """The remote's commands, each a call to the Apple TV."""
        state = self.state
        # Skips take ?seconds=N (default 10, kept between 1 and 600).
        try:
            seconds = float(request.query.get("seconds", "10"))
        except ValueError:
            seconds = 10.0
        seconds = max(1.0, min(600.0, seconds))
        return {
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

    # The LG TVs ----------------------------------------------------------------------------

    def tv_muted(self, tv) -> bool:
        """The TV's own mute, or (sound on an eARC device) the Apple TV's volume at 0: a mute
        from the Apple TV remote goes to the eARC device, which the TV never hears about."""
        on_speakers = str(tv.sound.get("soundOutput") or "").startswith("tv_speaker")
        return bool(tv.muted) or (not on_speakers and tv.power not in TV_OFF_STATES and self.state.atv_muted())

    def _tv(self, request):
        """The TV a request names (?tv=), else the first one, else None."""
        return next((t for t in self.tvs if t.id == request.query.get("tv")), None) or (self.tvs[0] if self.tvs else None)

    async def tv_status(self, request):
        wanted = request.query.get("tv")
        apple_tv = self.state.brief()
        listed = [
            {**tv.status(), "muted": self.tv_muted(tv), "appleTv": apple_tv}
            for tv in self.tvs
            if not wanted or tv.id == wanted
        ]
        return web.json_response({"tvs": listed, "helperVersion": HELPER_VERSION})

    async def tv_appicon(self, request):
        """A TV app's icon (webOS launch point), fetched from the TV once and kept."""
        tv = self._tv(request)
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
                async with self.sessions["session"].get(url, timeout=ClientTimeout(total=8), ssl=False) as response:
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

    async def tv_input(self, request):
        tv = self._tv(request)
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

    async def tv_volume(self, request):
        tv = self._tv(request)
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

    # Power and sensors ---------------------------------------------------------------------

    async def _first_scan(self) -> None:
        """Waits for the first network scan if it is still running."""
        if self.plugs.scanned_at is None:
            async with self.plugs.scan_lock:
                pass

    async def power_devices(self, request):
        if request.query.get("rescan"):
            try:
                await asyncio.shield(self.plugs.scan(self.sessions["plugs"]))
            except Exception as exc:
                LOG.warning("Plug scan failed: %s", exc)
        else:
            await self._first_scan()
        return web.json_response(self.plugs.listing())

    async def sensors(self, request):
        await self._first_scan()
        try:
            return web.json_response(
                await self.plugs.sensors(self.sessions["plugs"], request.query.get("fresh") == "1")
            )
        except PlugError as exc:
            return web.Response(status=502, text=str(exc))
        except Exception as exc:
            LOG.warning("Sensor read failed: %s", exc)
            return web.Response(status=502, text="Hub unreachable")

    async def claude(self, request):
        return web.json_response(claude_status())

    async def power(self, request):
        device_id = request.query.get("device")
        if device_id:
            return await self._plug_power(device_id, request.query.get("fresh") == "1")
        return await self._bridge_power(request)

    async def _plug_power(self, device_id: str, fresh: bool):
        try:
            return web.json_response(await self.plugs.read(self.sessions["plugs"], device_id, fresh))
        except PlugError as exc:
            return web.Response(status=502, text=str(exc))
        except Exception as exc:
            LOG.warning("Plug %s read failed: %s", device_id, exc)
            return web.Response(status=502, text="Plug unreachable")

    async def _bridge_power(self, request):
        """An accessory's Eve power readings, from a Homebridge bridge (?bridge=host:port&aid=)."""
        host, _, port = request.query.get("bridge", "").rpartition(":")
        try:
            aid = int(request.query.get("aid", ""))
            port = int(port)
            if not ipaddress.ip_address(host).is_private:
                raise ValueError("not a private address")
        except ValueError:
            return web.Response(status=400, text="Bad bridge or aid")
        try:
            data = await self.hap.accessories(self.sessions["session"], host, port)
        except web.HTTPException as exc:
            # Returned, not raised, so the CORS middleware adds its headers.
            return web.Response(status=exc.status, text=exc.text)
        except Exception as exc:
            LOG.warning("Bridge %s:%s read failed: %s", host, port, exc)
            return web.Response(status=502, text="Bridge unreachable")
        return web.json_response(power_of(data, aid))

    # The lights ----------------------------------------------------------------------------

    async def lights(self, request):
        await self._first_scan()
        return web.json_response(self.plugs.light_listing())

    async def light_learn(self, request):
        light_id, look = request.query.get("light", ""), request.query.get("look", "")
        if not light_id or not look:
            return web.Response(status=400, text="light and look needed")
        try:
            await self.plugs.learn_look(self.sessions["plugs"], light_id, look)
        except KeyError:
            return web.Response(status=404, text="No such light")
        except PlugError as exc:
            return web.Response(status=409, text=str(exc))
        except Exception as exc:
            LOG.warning("Light %s: saving look failed: %s", light_id, exc)
            return web.Response(status=502, text="Light unreachable")
        return web.Response(status=204)

    async def light_apply(self, request):
        light_id, look = request.query.get("light", ""), request.query.get("look", "")
        try:
            done = await self.plugs.apply_look(self.sessions["plugs"], light_id, look)
        except KeyError:
            return web.Response(status=404, text="No such light or look")
        except PlugError as exc:
            LOG.warning("Light %s: setting look %s failed: %s", light_id, look, exc)
            return web.Response(status=502, text=str(exc))
        except Exception as exc:
            LOG.warning("Light %s: setting look %s failed: %s", light_id, look, exc)
            return web.Response(status=502, text="Light unreachable")
        return web.Response(status=204 if done else 409, text=None if done else "The light is off")

    async def light_auto(self, request):
        table = self.table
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

    # The Smart Panels' shared state --------------------------------------------------------

    def _load_smart(self) -> None:
        # Smart Panels on several Stream Decks: one shared state. Each part with a time ("at",
        # epoch ms) keeps the newest; the event marks keep the latest of each.
        self.smart = {"layout": None, "flash": None, "order": None, "marks": {}}
        # Times every Stream Deck shows the same (the power supply's since / last outage, when
        # each scene setup's scene was set): {key: {value, since, extra}}, the newest since
        # winning. Kept in a file, so a helper restart keeps them.
        self.times_file = Path(self.args.lgtv_key_dir).expanduser() / "shared-times.json"
        try:
            self.smart["times"] = json.loads(self.times_file.read_text())
            if not isinstance(self.smart["times"], dict):
                self.smart["times"] = {}
        except (OSError, ValueError):
            self.smart["times"] = {}

    async def smart_sync(self, request):
        smart = self.smart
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
        if isinstance(times, dict) and self._merge_times(times):
            try:
                self.times_file.parent.mkdir(parents=True, exist_ok=True)
                self.times_file.write_text(json.dumps(smart["times"]))
            except OSError as exc:
                LOG.warning("Shared times not saved: %s", exc)
        marks = body.get("marks")
        if isinstance(marks, dict):
            for key, value in marks.items():
                if isinstance(value, (int, float)) and value > smart["marks"].get(key, 0):
                    smart["marks"][key] = value
        return web.json_response({**smart, "table": {"on": self.table.light_on}})

    def _merge_times(self, times: dict) -> bool:
        """A Stream Deck's shared times into the kept ones (the newest since wins); whether any
        changed."""
        kept_times = self.smart["times"]
        changed = False
        for key, mine in list(times.items())[:50]:
            if not (isinstance(key, str) and isinstance(mine, dict)):
                continue
            since, value = mine.get("since"), mine.get("value")
            if not (isinstance(since, (int, float)) and since > 0 and isinstance(value, str)):
                continue
            kept = kept_times.get(key)
            if kept is None or since > kept.get("since", 0):
                extra = mine.get("extra")
                # The power back after a cut some Stream Deck saw start: the cut's length is
                # worked out here, from when it started (a Stream Deck that started during
                # the cut only knows part of it).
                if key == "supply" and kept and kept.get("value") == "off" and value == "on":
                    extra = round((since - kept.get("since", since)) / 1000, 2)
                kept_times[key] = {
                    "value": value[:500],
                    "since": since,
                    "extra": extra if isinstance(extra, (int, float)) else 0,
                }
                changed = True
        return changed

    # Startup and cleanup -------------------------------------------------------------------

    async def on_startup(self, _app):
        held = self.sessions
        held["session"] = ClientSession(timeout=ClientTimeout(total=10))
        held["connector"] = asyncio.create_task(connect_loop(self.state, self.args.id, self.credentials))
        # Plugs get their own session: Tapo's session cookie is sent by hand, not from a jar.
        held["plugs"] = ClientSession(timeout=ClientTimeout(total=5), cookie_jar=DummyCookieJar())
        held["scanner"] = asyncio.create_task(self.plugs.scan_loop(held["plugs"]))
        held["table"] = asyncio.create_task(self.table.run(held["session"], held["plugs"]))
        # TVs: long-lived connections, so only connecting is timed (10 s), not the whole session.
        held["tv"] = ClientSession(timeout=ClientTimeout(total=None, sock_connect=10))
        held["tvs"] = [asyncio.create_task(tv.run(held["tv"])) for tv in self.tvs]
        # YouTube covers: the long poll has its own timeouts (see YouTubeCovers._listen).
        config = None if getattr(self.args, "no_youtube", False) else getattr(self.args, "youtube_config", None)
        screen = youtube_screen(config, getattr(self.args, "youtube_screen", None)) if config else None
        if screen:
            self.state.youtube = YouTubeCovers(self.state, *screen)
            held["youtube"] = asyncio.create_task(self.state.youtube.run(held["session"]))
        if self.tvs:
            LOG.info("LG TVs: %s", ", ".join(f"{tv.name} ({tv.ip})" for tv in self.tvs))

    async def on_cleanup(self, _app):
        held = self.sessions
        held["connector"].cancel()
        held["scanner"].cancel()
        held["table"].cancel()
        for task in held.get("tvs", []):
            task.cancel()
        if "youtube" in held:
            held["youtube"].cancel()
        await held["session"].close()
        await held["plugs"].close()
        await held["tv"].close()
        self.state.detach()


# Claude Code status (the Stream Deck's Claude action) ----------------------------------------
#
# tools/claude-status/claude_status.py, run by Claude Code hooks and its status line, keeps one
# small file per running session and the plan usage under ~/.claude/streamdeck-status.

CLAUDE_STATUS_DIR = Path.home() / ".claude" / "streamdeck-status"
# A session whose Claude process is gone (or unknown) is dropped after this long without news;
# a working one gets longer (a tool can run for a long time).
CLAUDE_IDLE_KEEP_SECONDS = 6 * 3600
CLAUDE_WORKING_KEEP_SECONDS = 3 * 3600


def _pid_alive(pid) -> bool:
    try:
        os.kill(int(pid), 0)
    except ProcessLookupError:
        return False
    except (PermissionError, ValueError, TypeError):
        return True
    return True


def claude_status(root: Path = CLAUDE_STATUS_DIR, now=None) -> dict:
    """{"sessions": [{"id", "project", "state", "since"}], "usage": {...} or None}. State is
    "working", "waiting" (for the person) or "idle"."""
    now = time.time() if now is None else now
    sessions = []
    for path in sorted((root / "sessions").glob("*.json")):
        try:
            data = json.loads(path.read_text())
            state, at = data["state"], float(data["at"])
        except Exception:
            continue
        pid = data.get("pid")
        keep = CLAUDE_WORKING_KEEP_SECONDS if state == "working" else CLAUDE_IDLE_KEEP_SECONDS
        if (pid and not _pid_alive(pid)) or now - at > keep:
            try:
                path.unlink()
            except OSError:
                pass
            continue
        cwd = str(data.get("cwd") or "").rstrip("/")
        sessions.append({
            "id": str(data.get("id") or path.stem),
            "project": os.path.basename(cwd) or "~",
            "state": state,
            "since": float(data.get("since") or at),
        })
    usage = None
    try:
        usage = json.loads((root / "usage.json").read_text())
    except Exception:
        pass
    return {"sessions": sessions, "usage": usage, "now": now}


def build_app(state: NowPlaying, args, credentials: dict) -> web.Application:
    api = HelperApi(state, args, credentials)
    app = web.Application(middlewares=[api.cors])
    routes = (
        ("GET", "/nowplaying", api.nowplaying),
        ("GET", "/artwork", api.artwork),
        ("GET", "/appicon", api.appicon),
        ("POST", "/command/{name}", api.command),
        ("GET", "/power", api.power),
        ("GET", "/power/devices", api.power_devices),
        ("GET", "/sensors", api.sensors),
        ("GET", "/claude", api.claude),
        ("GET", "/tv", api.tv_status),
        ("GET", "/tv/appicon", api.tv_appicon),
        ("POST", "/tv/input", api.tv_input),
        ("POST", "/tv/volume", api.tv_volume),
        ("POST", "/smart/sync", api.smart_sync),
        ("GET", "/lights", api.lights),
        ("POST", "/lights/learn", api.light_learn),
        ("POST", "/lights/apply", api.light_apply),
        ("GET", "/lights/auto", api.light_auto),
        ("POST", "/lights/auto", api.light_auto),
        ("OPTIONS", "/{tail:.*}", api.nowplaying),  # answered by the middleware
    )
    for method, path, handler in routes:
        if method == "GET":
            app.router.add_get(path, handler)  # (with HEAD)
        else:
            app.router.add_route(method, path, handler)
    app.on_startup.append(api.on_startup)
    app.on_cleanup.append(api.on_cleanup)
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


# Startup ----------------------------------------------------------------------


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
    parser.add_argument("--youtube-screen", help="YouTube covers: the screen's name in iSponsorBlockTV's config (default: the only one there)")
    parser.add_argument("--youtube-config", default=ISBTV_CONFIG, help=f"iSponsorBlockTV's config, for the YouTube screens (default: {ISBTV_CONFIG})")
    parser.add_argument("--no-youtube", action="store_true", help="No YouTube covers")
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
