# Now Playing helper (runs on the Homebridge Mac)

The Stream Deck **Now Playing** action shows the Apple TV's app, artwork, title,
details and progress. Homebridge's API drops the title and artist that Apple TV
Enhanced publishes, so this small service reads them from the Apple TV directly
and serves them over HTTP on port 8765.

It also serves plug power readings (Energy Meter, Energy Total), Tapo hub sensors (Sensors) and LG TV status
(TV Status, and the TV volume on the Now Playing strip): see the sections below.

It reuses the Python and pyatv that Apple TV Enhanced already installed, and its
pairing. It runs as its own process: it does not change Homebridge, Apple TV
Enhanced or any automation, and stopping it only blanks the Now Playing display.

## 1. Find the paths

On the Mac, in Terminal:

```sh
ls ~/.homebridge/appletv-enhanced/
```

You should see `.venv` and one folder per Apple TV. The folder holds
`credentials.txt`. The Apple TV's MAC address is in the Homebridge log lines of
Apple TV Enhanced, or in the Apple TV under Settings → General → About.

If your Homebridge storage is not `~/.homebridge`, use its path instead.

## 2. Try it by hand

```sh
mkdir -p ~/nowplaying-helper
# copy nowplaying_helper.py into ~/nowplaying-helper/
~/.homebridge/appletv-enhanced/.venv/bin/python3 ~/nowplaying-helper/nowplaying_helper.py \
    --id AA:BB:CC:DD:EE:FF \
    --credentials-file ~/.homebridge/appletv-enhanced/DEVICE_FOLDER/credentials.txt
```

Expect `Connected to <Apple TV name>`. Play something, then in another
Terminal:

```sh
curl http://localhost:8765/nowplaying
```

You should see the title, app and position. If macOS asks whether Python may
accept incoming connections, allow it: the Stream Deck PC needs to reach it.

From the Stream Deck PC, open `http://<mac name or IP>:8765/nowplaying` in a
browser to check the network path.

### If it connects but the title is always empty

Newer tvOS versions may need AirPlay credentials for media info. Pair once:

```sh
~/.homebridge/appletv-enhanced/.venv/bin/atvremote --id AA:BB:CC:DD:EE:FF --protocol airplay pair
```

If `atvremote` fails with an event loop error, use `atvremote-compat` from the
same folder (Apple TV Enhanced's wrapper for newer Python versions).

Enter the PIN shown on the TV, then add `--airplay-credentials <printed value>`
to the command (and to the plist below).

## 3. Start it at login

Edit `local.streamdeck.nowplaying.plist`: replace `YOU`, the MAC and
`DEVICE_FOLDER`. Then:

```sh
cp local.streamdeck.nowplaying.plist ~/Library/LaunchAgents/
launchctl load ~/Library/LaunchAgents/local.streamdeck.nowplaying.plist
tail -f /tmp/nowplaying-helper.log
```

To stop it: `launchctl unload ~/Library/LaunchAgents/local.streamdeck.nowplaying.plist`.

### The glow helper (album colours on the lights)

The album glow's colours come from a separate helper in `tools/glow-helper/`. Install it
too if you use the album glow (see its README). Without it, the helper leaves the lights
as they are.

## 4. Point the Stream Deck at it

Add the **Now Playing** action to a dial (or key) and set **Helper URL** to
`http://<mac name or IP>:8765`. A fixed IP or a `.local` name is best.

## 5. Updating the helper

When a plugin release says to restart the helper, do this on the Mac. Nothing
new needs installing.

1. Copy the new `nowplaying_helper.py` over `~/nowplaying-helper/nowplaying_helper.py`
   (from the release's `nowplaying-helper.zip`, or `tools/nowplaying-helper/` after a `git pull`).
   From helper 1.60.0 on, the album glow also needs the glow helper (`tools/glow-helper/`,
   installed once; it updates without a restart).
2. Restart it. If it starts at login:

   ```sh
   launchctl kickstart -k gui/$(id -u)/local.streamdeck.nowplaying
   grep "Helper " /tmp/nowplaying-helper.log | tail -1
   ```

   The log line names the version (e.g. `Helper 1.19.0`). If you run it by hand,
   stop it with Ctrl+C and run the same command again.
3. Check it: `curl http://localhost:8765/nowplaying` should still answer, with
   `helperVersion` in it. The Now Playing strip says "Update helper" while an
   older helper (before 1.18.2) is running.

## Login (Basic auth)

The helper can require a username and password. Set them with environment
variables, so the password does not show in the process list:

- **Started at login:** add this block to your installed
  `~/Library/LaunchAgents/local.streamdeck.nowplaying.plist`, before
  `<key>RunAtLoad</key>` (the template has it too), then unload and load it as in
  section 5:

  ```xml
  <key>EnvironmentVariables</key>
  <dict>
      <key>NOWPLAYING_HELPER_USERNAME</key>
      <string>streamdeck</string>
      <key>NOWPLAYING_HELPER_PASSWORD</key>
      <string>your password</string>
  </dict>
  ```

- **By hand:** `NOWPLAYING_HELPER_USERNAME=streamdeck NOWPLAYING_HELPER_PASSWORD='…' <python> nowplaying_helper.py …`
  (or `--username` / `--password`).

The log says `Login required (user …)` when it is on. Then, in Stream Deck, set
**Helper user** and **Helper password** under Helper URL, once, in any Now Playing
or Energy Meter action: they are shared by every action. A wrong login shows "Helper login wrong".

To test with curl: `curl -u streamdeck:'your password' http://localhost:8765/nowplaying`.
Without `-u` you should get `Helper login wrong`.

It is plain HTTP, so the login keeps other people on your network out, but anyone
who can watch the traffic can read it. Keep port 8765 off the internet either way.

## YouTube covers

The YouTube app sends the Apple TV no artwork, so its videos would show no cover. The helper
gets the playing video from YouTube's "Watch on TV" link instead (the way the phone app and
[iSponsorBlockTV](https://github.com/dmunozv04/iSponsorBlockTV) see it) and serves the video's
thumbnail as the cover, through `/artwork` like any other. The Stream Deck asks only the
helper; the helper talks to YouTube (`youtube.com` for the link and the title,
`i.ytimg.com` for the thumbnail, once per video).

- **Needs a screen paired in iSponsorBlockTV** (its `config.json`, by default
  `~/Library/Application Support/iSponsorBlockTV/config.json`; `--youtube-config` for another
  path). With one screen there it is used; with several, name the Apple TV's with
  `--youtube-screen "<name>"` (add both to `ProgramArguments` in the launch agent, then unload
  and load it as in section 5). iSponsorBlockTV need not be running.
- **Alongside iSponsorBlockTV**: the helper joins as its own remote ("Stream Deck"), never
  with the screen's id, and never sends a goodbye, so iSponsorBlockTV stays linked. It links
  only while YouTube is the app playing, and lets go 2 minutes after it stops. The log lists
  the remotes linked to the screen (`YouTube remotes on …`).
- **Only the right cover**: the cover shows while the Apple TV's title is the video's title
  (from YouTube's oEmbed), so not during an ad or for another screen's video. A cover the app
  sends itself always wins. Videos whose owner turned off embedding have no title there, and
  show no cover.
- The thumbnail is 16:9 (1280 × 720, else 320 × 180); the Stream Deck crops it to the middle.
- `--no-youtube` turns it off. The log says `YouTube covers off: …` with the reason when no
  screen is picked.

## Energy Meter (`/power`)

The Stream Deck **Energy Meter** action uses the same helper, on the same URL
and port as Now Playing (`http://<mac name or IP>:8765`). The helper reads the
plugs itself, not through Homebridge (Homebridge UI's API drops power readings,
and some plugins never refresh them). It uses what Homebridge's `config.json`
already holds, so there is nothing new to set up:

| Plugs | How | Readings |
|---|---|---|
| Tapo P110, P115, P116M and other Matter Tapo plugs | Local Tapo protocol (KLAP), with the Tapo login of the Tapo platform in `config.json` (or `TAPO_USERNAME` / `TAPO_PASSWORD`). Found by trying each address on the Mac's /24 | W, V, A, kWh today |
| Tuya (protocol 3.1 / 3.3) | TuyaLan devices with `voltsId`, `ampsId` or `wattsId` set, with their `id` and `key`. Asked for fresh values on every read. DPs 18 (mA), 19 (W ×10) and 20 (V ×10) are used when the plug sends them, otherwise the configured ones | W, V, A |
| WiZ sockets | The WiZ platform's hosts, local UDP | W |
| Homebridge accessories with Eve power readings | The bridges on this Mac (main and child bridges in `config.json`) | what the plugin publishes |

The helper looks for plugs at start and every 10 minutes, and logs what it
found (`Plugs found: …`). In Stream Deck, pick the plug from the action's
**Plug** menu; **Find plugs again** makes the helper look again at once.

```sh
curl -u streamdeck:'your password' http://localhost:8765/power/devices
curl -u streamdeck:'your password' "http://localhost:8765/power?device=<id from the list>"
```

- **Other network:** if the plugs are not on the Mac's /24, add
  `--power-subnet 192.168.x.0/24`.
- **Tapo:** newer firmware needs **Third-Party Compatibility** on in the Tapo
  app (Me → Third-Party Services). A plug on another Tapo account is skipped.
- **Tuya protocol 3.4 / 3.5** plugs are not supported yet ("did not accept the key").
- **Homebridge accessories:** the bridge PIN comes from `config.json` (or
  `--hap-pin`), and Homebridge must run in insecure mode (`-I`, on when
  Homebridge UI controls accessories). Energy actions set up before 1.15 keep
  reading this way: `GET /power?bridge=<ip:port>&aid=<accessory id>`.

## Sensors (`/sensors`)

Reads the sensors paired with Tapo hubs (H100, H110) over the hub's local API, with the
same Tapo login as the energy meters. Hubs are found in the same scan as the plugs (the
log says `Tapo hubs: ...`). Temperature and humidity sensors (T310, T315) and door /
window sensors (T110) are served; buttons and motion sensors are left out.

```
curl -u user:pass http://localhost:8765/sensors
```

Tuya door sensors (category `mcs`, `doorcontact_state`) and temperature / humidity sensors
come from the Tuya cloud, since battery sensors sleep and cannot be asked over the LAN. The
helper uses the cloud project already in Homebridge's `config.json` (`TuyaDoorCloud` or
`TuyaPlatform`: access id, secret, region) and lists the devices of its linked app account.
It asks every 90 s (each call counts against the project's quota); an offline sensor keeps
its last state and is reported `online: false`.

Answers `{"sensors": [{id, name, kind: "climate" | "contact", temp, unit, humidity, open, online, lowBattery}], "hubs": n}`.
`?fresh=1` reads the hub now instead of from the 5 s cache.

## TV Status (`/tv`)

The helper connects to each TV of Homebridge's webOS TV plugin (`webostv` in
`config.json`; add others with `--lgtv-ip <address>`, or turn this off with
`--no-lgtv`). It reads power, the foreground app or HDMI input, the TV's input
names, the picture settings, the volume and the sound settings, and sends one
command: switching the input.

**First run:** the TV shows a prompt for "Stream Deck helper". Accept it with
the remote (the TV must be on). The key is saved in `~/.nowplaying-helper`
(`--lgtv-key-dir`), so this happens once. The helper log says when it is
waiting for the prompt.

`POST /tv/input?tv=<id>&input=HDMI_2` switches the input (the TV Status dial's
Inputs pane). `POST /tv/volume?tv=<id>&level=0-100` sets the TV's own volume (the
TV Status dial when the sound is on the TV speakers). These are the only commands
the helper sends to the TV. `/nowplaying`
also carries the TV's volume and mute while an LG TV is on.

What it can tell, checked on a C3:

| Shown | From |
|---|---|
| ON / OFF / SCREEN OFF | the TV's power state |
| Input | the foreground app (`com.webos.app.hdmi2` is HDMI 2), named as on the TV |
| SDR / HDR / DOLBY VISION | the picture mode's name: LG keeps one mode per range (`filmMaker`, `hdrGame`, `dolbyHdrCinemaBright`) |
| GAME | a Game Optimizer picture mode (ALLM switches to it) |
| HGIG / DTM | the tone mapping setting (`hdrDynamicToneMapping`) |
| Picture mode, brightness | `pictureMode`, `backlight` (OLED Pixel Brightness of that mode) |
| Volume, mute | `audio/getVolume` (also with the sound on eARC) |
| eARC, sound output | sound settings `eArcSupport`, `soundOutput` |

Not available over the network on an unrooted TV: the signal format
(resolution, refresh rate, RGB / YCbCr, bit depth), frame rate, QMS, VRR and
ALLM. The TV refuses those keys, and bscpylgtv's list of what the network API
returns on 2023 models does not have them either.

```
curl -u user:pass http://localhost:8765/tv
```

## Notes

- **Watch Apple TV Enhanced after starting it.** The helper opens its own
  connection to the Apple TV. Apple TVs accept several, but if Apple TV Enhanced
  starts logging disconnects, stop the helper and tell whoever maintains this.
- **Set a login.** Without one, anyone on your network can read what is
  playing, send play/pause and volume, and read plug power readings. See
  "Login" above. Keep port 8765 off the internet.
- App icons come from the App Store. Apple's tvOS-only apps (Music, TV, Movies,
  Podcasts, Fitness) are mapped to their App Store listings in `ICON_ALIASES` in
  the script. Apps with no listing (Photos, Settings, Computers, App Store, Search,
  Arcade, and apps removed from the store) show a letter badge.
- When pairing, use AirPlay credentials too (see above): without them the Apple TV
  sends no title, app or artwork.

## Album colours on the table light

While Apple Music plays on the Apple TV, and the conditions for the scene's table-light look
hold (a scene set, power on, the "must be on / off" switches), the helper paints a multicolour
light strip in the cover's 3-6 dominant colours, placed as they sit on the cover (left to right)
and sized by how much of it they fill, with soft blends between them. Paused for 30 s, or a
condition no longer holding, and the scene's look comes back. The light is never turned on. An optional switch (picked in the scene setup, Album colours) turns this on and off; none picked: always on.

Calibration: write `~/.nowplaying-helper/strip-test.json` with `{"pattern": "blocks"}` (10
coloured blocks of 5 segments, the first segment white, the last off), `{"pattern": "markers",
"segments": [..]}` or `{"pattern": "rainbow"}` (red to violet across the mapped order); delete
it to go back. The map, `~/.nowplaying-helper/strip-map.json`, lists the visible segments in
order from the seat's left to right: `{"order": [4, 5, ...]}`, or several runs (a strip laid in a U)
that each take the same colours at the same place: `{"rows": [[24, 23, ..., 0], [25, 26, ..., 48]]}`.
Most exact: each segment's place across the desk, 0 at the seat's left, 0.5 the centre, 1 the right:
`{"positions": {"0": 0.97, "6": 0.55, ...}}` (segments not listed take the nearest listed one's colour).
Patterns `split` (left half red, right half white) and `spots` (`{"pattern": "spots", "spots": {"6": [0, 100], ...}}`:
single segments in their own hue / saturation, the rest dim) help find the places.

Other lights can follow the cover too, each in one colour: `~/.nowplaying-helper/album-lights.json`
with `{"extra": [{"name": "<light name>", "colour": 1}, ...]}` (1: the cover's main colour, 2: the
next, ...). With `"band": [top, bottom]` (0 the cover's top, 1 its bottom) a light takes the
strongest colour of that slice of the cover instead, so lights stacked down the desk follow the
cover top to bottom. Lights that are off are left alone. Every light the album colours change is put back
as it was when they end (paused, not Apple Music, the switch off), unless another scene has been
set meanwhile (its own looks then stay).

**The PC's RGB (OpenRGB).** The PC can follow the cover too, through OpenRGB's SDK server
(helper 1.66.0, glow helper 1.9.0). On the PC: OpenRGB, SDK Server tab, Start Server (port 6742),
and let the port through the firewall for the home network; in OpenRGB's settings turn on
Start Server at launch if it should survive a reboot. On the Mac, in the helper's Python:
`pip install openrgb-python`. Then add to `album-lights.json`:

```json
{"extra": [{"name": "PC", "colour": 1, "level": 0.8, "translator": "screen"}],
 "openrgb": {"host": "<the PC's address>", "port": 6742, "name": "PC", "devices": ["corsair", "asus"]}}
```

`name` is the light's name in `extra` (default PC); `devices` limits it to devices whose name
contains one of these (leave it out for all). Every device is set to its Direct mode in the cover's
colour (or dark where the cover leaves lights off) and, when the glow ends, put back to the mode it
had. A PC that is asleep or without the server is skipped (one log line, tried again after 30 s);
the other lights are not held up. Give the PC a fixed address (router reservation).

The strip is painted like a glow of the cover: the cover is read in 16 columns for each half,
each column taking its strongest colour; every segment blends between the two columns at its
place, the "upper" segments of the map (`"upper": [..]`) from the cover's top half, the rest
from its bottom half; the gradient sways slowly left and right (a small step every 4 s, sent
only when a segment changes).

Legs: `"heights": {"16": 0, ..}` (0 top, 1 floor) puts segments on a leg; they take the cover's
left or right edge from top to bottom. Pattern `legs` paints them red (top) to violet (floor).
`"landmarks": {"name": segment}` names places on the strip for later use.

## Tests

From this folder, with the helper's Python (it has `pyatv` and `aiohttp`):

```sh
~/.homebridge/appletv-enhanced/.venv/bin/python3 -m unittest discover -s tests
```

Nothing real is touched: no Apple TV, light, plug, bridge or TV is contacted, and the files
the helper keeps are written to a temporary folder.

- **Scenario traces** (`tests/test_scenarios.py`): a fake home (`tests/world.py`) with
  Homebridge's bridges (scene switches, the power supply, the lights), the Tapo lights, the
  Apple TV's now playing state, the glow engine and the PC's OpenRGB, on a clock that moves
  only when told. Each scenario (the glow following covers, pausing and handing back, dark
  covers, the engine going down, the album switch and conditions, a light switched off from
  outside, test patterns, scenes set again, a power cut with the light off or on, ...) records
  every request the helper makes and every line it logs, compared with `tests/golden`.
- **Routes** (`tests/test_routes.py`): every HTTP route, the login and CORS headers, and the
  failure answers, with fakes behind them.
- **Units** (`tests/test_units.py`): the plug scan, the hub sensors, saving and setting a
  light's looks, Tuya frames and the small helpers.
- **YouTube covers** (`tests/test_youtube.py`): the screen picked from iSponsorBlockTV's config,
  the link's event stream, the title check, and when the cover goes up or comes down.

When a change to the behaviour is wanted, record the new traces and look at what changed
before committing them:

```sh
NPH_RECORD=1 ~/.homebridge/appletv-enhanced/.venv/bin/python3 -m unittest discover -s tests
git diff tests/golden
```
