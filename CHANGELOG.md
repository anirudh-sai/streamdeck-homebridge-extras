# Changelog

## [1.9.2.0] - 2026-12-02

- Air Quality strip shows the sensor's own rating (e.g. Excellent) again. It switches to the PM2.5 / PM10 level, on Dyson's scale, only when that is worse than the sensor's rating. Before, any sensor with PM readings showed Dyson's best level, Good, instead of Excellent

## [1.9.1.0] - 2026-12-02

- Fixed the 1.9.0.0 package, which was missing the plugin code (no action worked). Same features as 1.9.0.0

## [1.9.0.0] - 2026-12-02

- New TV Input action. It switches a TV between its inputs (HDMI ports, apps). On a dial, turn to pick an input, then press, or tap an input on the strip. On a key, it switches to one chosen input (the key lights up while that input is on screen) or to the next input. A TV that is off is turned on first and then switched. Works with Television accessories such as homebridge-webos-tv. Only inputs shown in the Home app are listed
- Now Playing keys have a press setting: play/pause, skip back, skip forward (seconds configurable, default 10), previous, next, or nothing
- Now Playing keys have a display setting: the whole cover, one quarter of a cover spread over a 2 × 2 block of keys (app badge top-left, pause sign top-right, title and progress across the bottom pair), or a button icon
- Now Playing helper: new skip_forward and skip_backward commands (restart the helper after updating)

## [1.8.8.0] - 2026-12-02

- Air Quality strip: lighter text outline and shadow

## [1.8.7.0] - 2026-12-02

- Air Quality strip is drawn as one image with outlined, shadowed text, so it reads on any strip background
- PM2.5 and PM10 use Dyson’s scale and colours (Good, Fair, Poor, Very poor, Extremely poor, Severe: green, yellow, orange, red, pink, purple), on the Air Quality strip and in Sensor Readout. The strip’s rating is the worse of the two PM levels
- Readout colours use the same palette

## [1.8.6.0] - 2026-12-02

- Air Quality strip: the µg/m³ unit is bigger and sits right after each PM value

## [1.8.5.0] - 2026-12-02

- Air Quality strip redesigned to use the whole strip: coloured dot with the rating in white, sensor name top right, bigger PM2.5 and PM10 labels and large coloured values

## [1.8.4.0] - 2026-12-02

- Added Air Quality action (dial strip) to the actions list: the air quality rating, PM2.5 and PM10 of one sensor together, each coloured by level

## [1.8.3.0] - 2026-12-02

- Now Playing dial: a title too long to fit scrolls through once when it first appears, then stays still
- Sensor Readout dial set to Air Quality shows the rating, PM2.5 and PM10 of the same sensor together, each coloured by level
- Adjust dials show a % sign on percent values (brightness, volume, fan speed)

## [1.8.2.0] - 2026-12-02

- Now Playing dial: title, details and app name spread over the artwork height, with a dark halo so text and progress bar stay readable on light backgrounds

## [1.8.1.0] - 2026-12-02

- Now Playing images are transparent, so the dial strip and key sit on the Stream Deck background like other actions; the app badge has a transparent gap instead of a black ring
- Now Playing shows App Store icons for Apple's own apps (Music, TV, Movies, Podcasts, Fitness) and for JioCinema (JioHotstar)
- Icons for apps without one are re-requested every 10 minutes, not on every poll
- Helper: `/appicon` returns the icon of the app the plugin asked for, so switching apps cannot show the wrong icon; a failed lookup is retried after a minute instead of never

## [1.8.0.0] - 2026-12-02

- Added Now Playing action for Apple TV (dial strip and key): artwork with app badge, title, series/episode or artist, app name, progress bar with elapsed and remaining time. Dial press or key press plays/pauses, dial turn changes volume
- Added Now Playing helper (`tools/nowplaying-helper`), a small pyatv service for the Homebridge Mac. Homebridge's API drops Apple TV Enhanced's title/artist characteristics, so the action reads from the helper
- Fixed dial release being reported as a second dial press

## [1.7.1.0] - 2026-12-02

- Adjust dials now show the current value as soon as they appear, and follow changes made elsewhere (Home app, automations)
- A dial keeps its own value for 3 s after a turn, so polling does not make it jump back
- Polling runs on a Web Worker timer, which the hidden plugin page does not throttle
- Logs delayed polls and the first failed Homebridge request to the plugin log

## [1.7.0.0] - 2026-12-02

- Added Sensor Readout action (key and Stream Deck+ dial): live temperature, humidity, air quality, PM2.5/PM10, CO2, VOC, Eve power (W, kWh, V, A), battery and binary sensors, colour-coded by level
- Readouts grey out when Homebridge stops answering, instead of freezing on the last value

## [1.6.1.0] - 2026-01-11

- Add accessories list refresh button
- Replaced colored icon with white icon

## [1.6.0.0] - 2025-12-28

- Added Dial Support (#49)
- Update StreamDeck SDK (WebSocket API)
- Migration to Elgato CLI
- Dependencies update (.NET 10, Fable 5, Node 22)

## [1.5.0] - 2023-12-28

- Reusable SDK components, styled to SdPi guidelines
- Dependencies update, Fun.Build and .NET 8 (#31)

## [1.4.0] - 2023-01-01

- Added configurable interval for Switch action state auto-update #7
- Removed analytics #20
- Removed warning response when Homebridge does not change state immediately
- Auth token caching
- F# SDK aligned with [Changes in Stream Deck 6.0](https://developer.elgato.com/documentation/stream-deck/sdk/changelog/)
- Dependencies update (Fable 4, React 18, Feliz 2, Elmish 4 and more)

## [1.3.1] - 2022-03-27

- Fix version in manifest.json

## [1.3.0] - 2022-02-27

- Improved Host validation pattern
- Improved PI error messages
- Relaxed Homebridge schema requirements
- Fallback for layout unavailability
- Exception analytics
- Dependencies update

## [1.2.0] - 2022-02-09

- New accessory selector show all accessories and disable not compatible accessories
- Added support for accessories outside of room layout
- Added loading indicator when waiting for Homebridge responses
- Added reset button option when device is no longer available
- Added timeouts for Homebridge API calls
- Improved error handling and user error message

## [1.41.0] - 2022-01-29

- Added `Set state` action

## [1.0.0] - 2022-01-27

- Initial release
- Added `Switch` action that allow you toggle on/off you accessories or their features
- Added `Config UI` action open web ui of connected Homebridge server
