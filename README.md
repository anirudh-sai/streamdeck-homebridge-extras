# streamdeck-homebridge (extras)

Elgato Stream Deck plugin that controls devices connected to a Homebridge server.
This is a private fork of [sergey-tihon/streamdeck-homebridge](https://github.com/sergey-tihon/streamdeck-homebridge)
(based on upstream 1.6.1) with extra actions for the Stream Deck+ dials and keys.

## Actions

From upstream:

- **Switch**: turn a device on or off.
- **Set** / **Adjust**: set a characteristic (brightness, hue, saturation, colour temperature, ...) to a value, or step it.
- **Config UI**: open Homebridge UI.

Added in this fork:

- **Sensor Readout**: any readable characteristic (temperature, humidity, battery, ...) on a key or dial strip.
- **Air Quality**: rating, PM2.5 and PM10 of an air quality sensor on one dial strip. The rating is the sensor's own, unless PM2.5 or PM10 is worse. Long values shrink, then scroll once.
- **Now Playing**: what an Apple TV is playing, with artwork, app icon and progress, through the helper (see below).
  - Dial: turn for volume (step configurable), press for play/pause, or press and turn to skip tracks (optional). The strip shows the volume: a Homebridge fan's rotation speed if one is picked (e.g. a HomePod volume), else the LG TV's.
  - Keys: play/pause, skip back/forward (seconds configurable), previous, next. A key shows the whole cover, one quarter of a cover across a 2 × 2 block of keys, or a button icon.
- **TV Input**: switch a TV between its inputs (HDMI ports, apps), e.g. with homebridge-webos-tv.
  - Dial: press and turn to pick, release to switch (a plain turn does nothing), or tap an input. In a Dial Stack it switches 1.5 s after the dial stops.
  - Key: one input, or the next one.
  - Rename inputs, set their order, and leave some out. A TV that is off is turned on first.
- **AC** (e.g. LG ThinQ): temperature, mode, fan speed and swing on a dial strip, or one control per key.
  - Power only by press-and-turn: right turns on (the AC's main switch first, if it has one), left at the lowest fan speed asks "Turn off the AC?".
  - Tap for swing, double tap for the next mode (Cool, Dry, Viraat, Diet Cool, Fan).
  - The mode switches are the truth for the mode. A display-light chip shows the AC's light.
- **Air Purifier** (e.g. Dyson): fan speed 1–10 and Auto on the dial, Night mode (press-and-turn), continuous monitoring (double tap), and info pages (tap): air quality and filter life. The status dot shows the air quality colour while on, grey when off.
  - Commands go one at a time and are checked 1 s after the dial stops, because the Dyson drops commands sent less than a second apart. While on, the fan speed decides what is shown: 0% is Auto.
- **Energy Meter**: watts, volts, amps and kWh of one plug, read through the helper.
  - Works with Tapo plugs (P110, P115, P116M and other Matter models), Tuya plugs, WiZ sockets and Homebridge accessories with Eve power readings.
  - A missing reading is calculated with P = V × I and marked ≈.
  - A switched-off plug shows OFF with its values greyed out. Watts or amps above zero while off are shown in red.
  - Press or tap to read it again at once.
- **Energy Total**: tick several plugs and see their total watts, amps and kWh, and the average voltage.
- **TV Status** (LG webOS): power, the current input or app (inputs can be renamed, reordered and hidden), picture mode, brightness, and badges for SCREEN OFF, SDR / HDR / DOLBY VISION, GAME (Game Optimizer, which ALLM switches to) and HGIG or DTM, through the helper. The badges stay on one row and shrink to fit.
- **Sensors**: temperature and humidity of Tapo hub sensors (T310 / T315), with any number of sensors ticked (they take turns when too many to fit). When a ticked door sensor (T110) is open, the open doors are shown instead. Read through the helper from the Tapo hub.
- **TV Status** (LG webOS): power, the current input or app (inputs can be renamed), picture mode, brightness, and badges for SCREEN OFF, SDR / HDR / DOLBY VISION, GAME (Game Optimizer, which ALLM switches to) and HGIG or DTM, through the helper. The badges stay on one row and shrink to fit.
  - Dial: tap to step through the pages:
    - **Status**: as above.
    - **Inputs**: press and turn to pick, release to switch (in a Dial Stack, 1.5 s after the dial stops).
    - **Brightness**: with **Brightness from** set to the TV's backlight bulb in Homebridge (e.g. homebridge-webos-tv's). Turn to adjust; it is set directly, like the Adjust dial, and Adjust dials on the same bulb follow at once. The Status page shows this brightness too.
    - **Input**: the HDMI port (HDMI 1), the input's name, eARC: ON / OFF (whether the sound goes out over eARC now) and where the sound goes (over eARC: the name of the HDMI 2 input, e.g. the soundbar; else TV speakers, optical, ...).
  - Key: the Status page.
  - Frame rate, QMS, VRR, ALLM and the signal format are not shown: the TV's network API does not give them.

The helper URL, user and password are set once for the whole plugin, like the Homebridge login. Every Now Playing, Energy and TV Status action uses them.

## The helper

Now Playing, Energy Meter, Energy Total, Sensors and TV Status need a small helper on the Homebridge Mac:
[tools/nowplaying-helper](tools/nowplaying-helper/README.md). It talks to the Apple TV
with pyatv, reads the plugs directly and keeps a connection to LG TVs, because Homebridge UI's API does not pass these on.
It can require a username and password (Basic auth). Setup and updating are in its README.

## Installation

Download `com.sergeytihon.homebridge.streamDeckPlugin` from this fork's
[releases](https://github.com/anirudh-sai/streamdeck-homebridge-extras/releases) and
double-click it. It replaces the Homebridge plugin and keeps your existing buttons.
For Now Playing, Energy Meter, Energy Total or TV Status, also install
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
