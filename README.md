# streamdeck-homebridge (extras)

Elgato Stream Deck plugin that controls devices connected to a Homebridge server.
This is a fork of [sergey-tihon/streamdeck-homebridge](https://github.com/sergey-tihon/streamdeck-homebridge)
(based on upstream 1.6.1) with extra actions for the Stream Deck+ dials and keys.

## Actions

From upstream:

- **Switch**: turn a device on or off.
- **Set** / **Adjust**: set a characteristic (brightness, hue, saturation, colour temperature, ...) to a value, or step it. Adjust dials show the current value at once, follow changes made elsewhere (Home app, automations) and show % on percent values.
- **Config UI**: open Homebridge UI.

Added in this fork:

### Smart Panel (key or dial)

One action that shows whatever matters now, drawn and controlled as the action it shows. Put it on any number of keys and dials; each gets a slot (1 to 12), and slot 1 gets the most important thing.

- **Borrows your setups**: it uses the settings of your Now Playing, TV Status, Air Purifier, AC, Air Quality, Sensors, Sensor Readout, Energy Meter, Energy Total and Scene Status actions (kept in the shared settings once seen), and adds no polling of its own beyond light background checks.
- **Priorities**: during a power cut (the power switch off for 10 s) the inverter total (an Energy Total labelled "Inverter…"); then Now Playing while something plays (kept on a dial for 2 minutes after the last play, then on one key until the Apple TV reports nothing playing; the layout goes back to Auto after 30 s with nothing playing); TV Status while the TV is on; then the purifier, the sensor panel and the scene. A room rated Warm or Hot with the AC off brings the AC controls to a dial.
- **Dials get controls, keys get readings**: dials take Now Playing, TV Status, the AC, the purifier (only while it is on) and the scene dial; keys take the readings: the energy total, busy plugs, sensors, motion, doors, power supply, PM2.5, PM10, filter life (below 15 %), Sensor Readouts.
- **Never empty, never the same thing twice**: the scene status, sensor status, air rating and totals each show once. Spare keys show what the panels on screen keep off their front page, then plugs that draw power (never an off plug), then the other circuit total. In a power cut no plug readings and no mains circuit total.
- **Scene dial**: the Sensors panel with all its pages (tap to step through them); a turn brings up the scene switcher, and after 10 s untouched it goes back. With the temperature already shown elsewhere it starts on the scene page. With the scene on screen, no Bedroom or per-scene keys; the scene key and Movie Mode only where space is left.
- **Energy meters**: any plug the helper reads can show, without its own action. A plug shows while it draws over 200 W, or over its Energy Meter's own Smart Panel mark (e.g. 5 W to show it whenever it is on).
- **Layouts**: a layout key steps through Auto (Now Playing on a dial), Album art (the cover over a 2 × 2 block of keys), Now Playing (the cover plus skip and track keys) and Controls (scene key and Movie Mode first). The layout follows the TV by itself: Apple Music on the Apple TV's input → Album art; video → Auto, or Now Playing with the TV screen off; it switches once an app or input has held for a few seconds.
- **Stable placement**: each thing goes back to the dial it first showed on in a layout (remembered across restarts); keys keep their groups (power, then sensors and air, then scene controls; air keys together in a row or a 2 × 2 corner). A panel you touch stays put for 10 s.
- **A Smart Panel alone on its page** shows one thing at a time:
  - Now Playing while something plays; with nothing playing, the sensor panel (the purifier while PM2.5 is above 50).
  - While something plays and PM2.5 is above 50, Now Playing and the purifier's air page take turns 30 s each; a turn on the air page goes back to Now Playing for a minute.
  - In a power cut, the inverter total and Now Playing take turns.
  - For 10 s after the last change: TV Status on any change on the TV (power, screen, input, app, sound, picture badges; volume and mute only when Now Playing is not on screen), the sensor panel when a door opens, motion starts or the scene changes.
- **Several Stream Decks** show the same: the helper keeps one shared state (layout, flashes, slots, events), and the power supply and scene-set times, so every Stream Deck on any Mac shows the same times.

### Now Playing (key or dial)

What an Apple TV is playing, through the helper.

- Artwork with the app badge, title, series / episode or artist, app name, and a progress bar with elapsed and remaining time. App Store icons for apps without one.
- Format badges as Apple Music shows them: Lossless, Hi-Res Lossless, Dolby Atmos and Dolby Audio (the format actually playing), drawn from the real marks on a frosted tile; Dolby Vision on the cover keys while the TV plays Dolby Vision.
- Titles too long to fit scroll through once, on the dial and across the bottom pair of 2 × 2 cover keys.
- Dial: turn for volume (step configurable), press for play / pause, optional press and turn to skip tracks. The volume is a Homebridge fan's rotation speed if picked (e.g. a HomePod volume), else the LG TV's own (with the TV speakers). A turn shows a volume screen for 2 s with where the sound goes (eARC device or TV speakers). Muted shows too, including a mute from the Apple TV remote over eARC.
- Long touch on the dial strip: Shuffle and Repeat (where the app supports them, e.g. Apple Music, Podcasts); turn to pick, tap or press to change. Captions cannot be controlled over the Apple TV's remote protocol.
- Keys: play / pause, skip back / forward (seconds configurable), previous, next. A key shows the whole cover, one quarter of a cover across a 2 × 2 block, or a button icon.

### TV Status (key or dial, LG webOS)

- Status page: power (OFF, SCREEN OFF), the input or app with its icon (the Apple TV's current app on its input, an HDMI icon on HDMI inputs), picture mode, brightness and volume, and badges: SDR / HDR10 / Dolby Vision, GAME (Game Optimizer, which ALLM switches to), HGIG or DTM. Badges stay on one row and shrink to fit.
- Dial pages (tap): Status, Inputs (press and turn to pick, release to switch), Brightness (the TV's backlight bulb in Homebridge, set directly), Volume, and Input (the HDMI port, eARC: ON / OFF and where the sound goes).
- Volume: the TV's own with the TV speakers, a picked Homebridge fan with eARC. A turn on the Status page shows the volume screen for 2 s. Muted shows as a crossed-out speaker.
- Inputs can be renamed, reordered and hidden. A failed switch says why. The dial goes back to the Status page when something changes and it has been left alone for 10 s.
- A Show setting fixes a dial to one page, so several dials can each show one.
- Not shown: frame rate, QMS, VRR, ALLM and the signal format (the TV's network API does not give them).

### TV Input (key or dial)

- Switch a TV between its inputs (HDMI ports, apps), e.g. with homebridge-webos-tv. Dial: press and turn to pick, release to switch (a plain turn does nothing), or tap an input; in a Dial Stack it switches 1.5 s after the dial stops. Key: one input (lit while on screen) or the next one.
- Rename inputs, set their order, and leave some out. A TV that is off is turned on first.

### Scene Status and Scene Controller (key or dial)

From one shared scene setup: a stateful switch per scene, plus the scene logic's switches (scene set, executing / lock, trigger).

- **Scene Status**: the scene that is set and whether setting it worked (set, setting, failed, no scene). Any change of the scene switches shows as setting until the scene logic confirms it; two scene switches on together count as setting, and as an error only after 5 s. A tap after a failure retries. The time since the scene was set is kept across restarts and only resets on a real change.
- Optional extras in the setup: per-scene names during a power cut and a power-cut line; Movie Mode (named over the scene, with a clapperboard icon); bedroom lights; Sleep (bed) and Wake-up set (sunrise); Work from Home (briefcase); Monitor priority (a monitor); Auto On (a green / red AUTO ON chip); DAY / NIGHT chips. Scenes can be reordered.
- **Scene Controller**: each button does one thing: set one scene, Movie Mode on / off (on takes a double or long press), bedroom lights on / off, or reset. Dynamic: shows the scene status; press and turn to pick a scene (bedroom first, Reset scene last), set when a 3 s countdown ends. Reset scene runs the scene logic again: with Sleep on, a bedtime delay switch on; otherwise Scene is set off; then the trigger on.
- **Table light album colours** (helper): while Apple Music plays, under the same conditions as the scene looks, a multicolour light strip glows with the cover: read in columns for its top and bottom halves, each segment blended at its calibrated place across the desk, swaying slowly; other lights take a colour or a slice of the cover's height; every light changed is put back afterwards. An optional switch turns it on and off. Calibration patterns (blocks, rainbow, split, spots) map the strip's segments as seen from the seat.
- **Table light** (in the scene setup, run by the helper): a Tapo bulb or light strip takes each scene's saved look (colour, lighting effect or segment mood) once the scene is fully set, only if the light is on, mains power is on and the picked accessories are on / off. Save a look per scene from the light's current state. Setting the same scene again puts the look on again.

### Sensors (key or dial)

Tapo hub sensors (T310 / T315 temperature and humidity, T110 doors, T100 motion) and Tuya door / climate sensors, read through the helper.

- Status: temperature and humidity with a comfort word (Comfortable, Warm, Hot, Cold, Humid, Dry); several sensors list a row each and take turns when too many. LOW BATT and offline sensors marked. Sensors can be renamed.
- An open door shows the open doors in red; all shut shows Closed in green.
- Dial pages (tap): status, Climate (temperature even while a door is open, offered then), Motion (detected or clear, and when last seen, from the hub's trigger log), Scene (the scene status), Doors, Power supply (mains on and for how long with the last outage, or how long a power cut has lasted).
- News shows by itself for 30 s: the motion page when motion starts, the status when a door opens, the scene page when the scene changes.
- A Show setting fixes a button to one page.

### Air Purifier (key or dial)

For AirPurifier accessories (tested with homebridge-dyson-pure-cool).

- Dial: turn for fan speed 1–10 and Auto, press for power, press and turn for Night mode or continuous monitoring, tap for the info pages (air quality, filter life). The status dot shows the air quality colour while on. PM above 60 shows the air page by itself until both are below 30.
- Commands go one at a time and are checked 1 s after the dial stops, because the Dyson drops commands sent less than a second apart.
- Keys, one control each: power, fan speed, fan up / down, Auto, Night mode, continuous monitoring, info.

### AC (key or dial, e.g. LG ThinQ)

- Dial: temperature, mode, room temperature, fan speed (or AUTO), swing and the display light. Turn for temperature; push and turn for fan speed; tap for swing, double tap for the next mode.
- Power only by press-and-turn: right turns on (the AC's main switch first, if it has one), left at the lowest fan speed asks "Turn off the AC?".
- An optional main switch (the AC's smart plug): while it is off the AC is greyed out under a warning, and a press turns the plug on.
- Keys, one control each: power, temperature up / down, fan speed, swing, Jet, display light, each mode.

### Energy Meter and Energy Total (key or dial)

- **Energy Meter**: watts, volts, amps and today's kWh of one plug, read directly through the helper: Tapo plugs (P110, P115, P116M and other Matter models), Tuya plugs, WiZ sockets and Homebridge accessories with Eve power readings. A missing reading is calculated (P = V × I) and marked ≈. An off plug shows OFF with greyed values (red if it still draws). Press to read it again. A Smart Panel mark sets when it shows on a Smart Panel.
- **Energy Total**: tick several plugs and see their total watts, amps and kWh and the average voltage, marked ≈ when partial or calculated. Label one "Inverter…" and one "Power Circuit" for the Smart Panel's power-cut handling.

### Air Quality and Sensor Readout (key or dial)

- **Air Quality**: rating, PM2.5 and PM10 of one sensor on one strip, coloured on Dyson's scale. The rating is the sensor's own unless a PM level is worse. Long values shrink, then scroll once.
- **Sensor Readout**: any readable characteristic (temperature, humidity, air quality, PM, CO2, VOC, Eve power, battery, binary sensors), colour-coded by level, greyed when Homebridge stops answering.

### General

- **Blackout**: every key and dial strip of the plugin goes black while no one is home, or while Sleep is on and the table light is off (all read from Homebridge; picked in the scene setup under Screen blackout). Either ending brings them back; a touch shows them for 30 s.
- Homebridge is polled in the background (presses never wait for it), with the browser's own JSON parser so drawing never stalls.
- Images are drawn transparent with outlined text, so they read on any Stream Deck wallpaper.
- The helper URL, user and password are set once for the whole plugin, like the Homebridge login.

## The helper

Now Playing, Energy Meter, Energy Total, Sensors, TV Status, the Smart Panel's shared state and the table light need a small helper on the Homebridge Mac:
[tools/nowplaying-helper](tools/nowplaying-helper/README.md). It talks to the Apple TV
with pyatv, reads the plugs directly and keeps a connection to LG TVs, because Homebridge UI's API does not pass these on.
It can require a username and password (Basic auth). Setup and updating are in its README.

## Installation

Download `com.sergeytihon.homebridge.streamDeckPlugin` from this fork's
[releases](https://github.com/anirudh-sai/streamdeck-homebridge-extras/releases) and
double-click it. It replaces the Homebridge plugin and keeps your existing buttons.
For Now Playing, Energy Meter, Energy Total, Sensors, TV Status or the table light, also install
`nowplaying-helper.zip` from the same release on the Homebridge Mac.

## Compatibility

- Homebridge 1.6 or later, with Homebridge UI
- Stream Deck 6.5 or later, on macOS 12+ or Windows 10+. The dial actions need a Stream Deck+.
- Helper: macOS, with the Python of Apple TV Enhanced's venv (it already has pyatv, aiohttp and cryptography)

## Credits

- [sergey-tihon/streamdeck-homebridge](https://github.com/sergey-tihon/streamdeck-homebridge), the upstream plugin
- [Homebridge](https://homebridge.io)
- [pyatv](https://pyatv.dev)
- [elgatosf/streamdeck-plugintemplate](https://github.com/elgatosf/streamdeck-plugintemplate)
- [sieteunoseis/streamdeck-homebridge-switch](https://github.com/sieteunoseis/streamdeck-homebridge-switch)
