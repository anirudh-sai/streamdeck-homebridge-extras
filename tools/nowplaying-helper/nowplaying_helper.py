#!/usr/bin/env python3
"""Now Playing helper for the Stream Deck Homebridge plugin.

Keeps a push connection to one Apple TV with pyatv and serves what it is
playing over HTTP, for the plugin's Now Playing action:

  GET  /nowplaying          JSON: app, title, artist, series, position, ...
  GET  /artwork?v=<id>      current artwork, 404 if none
  GET  /appicon?v=<appId>   App Store icon of that app, 404 if none
  POST /command/<name>      play_pause | next | previous | volume_up | volume_down |
                            skip_forward | skip_backward (?seconds=N, default 10)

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
import hashlib
import json
import logging
import re
import time
from pathlib import Path

import pyatv
from aiohttp import ClientSession, ClientTimeout, web
from pyatv.const import DeviceState, Protocol
from pyatv.interface import DeviceListener, PushListener

LOG = logging.getLogger("nowplaying")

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


class NowPlaying(PushListener, DeviceListener):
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

    # Connection ------------------------------------------------------------

    def attach(self, atv) -> None:
        self.atv = atv
        self.lost.clear()
        atv.listener = self
        atv.push_updater.listener = self
        atv.push_updater.start()
        self._refresh_app()

    def detach(self) -> None:
        if self.atv is not None:
            try:
                self.atv.close()
            except Exception:  # already closed
                pass
        self.atv = None
        self.playing = None
        self.artwork = None
        self.artwork_id = None
        self.artwork_requested = None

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
        }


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


def build_app(state: NowPlaying, args, credentials: dict) -> web.Application:
    session_holder = {}
    countries = list(dict.fromkeys([args.country, "us"]))  # your store first, then US

    @web.middleware
    async def cors(request, handler):
        # The Stream Deck plugin runs in a browser page, so it needs CORS headers.
        if request.method == "OPTIONS":
            response = web.Response()
        else:
            response = await handler(request)
        response.headers["Access-Control-Allow-Origin"] = "*"
        response.headers["Access-Control-Allow-Methods"] = "GET, POST, OPTIONS"
        response.headers["Cache-Control"] = "no-store"
        return response

    async def nowplaying(_request):
        return web.json_response(state.to_json())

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
        }
        if name not in actions:
            return web.Response(status=404, text=f"Unknown command {name}")

        try:
            await actions[name]()
        except Exception as exc:
            LOG.warning("Command %s failed: %s", name, exc)
            return web.Response(status=502, text=str(exc))
        return web.Response(status=204)

    async def on_startup(_app):
        session_holder["session"] = ClientSession(timeout=ClientTimeout(total=10))
        session_holder["connector"] = asyncio.create_task(
            connect_loop(state, args.id, credentials)
        )

    async def on_cleanup(_app):
        session_holder["connector"].cancel()
        await session_holder["session"].close()
        state.detach()

    app = web.Application(middlewares=[cors])
    app.router.add_get("/nowplaying", nowplaying)
    app.router.add_get("/artwork", artwork)
    app.router.add_get("/appicon", appicon)
    app.router.add_post("/command/{name}", command)
    app.router.add_route("OPTIONS", "/{tail:.*}", nowplaying)  # answered by the middleware
    app.on_startup.append(on_startup)
    app.on_cleanup.append(on_cleanup)
    return app


def main() -> None:
    parser = argparse.ArgumentParser(description="Serve Apple TV now playing info for Stream Deck.")
    parser.add_argument("--id", required=True, help="Apple TV identifier, e.g. its MAC address")
    parser.add_argument("--credentials-file", help="File with companion credentials (Apple TV Enhanced's credentials.txt)")
    parser.add_argument("--companion-credentials", help="Companion credentials (overrides the file)")
    parser.add_argument("--airplay-credentials", help="AirPlay credentials, if metadata needs them")
    parser.add_argument("--host", default="0.0.0.0", help="Address to listen on (default: all)")
    parser.add_argument("--port", type=int, default=8765, help="Port to listen on (default: 8765)")
    parser.add_argument("--country", default="in", help="App Store country for app icons (default: in)")
    parser.add_argument("--verbose", action="store_true", help="Debug logging")
    args = parser.parse_args()

    logging.basicConfig(
        level=logging.DEBUG if args.verbose else logging.INFO,
        format="%(asctime)s %(levelname)s %(message)s",
    )

    credentials = load_credentials(args)
    if not credentials:
        parser.error("no credentials: pass --credentials-file or --companion-credentials")

    state = NowPlaying()
    web.run_app(build_app(state, args, credentials), host=args.host, port=args.port, print=None)


if __name__ == "__main__":
    main()
