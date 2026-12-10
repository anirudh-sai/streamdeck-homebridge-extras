# Glow helper

Works out the **album glow**: the colours the desk lights take from the Apple Music cover
that is playing. It reads the cover and returns the light strip's segment colours, plus the
colours (or off) for the other lights that follow the cover.

It runs beside the [Now Playing helper](../nowplaying-helper/README.md), which does all the
talking to the Apple TV and the lights. The two talk over a socket file in
`~/.nowplaying-helper/` (only your user can open it). The glow helper opens no network port,
needs no password and holds no credentials.

The point of the split: changing how the glow looks never restarts the Now Playing helper.
Copy in a new `glow_helper.py` and it reloads by itself within a few seconds (after checking
the new file compiles). The cover on the lights is then drawn again.

## Needs

- macOS (it reads covers with the built-in `sips`)
- The same Python as the Now Playing helper (it uses `aiohttp`, already installed there)
- The Now Playing helper 1.60.0 or later
- The desk files the Now Playing helper uses, in `~/.nowplaying-helper/`:
  `strip-map.json` (the strip's calibration) and `album-lights.json` (the other lights).
  A change to either redraws the cover too.

## The other lights

`album-lights.json` lists the lights that follow the cover besides the strip, e.g.

```json
{"extra": [{"name": "table front", "band": [0.35, 0.65], "colour": 1, "level": 1.0},
           {"name": "Footwell", "band": [0.7, 1.0], "colour": 2, "level": 0.75, "translator": "strip"}]}
```

`"translator": "strip"` gives that light the strip's measured colour translator (for a light
that shows colours like the strip); without it, the general LED correction.

## The PC (OpenRGB)

The PC's RGB can follow the cover too. The glow helper only decides the colour: list the PC
as one more light, with `"translator": "screen"` (the cover's hue as it is, no LED correction):

```json
{"extra": [{"name": "PC", "colour": 1, "level": 0.8, "translator": "screen"}]}
```

The Now Playing helper (1.66.0 or later) sends it to OpenRGB on the PC. See its README.

## Install

```sh
mkdir -p ~/glow-helper
cp glow_helper.py ~/glow-helper/
```

Edit `local.streamdeck.glow.plist`: replace `YOU` (and the Python path if yours differs). Then:

```sh
cp local.streamdeck.glow.plist ~/Library/LaunchAgents/
launchctl load ~/Library/LaunchAgents/local.streamdeck.glow.plist
tail -f /tmp/glow-helper.log
```

The log starts with `Glow helper <version> on ~/.nowplaying-helper/glow.sock`.

To stop it: `launchctl unload ~/Library/LaunchAgents/local.streamdeck.glow.plist`.
The Now Playing helper then leaves the lights as they are and tries again every 10 seconds.

## Update

Copy the new `glow_helper.py` over `~/glow-helper/glow_helper.py`. Nothing to restart.

## Check it

```sh
curl --unix-socket ~/.nowplaying-helper/glow.sock http://glow/health
curl --unix-socket ~/.nowplaying-helper/glow.sock --data-binary @cover.jpg http://glow/render
```

`/render` returns `states` (one `[hue, saturation, brightness, 0]` per strip segment),
`lights` (per light name: `hue`, `sat`, `brightness`, or `off` with the reason) and the
cover's `palette`. The last cover read is kept in `~/.nowplaying-helper/last-cover.img`.

## Tests

From this folder, with the helper's Python (it has `aiohttp`):

```sh
~/.homebridge/appletv-enhanced/.venv/bin/python3 -m unittest discover -s tests
```

- **Golden answers** (`tests/test_render.py`): the whole `/render` answer for every cover in
  `tests/covers`, compared with the one recorded in `tests/golden`. Any change to a segment, a
  light or a PC LED fails, so a tidy-up can be checked to change nothing. The covers are drawn
  by `tests/make_covers.py` (no album artwork in the repository). Real covers can go in
  `tests/covers-local` (ignored by git, their answers in `tests/covers-local/golden`).
- **Units** (`tests/test_units.py`): the hue translators, the desk files and the socket server.

When a change to the glow is wanted, record the new answers and look at what changed before
committing them:

```sh
GLOW_RECORD=1 ~/.homebridge/appletv-enhanced/.venv/bin/python3 -m unittest discover -s tests
git diff --stat tests/golden
```
