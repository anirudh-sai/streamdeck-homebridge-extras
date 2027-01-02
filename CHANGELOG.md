# Changelog

## [1.50.30.0] - 2027-01-02

- Smart Panels: Claude Code working or waiting for you takes a key ahead of the purifier's filter and the mains key while the mains is on, and no longer pushes a plug off its key

## [1.50.29.0] - 2027-01-01

- New Claude action (key or dial): what Claude Code is doing on the Mac with the helper: working, waiting for you, or idle, with the project and how long. A press shows the plan's 5-hour and weekly usage for 20 s. Needs Now Playing helper 1.71.0 and the hooks from tools/claude-status (see its README)

## [1.50.28.0] - 2026-12-31

- Now Playing: artwork shows for apps that add it a moment after playback starts (JioHotstar). Needs Now Playing helper 1.70.1
- Outage watch: no false power cut when the Mac or the helper freezes for a few seconds (every plug then answers late at once). Real power cuts are noticed as fast as before

## [1.50.27.0] - 2026-12-28

- Freshener: spray and refill reset work from a Stream Deck on another Mac too, through the Now Playing helper. The Stream Deck next to the freshener's helper app carries them out, once each and never late

## [1.50.26.0] - 2026-12-26

- Washer: pause, resume and start from the Washer key or dial (and on Smart Panels). Press the dial, or hold the key, and press again within 5 s: a running cycle pauses, a paused one resumes, and an idle washer starts the course selected on it. Drain/Spin now works from a key the same way. Needs Remote Control on, and commands allowed in the washer plugin
- Freshener: hold the key or dial, then press again within 5 s, to reset the refill count after putting in a new refill (it doesn't spray). Needs the current helper app (tools/airfreshener-helper)
- Freshener: a Stream Deck on another Mac shows the last spray and the battery too, shared through the Now Playing helper (spraying stays on the Mac with the helper app)

## [1.50.25.0] - 2026-12-26

- Freshener: battery level, and a warning when the batteries are low (at the end the freshener confirms sprays without spraying) or when its built-in timer is on. Needs the current helper app (tools/airfreshener-helper)

## [1.50.24.0] - 2026-12-26

- Smart Panels: the Freshener shows on a key for 2 min after a spray, ahead of the plugs, and otherwise only on a key nothing else needs. Not while a Freshener key or dial of its own is on the page. There, spraying takes two presses within 5 s

## [1.50.23.0] - 2026-12-26

- New Freshener action (key or dial): when the bathroom air freshener last sprayed and why; a press sprays now
- Bathroom freshener: a Recent shower switch in the Scene Controller setup: once it turns on, the bathroom is sprayed once when it is empty, whatever the time since the last spray and the humidity

## [1.50.22.0] - 2026-12-26

- Bathroom freshener: with a bathroom light and door sensor picked in the Scene Controller setup (and a humidity sensor), the Stream Deck on the Homebridge server sprays a Godrej Aer Smart Matic over Bluetooth, through a small helper app (tools/airfreshener-helper), once the bathroom is empty: if the last spray was over 30 min ago, or the light was on for over 5 min with the humidity at 80% or less. Also once when Someone home turns on; never on a schedule or while no one is home

## [1.50.21.0] - 2026-12-18

- TV Status shows the Apple TV's app again while it plays, even when the Apple TV's power reading still says off

## [1.50.20.0] - 2026-12-17

- Washer energy page: today's energy and the last wash's, and the last 24 hours as bars, like the SmartThings app's hourly history (washer plugin 0.4.4 or later)

## [1.50.19.0] - 2026-12-17

- Washer: pages, like the purifier's. A tap on the strip (or a key press) steps through the cycle, maintenance (washes until the drum needs cleaning, out of the washer's target, and the last clean) and energy (this month's bill and kWh, lifetime energy and water, live power where the washer measures it). The page goes back to the cycle when the washer's state changes (last minutes, done); a dial press on another page also goes back. Drain/Spin is started with the dial press only

## [1.50.18.0] - 2026-12-17

- Washer: with no cycle running (and once done), the key and strip show when the drum needs cleaning (washes left, amber at 1 or due), this month's energy and cost, and the washes of the last 7 days with the most used course (washer plugin 0.4.0 or later)

## [1.50.17.0] - 2026-12-17

- New Washer action (key or dial) for homebridge-samsung-washer-local 0.3.0 or later: course, stage and time left, read from the washer plugin's status (port 8582 of the Homebridge host unless set). A dial strip shows the stages and, once the cycle is done, a press, then a second press within 5 s, turns on the washer's Drain/Spin switch in Homebridge; it says so instead when Smart Control (Remote Control) is off or the washer plugin has commands off
- Smart Panels: the washer, once a Washer action is set up, shows on a key while a cycle runs, and moves to a dial strip for the last 10 minutes, during Drain/Spin and once done (up to 3 hours), with the Drain/Spin suggestion. No automation: a drain only starts from a press, or from your own HomeKit automation

## [1.50.16.0] - 2026-12-16

- TV Status, Now Playing and Smart Panels: the volume from a picked fan (the Apple TV's volume) no longer drops to 50%. The Apple TV sometimes reports 50 on an app or playback change while the volume heard stays the same; a jump straight to 50 is now ignored, and the strip and the next turn keep the last level until a real change arrives

## [1.50.15.0] - 2026-12-14

- Smart Panels: no scene key while a dial on the strip shows the scene; the key goes to another reading or control

## [1.50.14.0] - 2026-12-11

- Outage watch: Power goes off only once every Power Circuit plug stops answering (a failed read, not found by the helper, or no answer for 5 s), with one Inverter Circuit plug still answering; a slow helper or Wi-Fi (healthy plugs sometimes take over 4 s) or one plug failing now and then no longer turns it off. Back on once a Power Circuit plug answers again for 18 s. Each decision logs every circuit plug's latest read
- Outage watch: the wait before Power goes back on no longer restarts each time a plug read is still on its way, so Power returns 18 s after the plugs do (it took minutes)

## [1.50.13.0] - 2026-12-11

- Smart Panels: a motion or an opened door shows on one dial only; the scene dial stays on the scene while a sensors dial is on the strip
- Outage watch (temporary, in place of a phone automation): the Stream Deck on the Homebridge Mac turns the Scene Controller's Power switch off once 2 or more Power Circuit plugs stop answering (no answer within 2 s, an Inverter Circuit plug still answering), and back on after they answer again for 18 s, if it turned it off. Uses the plug reads that show the watts; a new "Outage watch" switch in the Scene Controller turns it off (none picked: on)

## [1.50.12.0] - 2026-12-10

- Purifier dial: no page dots; PM2.5 and PM10 side by side and larger; the Night and Monitor chips larger, easier to read at a glance
- Smart Panels: no PM10 key beside the purifier dial (the dial shows PM10 now); the key goes to another reading
- Smart Panels: a humidity key (the room's humidity as its value) fills a spare key before the scene key, so the scene no longer shows twice beside the scene dial; not beside a sensors dial (it shows the humidity), where a plug drawing power takes the key
- Smart Panels: the scene key first among the spare keys when no dial shows the scene status; with the scene dial on the page it stays last

## [1.50.11.0] - 2026-12-10

- Glow helper 1.13.4: a dark cover with a slight magenta tint from JPEG compression no longer glows pink
- Helper 1.69.3: the Stream Deck spot on the table strip shows red again during a power cut (green once the power is back)
- Both helpers: tests for the glow, the scenes, the power cut and the HTTP API (see each helper's README), and the code split into smaller functions; nothing else changes

## [1.50.10.0] - 2026-12-08

- Sensor panel: no scene popup also when the Smart Panel's scene dial (a sensor dial resting on the scene) shows the scene

## [1.50.9.0] - 2026-12-08

- Sensor panel: no longer jumps to the scene page on a scene change while a scene dial already shows the scene on the dial strip
- Helper: the album glow reaches all lights at once (about a second after the song settles); an OpenRGB PC can follow the glow LED by LED (fans, AIO, board), only while the PC is on (read from its plug's power)
- Glow helper: colours closer to the cover on LEDs (teals, pinks and reds), dark specks no longer read as red, fan LEDs follow dots and lines in the art

## [1.50.8.0] - 2026-12-07

- Scene picker: Reset scene logic also while Scene is set is off (last in the list); while Executing is on the list still changes to Album glow, Reset scene and Reset scene logic
- Helper: a light switched on from outside no longer pauses the album colours (only switching it off does, until the next song); turning the album colours' switch on ends such a pause

## [1.50.7.0] - 2026-12-07

- Smart Panel scene dial: a plain turn picks right after a scene was set (it was ignored for up to 10 s, until the dial went back to the sensor status)
- Scene picker: while the scene logic runs (Executing on), it offers only Album glow, Reset scene and Reset scene logic (the trigger, the lock and Scene is set off); otherwise as before

## [1.50.6.0] - 2026-12-07

- Smart Panel: on another input (a Mac on the TV), Apple Music playing on the Apple TV switches to the Album art layout too; back to Auto 30 s after it stops. Video there still leaves the layout on Auto

## [1.50.5.0] - 2026-12-07

- Now Playing picker: Shuffle and Repeat follow what the Apple TV reports again (also while AutoPlay is on); the order stays AutoPlay, Shuffle, Repeat

## [1.50.4.0] - 2026-12-07

- Now Playing picker: AutoPlay first, then Shuffle and Repeat; while AutoPlay is on (Apple Music greys out shuffle and repeat), AutoPlay's status is shown on its own

## [1.50.3.0] - 2026-12-07

- Blackout switch: only while Sleep is off; with Sleep on, the keys go black as before (Sleep on and the table light off)

## [1.50.2.0] - 2026-12-07

- Blackout: every key and dial strip also goes black while a picked switch is on (scene setup, Screen blackout: Blackout switch, e.g. a room's "off" state); a touch shows them for 30 s, as before

## [1.50.1.0] - 2026-12-07

- Scene Status (and the Sensors panel's scene page): purple music notes in the top corner while the album glow switch is on, beside the Sleep, wake-up, Work from Home, monitor and Movie Mode icons

## [1.50.0.0] - 2026-12-07

- Scene Controller: Album glow on / off, as an entry in the picker (turn, or the Dynamic key's presses) and as a button of its own; it toggles the Album colours switch picked in Scene setup, Table light (shown only when one is picked)
- Album glow (helper 1.60.0): the colours now come from a separate glow helper (`tools/glow-helper`, `glow-helper.zip`), so changes to the glow need no restart of the Now Playing helper; install it once beside the helper (see its README). The glow itself is unchanged

## [1.49.1.0] - 2026-12-06

- Now Playing picker: when the app offers no shuffle or repeat (paused, or an app without them), AutoPlay's status is shown on its own; paused, an app keeps the shuffle and repeat it offered while playing (helper 1.57.3)

## [1.49.0.0] - 2026-12-06

- Now Playing: the Shuffle / Repeat picker (a long touch on the dial) is a scrolling list with a third row, AutoPlay, showing whether Apple Music will keep playing similar music when the queue ends (status only: the Apple TV does not accept this setting from a remote)
- Album colours (helper 1.57.2): the strip draws the cover left to right as a gradient, behind the monitor the main canvas, the legs the cover's edges top to bottom, the run under the desk and the table front an underglow, the floor light a second colour of its own; every segment at full brightness; only the cover's own colours (or ones next to them), with one-colour covers shaded from deep to light; accents as single-segment spots at the saved places nearest where they sit on the cover; deep dark colours (a navy) read as colour, near-greys (a black cover's faint cast) as neutral; a correction for strips that show yellows as orange
- Power supply on the table strip (helper 1.56.0): while the supply is out, the segment at a saved place glows red (the rest of the strip keeps its look, or stays off), green for 10 s once power is back, then the look from before; each change waits for the scene logic to finish

## [1.48.4.0] - 2026-12-06

- Album colours (helper 1.38.0): strip maps can put segments on legs ("heights", top to floor), which then take the cover's left or right edge from top to bottom, framing the desk; a legs calibration pattern; segments off in test patterns are fully dark; named places on the strip ("landmarks") for later features

## [1.48.3.0] - 2026-12-06

- Album colours (helper 1.37.0): a glow of the cover like a light show of its artwork: the cover read in 16 columns per half, each column's strongest colour, every segment blended at its place across the desk (the map's "upper" segments from the cover's top half, the rest from its bottom half), swaying slowly; full saturation so colours never wash out; light covers keep white and small strong accents (a logo) are kept. Other lights follow too (album-lights.json: a rank of the cover's colours, or a slice of its height), and every light changed is put back as it was afterwards

## [1.48.2.0] - 2026-12-06

- Album colours (helper 1.34.0): the strip map can give each segment its place across the desk ("positions", 0 left to 1 right from the seat, 0.5 the centre), so strips that run up legs, along the back and back again take the cover's colours where they are seen; new calibration patterns: split (red left half, white right half) and spots (single segments in their own colours)

## [1.48.1.0] - 2026-12-06

- Album colours (helper 1.33.1): the strip map can hold several runs ("rows", each left to right from the seat), each taking the same colours at the same place, for a strip laid in a U

## [1.48.0.0] - 2026-12-06

- Table light album colours (helper 1.33.0): while Apple Music plays, under the same conditions as the scene looks, a multicolour strip takes the cover's 3-6 dominant colours, placed as on the cover and blended; paused 30 s or a condition gone: the scene's look again. Scene setup, Table light: an optional Album colours switch to turn it on and off (none: always on). Calibration patterns for the strip's segment map

## [1.47.0.0] - 2026-12-06

- Now Playing: previous / next (keys, and press and turn on the dial) skip tracks only in Apple Music; for anything else (videos) they go 10 s back / forward, and the key shows the 10 s icon. Now Playing layout: the track keys only for Apple Music

## [1.46.2.0] - 2026-12-06

- Sensors power supply key: transparent over the wallpaper and using the whole key, laid out as the energy keys (bolt and "Mains" at the top, the state large, how long and the last cut below)

## [1.46.1.0] - 2026-12-06

- Scene Controller, Reset scene: no Scene persist switch (removed from the setup); with Sleep on, Bedtime delay on, otherwise Scene is set off, then the trigger on

## [1.46.0.0] - 2026-12-06

- Scene Controller picker (turn, or the Dynamic key's presses): a last entry, Reset scene (Reset bedtime while Sleep is on), set like the others after the countdown. With Sleep on: Bedtime delay on, Scene persist off, then the trigger on; with Sleep off: Scene is set off, Scene persist off, then the trigger on. Scene setup, Scene logic: new Scene persist and Bedtime delay switches

## [1.45.4.0] - 2026-12-06

- Scene Status: "Set 1h ago" instead of "Set 1 h ago"

## [1.45.3.0] - 2026-12-06

- Sensors power supply key redesigned as a solid dark card: a bolt badge (green / red) with "Mains", the state large (On / Power cut), how long, and the last cut

## [1.45.2.0] - 2026-12-06

- Smart Panel: once Now Playing gives up its dial (the existing timeouts), it stays on one key (the whole cover; a press plays / pauses) for as long as the Apple TV still reports media, until it shows nothing playing; everything before that is unchanged

## [1.45.1.0] - 2026-12-05

- Blackout: every key and dial strip also goes black while Someone home is off. All of it from Homebridge: scene setup, Screen blackout: Someone home (a switch or occupancy sensor) and Table light (its Homebridge accessory; without one, the helper's reading of the table light is used)

## [1.45.0.0] - 2026-12-05

- Night: with Sleep on and the table light off, every key and dial strip of the plugin goes black (a plugin cannot turn Stream Deck's backlight off; black keys look off). The table light turning on, or Sleep going off, brings them back as they were. A press, touch or turn while black shows them again for 30 s (and does nothing else); using them keeps them on. On every Stream Deck. Needs helper 1.31.0 (it reads the table light)

## [1.44.1.0] - 2026-12-05

- Power supply: the last cut's length is kept by the helper too and worked out there from when the cut started, so a Stream Deck that started (or was off) during a cut shows its full length, not just the part it saw. Needs helper 1.30.1

## [1.44.0.0] - 2026-12-05

- Power supply and scene times are the same on every Stream Deck: "mains on for", the last outage and how long ago the scene was set are shared through the helper (the newest observation wins), so a Stream Deck that was off, restarted or is on another Mac shows the same times. The helper keeps them across its restarts. Needs helper 1.30.0

## [1.43.2.0] - 2026-12-05

- Sensors power supply key: a dark tile tinted green (mains on) or red (power cut), so the text reads on a bright wallpaper

## [1.43.1.0] - 2026-12-05

- TV Status inputs: the list of connected inputs follows the TV as devices turn on or off (it was read again only when the app changed, so a device turned off stayed listed until an input switch); the helper log notes each change (helper 1.29.1)

## [1.43.0.0] - 2026-12-05

- Now Playing dial: a long touch on the strip opens Shuffle and Repeat (each with its state: ON / OFF, OFF / ALL / ONE); turn to pick, tap or press to change it (Repeat steps Off → All → One); a long touch again, or 6 s untouched, closes it. Only where the app playing supports them (Apple Music, Podcasts); press and turn still skips tracks. Captions cannot be controlled (the Apple TV's remote protocol has no command for them). Needs helper 1.29.0
- Helper 1.29.0: /nowplaying reports shuffle, repeat and whether the app can change them; commands shuffle and repeat

## [1.42.32.0] - 2026-12-05

- Now Playing: a live stream the Apple TV gives no title for (e.g. F1 TV) shows the app's name and "Live" instead of "Nothing playing"

## [1.42.31.0] - 2026-12-05

- Smart Panel: Now Playing keeps its dial for 2 minutes after the last play (paused or stopped; was 15 s, paused only), so after the layout goes back to Auto (30 s) it stays on a dial until then, and then gives the dial to something else

## [1.42.30.0] - 2026-12-05

- Sensors: while a door is open, a tap from the open doors goes to a climate page (temperature and humidity), then on to motion as before; a door opening still shows the doors by itself

## [1.42.29.0] - 2026-12-05

- Smart Panel: with nothing playing for 30 s (paused or stopped) on the Apple TV's input, the layout goes back to Auto (a layout picked with the layout key afterwards stays); the next start switches it again

## [1.42.28.0] - 2026-12-05

- Scene Status: the Movie Mode icon is a yellow clapperboard (the film strip read as a red box at that size)

## [1.42.27.0] - 2026-12-05

- Scene Status: a film strip in the top corner while Movie Mode is on, beside the other home icons (on the scene key, dial and the sensor panel's scene page)

## [1.42.26.0] - 2026-12-05

- Smart Panels: the scene dial stays the sensor panel with all its pages; with the temperature shown on another panel it starts on the scene page (taps still go through every page) rather than being held there
- Smart Panels: with the scene shown on the page, the scene key and Movie Mode go only where space is left (after the readings); Bedroom and per-scene keys still not

## [1.42.25.0] - 2026-12-05

- Smart Panels: with the scene shown on the page (the scene dial or a scene status key), no scene buttons (Movie Mode, Bedroom, a scene) in any layout, the Controls layout too
- Smart Panels: with the sensor panel on a key, the scene dial rests on the scene status (it showed the same temperature and humidity)

## [1.42.24.0] - 2026-12-05

- Smart Panels: the air purifier gives up its dial while it is off (it shows on a dial only when nothing else is left); the sensor panel (temperature and humidity) takes a dial, and the scene dial beside it rests on the scene status, so the two never show the same
- Smart Panels, Controls layout: the bedroom key comes with the controls, ahead of the readings

## [1.42.23.0] - 2026-12-05

- Helper 1.28.1, table light: the same scene set again (a reset) puts the scene's look on again once it is set; when a look is not put on, the helper log says why (a power cut, or which needed switches were not on / off)

## [1.42.22.0] - 2026-12-05

- Scene Status: a plugin reload no longer shows "Setting scene…" or restarts the time since the scene was set; only a real change of the scene switches does (the time is kept across reloads)

## [1.42.21.0] - 2026-12-05

- Homebridge poll: the accessories list is read with the browser's own JSON parser (the old one took about a quarter of a second each poll and held up all drawing, so scrolling titles paused every 2 s); the plugin log notes slow polls
- Now Playing: while a title scrolls, only the scroll draws the dial or cover key (a regular redraw sent late put the title back a step, which looked like a dropped frame)

## [1.42.20.0] - 2026-12-05

- Now Playing: title scrolling at 10 frames a second in slightly bigger steps (Stream Deck dropped frames at the faster rate); the plugin log notes each scroll's frame timing

## [1.42.19.0] - 2026-12-05

- Now Playing: smoother title scrolling on the dial and the 2×2 cover keys (even whole-pixel steps; each frame only redraws the title, over the rest drawn once)

## [1.42.18.0] - 2026-12-05

- Now Playing: on the 2×2 cover keys a title too long to fit scrolls through once across the bottom keys, as on the dial
- Smart Panels: no sensor panel beside the scene dial (it shows the sensor status at rest); the panel goes to the next thing, such as the purifier

## [1.42.17.0] - 2026-12-04

- Smart Panel alone on its page: while something plays and the air is poor, Now Playing and the purifier's air page take turns 30 s each

## [1.42.16.0] - 2026-12-04

- Smart Panel alone on a dial: while something plays, a turn on anything but Now Playing (the purifier's air page, a flash, the inverter) goes back to Now Playing and keeps it for a minute; the scene dial still turns to the scene switcher

## [1.42.15.0] - 2026-12-04

- Smart Panel alone on its page: the air counts as poor by PM2.5 (the AQI the purifier shows) above 50, not PM10; a turn on the purifier's air page while something plays goes back to Now Playing and stays there for a minute

## [1.42.14.0] - 2026-12-04

- Smart Panel alone on its page: while something plays and PM is above 50, Now Playing and the purifier's air page (PM2.5, PM10) take turns every 10 s

## [1.42.13.0] - 2026-12-04

- TV Status: the SCREEN OFF chip is darker with red text, as the scene status's AUTO ON chip when off, so it reads on any background

## [1.42.12.0] - 2026-12-04

- Now Playing: the Dolby Vision mark on the 2×2 cover keys is drawn as the Dolby Atmos one (Dolby's lockup on the same frosted tile, the same size and place); music formats are unchanged

## [1.42.11.0] - 2026-12-04

- Now Playing: the 2×2 cover keys show the Dolby Vision mark on the top-right key while the TV plays Dolby Vision, as they show Lossless and Dolby Atmos (the sound's format moves below it)

## [1.42.10.0] - 2026-12-04

- Smart Panels: muting or unmuting no longer brings up TV Status while Now Playing is on screen either (it shows mute already)

## [1.42.9.0] - 2026-12-04

- Smart Panels: a volume change alone no longer brings up TV Status while Now Playing is on screen (it shows the volume already)

## [1.42.8.0] - 2026-12-04

- Smart Panels: spare keys show what the panels on screen keep off their front page (the purifier's PM10 and filter, the sensor panel's climate, power supply, doors, motion), then only plugs drawing power (never an off one) and the other circuit total; the sensor panel key may show beside the scene dial (the dial shows the scene)

## [1.42.7.0] - 2026-12-04

- Smart Panels: with the scene shown on the page (the scene dial or a scene status key) no scene buttons (Movie Mode, Bedroom, a scene) are added, but in the Controls layout; no scene status key beside the scene dial; spare keys show plug readings instead

## [1.42.6.0] - 2026-12-04

- Smart Panel alone on a dial: the sensor panel is the scene dial again, so a turn switches the scene

## [1.42.5.0] - 2026-12-04

- Smart Panel alone on its page: with nothing playing, the sensor panel and the purifier take turns every 30 s again (the purifier stays while PM is above 50)
- Smart Panel alone on its page: with eARC on, a change of the volume fan picked in TV Status (its rotation speed) flashes TV Status, as the TV's own volume does
- TV Status: lighter text outline (the heavy one made small text look dark and smudged)

## [1.42.4.0] - 2026-12-04

- Smart Panel alone on its page: TV Status flashes on any change on the TV: on / off, the screen turning off or on, input, app, sound, picture badges and mode, mute and volume

## [1.42.3.0] - 2026-12-04

- Smart Panel alone on its page: no longer flips between the sensor panel and the purifier every 30 s (an old rotation still ran underneath)

## [1.42.2.0] - 2026-12-04

- Smart Panels: in a power cut no plug readings and no Power Circuit total (the sockets are off; the inverter stays)
- Smart Panels: the motion panel no longer shows beside the sensor status (it shows motion too)
- Smart Panels: no empty keys: with nothing else to show, the bedroom and a key per scene

## [1.42.1.0] - 2026-12-04

- Smart Panels: the purifier takes a dial only while it is on; off, the scene status takes the dial and the purifier goes to a key

## [1.42.0.0] - 2026-12-04

- Smart Panels on several Stream Decks show the same: the helper keeps one shared state (the layout, a lone panel's flash, the slots remembered, scene / sensor / TV events), each Stream Deck sending its changes and taking the newer ones (helper 1.28.0)

## [1.41.2.0] - 2026-12-04

- Smart Panel alone on its page: with nothing playing it stays on the sensor panel (the purifier panel while PM is above 50), no more taking turns

## [1.41.1.0] - 2026-12-04

- Monitor priority: the monitor shows only while it is on (off: no icon, as Work from Home)
- Any change the scene screen shows (Auto On, day / night, sleep, wake-up, Work from Home, monitor priority, power, bedroom) counts as a scene change: the sensor panel's scene view and a lone Smart Panel show it, as for a scene change

## [1.41.0.0] - 2026-12-04

- Scene setup: Monitor priority (a switch). A monitor shows in the top corner of Scene Status, the scene controller home and the sensor panel's scene view: blue when on (the lights behind the monitor turn off by themselves), grey and slashed when off

## [1.40.3.0] - 2026-12-04

- Smart Panel alone on its page: in a power cut the inverter total stays; while something plays, it and Now Playing take turns every 10 s (flashes still show on top)

## [1.40.2.0] - 2026-12-04

- Smart Panel alone on its page: Now Playing stays while something plays; with nothing playing the purifier panel stays while PM is above 50, else the sensor panel and the purifier panel take turns every 30 s. On top, for 10 s after the last update: the sensor panel when a door opens, motion starts or the scene changes; TV Status on a change of input, app, sound or picture badges (30 s with nothing playing); the purifier when PM goes above 50. In a power cut, the inverter

## [1.40.1.0] - 2026-12-04

- Smart Panel alone on its page: the sensor panel and the air purifier panel take turns every 30 s; the purifier stays while PM is above 50

## [1.40.0.0] - 2026-12-04

- Smart Panel alone on its page: changes elsewhere take it over until 10 s after their last update: a scene change (before its set confirmation shows), a sensor event or a change on the TV at once; Now Playing, the air or a plug once what is shown has been on for 15 s. In a power cut the scene shows first, then the inverter. Otherwise Now Playing while something plays, else the sensor panel and the air quality in turn (15 s each)

## [1.39.9.0] - 2026-12-04

- Table light: segment effects are now applied with the command the L930 strip acts on (it accepted the earlier one but ignored it) (helper 1.27.5)

## [1.39.8.0] - 2026-12-04

- Smart Panel alone on its page: TV Status shows for 15 s after a change on the TV (input, app, sound output, SDR / HDR / Dolby Vision, Game Optimizer, tone mapping), Now Playing while something plays; otherwise the sensor panel and the air quality take turns every 20 s

## [1.39.7.0] - 2026-12-04

- Smart Panel: a panel set to the layout key that is alone on its page shows things like any other panel (there is nothing to switch)

## [1.39.6.0] - 2026-12-04

- Smart Panel: Now Playing gives up its panel 15 s after playback pauses or stops (was 10 minutes)

## [1.39.5.0] - 2026-12-04

- Table light: the look is set only once the scene is completely set (the scene logic has run, its lock is off and the scene is set, plus 3 s), so the scene's own lights no longer overwrite it; once per scene change (helper 1.27.4)

## [1.39.4.0] - 2026-12-04

- Table light: segment effects (the Tapo app's moods) are set the way the L930 strip accepts them (helper 1.27.3)

## [1.39.3.0] - 2026-12-04

- Table light: only the Stream Deck on the helper's own Mac sets it up; one on another Mac is ignored and can no longer turn it off (helper 1.27.2)

## [1.39.2.0] - 2026-12-04

- Table light: a light strip's segment effects (the Tapo app's multi-colour moods) and lighting effects are saved and set in full, not just the base colour (helper 1.27.1). Looks saved before need saving again

## [1.39.1.0] - 2026-12-04

- Table light: the helper runs it by itself, with or without Stream Deck. The plugin hands it the setup; the helper watches the scene switches and conditions on the Homebridge bridges and keeps the setup across restarts (helper 1.27.0)

## [1.39.0.0] - 2026-12-04

- Scene setup: Table light. A Tapo light (bulb or light strip) takes each scene's saved look when that scene is set, only if the light is already on, the scene is set and not executing, mains power is on, and the picked Needs on / Needs off accessories are on / off. Save a look per scene from the light's current state with Save current look (helper 1.26.0)

## [1.38.4.0] - 2026-12-04

- Smart Panel dials, in order: Now Playing while something plays (not while the Album art / Now Playing keys show it), TV Status while the TV is on, then the air purifier and the sensor panel
- TV Status: text outlined more strongly, readable over any wallpaper

## [1.38.3.0] - 2026-12-04

- Smart Panel dials: the air purifier, Now Playing, the sensor panel and TV Status, in that order (after a power cut or the AC when hot); Now Playing also beside the album art keys; a circuit total takes a dial only during a power cut
- Sensors: an open door no longer takes over the motion panel, and the doors panel is not shown beside the sensor status (it showed the same open door twice)

## [1.38.2.0] - 2026-12-04

- Scene Controller: the home icons and chips (sleep, wake-up, Work from Home, Auto On, Day / Night) show only on the scene status (Scene Status, and the Dynamic controller's home page), not on Movie Mode or single-scene buttons

## [1.38.1.0] - 2026-12-04

- Scene: Auto On is an AUTO ON chip (green while on, red while off) instead of a lock; all chips (status, Auto On, Day / Night) share one row in the same style; the Work from Home briefcase is yellow

## [1.38.0.0] - 2026-12-04

- Scene setup: Auto On (a lock or switch), Day, Night and Work from Home. Next to the scene: a green lock while Auto On is on, a red open lock while it is off, a briefcase for Work from Home, and a DAY or NIGHT chip
- Sleep and Wake-up set now show as a bed and a sunrise, like the iOS Focus symbols

## [1.37.0.0] - 2026-12-04

- Scene setup: Sleep and Wake-up set switches. Scene Status, Scene Controller, the Smart Panel and the Sensors scene panel show a moon while sleep mode is on and an alarm clock while a wake-up is set, in the top corner next to the scene; with no scene on, "Sleep Mode" or "Wake-up not set" is the state shown

## [1.36.5.0] - 2026-12-04

- Faster response: the Homebridge and Now Playing reads run in the background, so presses and dial turns no longer wait behind the once-a-second refresh

## [1.36.4.0] - 2026-12-04

- TV Status: "Screen Saver" as the Apple TV's app if it reports a screensaver app

## [1.36.2.0] - 2026-12-04

- Sensors: a Power supply panel (Show, and in the tap cycle after the scene): mains on and for how long (with the last outage), or a power cut and how long it has lasted; kept across restarts
- Smart Panel: the power supply panel as a key or dial when there is nothing else; dials can also take a second purifier dial held on its air page, and the sensors' motion and door panels, so the strip is never empty

## [1.35.5.0] - 2026-12-04

- Smart Panel dials are never empty: they are filled first, from everything a dial can show (scene, purifier, air quality, the totals, TV Status, Now Playing, sensors, then the AC)
- Smart Panel keys: TV Status (on, off, input) instead of an empty key

## [1.35.3.0] - 2026-12-04

- Smart Panel: with the TV off or its screen off, anything playing switches to the Now Playing layout (the cover with skip and track keys), whatever the input

## [1.35.2.0] - 2026-12-04

- Air Purifier dial: Night mode and continuous monitoring on press and turn, as the TV input picker: turning while pressed picks one (each shows ON or OFF), the release toggles it. No more double tap for continuous monitoring, and no Night mode by a stray turn

## [1.35.1.0] - 2026-12-04

- Smart Panel layout key: Album art and Now Playing show the cover over the keys even while nothing plays (the last or paused track), so every layout looks different; Controls puts the scene key and Movie Mode first
- Smart Panel keys: the other circuit total rather than an empty key when there is nothing else

## [1.35.0.0] - 2026-12-04

- Smart Panel: dials no longer swap back and forth every second (two things remembered on the same dial); each dial is remembered for one thing only, and the order depends only on what is shown

## [1.34.8.0] - 2026-12-04

- Scene Controller (Dynamic dial): no tap for the bedroom lights (they are in the picker, by turning); a tap retries after a failure
- Smart Panel scene dial: taps and presses go to the sensor status, which cycles its panels (sensors, motion, scene) as Sensors does; only a turn brings up the scene switcher; a tap on the switcher goes back to the sensor status

## [1.34.7.0] - 2026-12-04

- Smart Panel: the layout switches on every start (after 10 s stopped) and every change of app, even over a layout picked with the layout key; before, it switched only when the layout called for changed

## [1.34.6.0] - 2026-12-04

- Smart Panel: dials keep their order: each thing goes back to the dial it first showed on in that layout (remembered across restarts, once the page has settled); new things fill the others. Keys follow their groups

## [1.34.4.0] - 2026-12-04

- TV Status: webOS app icons show again (helper 1.25.3: the TV's icons are fetched past its self-signed certificate)

## [1.34.3.0] - 2026-12-04

- Smart Panel: video playing on the Apple TV's input switches to the Now Playing layout (Apple Music: Album art; another input or the TV off: Auto)

## [1.34.2.0] - 2026-12-03

- Smart Panel: the layout follows the app actually playing (Now Playing's app while it plays, else the Apple TV's open app), so video apps (TV, YouTube, ...) switch to Auto too; a change counts once it has held for 2.5 s

## [1.34.0.0] - 2026-12-03

- Smart Panel: the layout follows the TV: on the Apple TV's input, Apple Music → Album art, other apps (video) playing → Auto; another input or the TV off → Auto. The input counts once it has held for 5 s; a layout picked with the layout key stays until the next change. The Apple TV's app comes from TV Status

## [1.33.5.0] - 2026-12-03

- Smart Panel keys: the air keys (purifier, PM2.5, PM10, filter) together, side by side in one row, else in a 2 x 2 corner; the layout key never moves

## [1.33.4.0] - 2026-12-03

- Smart Panel keys: nothing a dial's home screen already shows: with the purifier (or Air Quality) on a dial, no air rating or PM2.5 key (PM10 and the filter still show)

## [1.33.3.0] - 2026-12-03

- Sensors: a Doors panel (Show): all closed, or which doors are open
- Smart Panel keys: the door status when there is nothing else to show

## [1.33.2.0] - 2026-12-03

- Smart Panel: two panels never show the same thing: the scene status (scene key, scene panel), the sensor status (scene dial at rest, sensors), the air rating (purifier key, rating key) and the totals each count once, checked on every assignment
- Smart Panel keys: the scene key, not the scene panel

## [1.33.1.0] - 2026-12-03

- Smart Panel: a room the Sensors panel rates Warm or Hot, with the AC off, brings the AC controls to a dial; works without an AC action set up (the first AC in Homebridge). The AC is no longer an idle filler (off, it shows its main-power warning)
- Smart Panel keys: the purifier's air rating and the scene key as fillers; an empty key just says there is nothing else to show
- Smart Panel: one total, the Inverter Circuit unless the Power Circuit draws more
- Smart Panel keys: the purifier's filter life only when it is below 15 %

## [1.32.4.0] - 2026-12-03

- Smart Panel: the Inverter Circuit only during a power cut (the power switch off for 10 s; a brief blip no longer counts), not as an everyday reading
- Smart Panel keys: single plugs only while they draw over 200 W, or over their Energy meter's own Smart Panel mark (e.g. 5 W to show a plug while it is on); otherwise the totals
- Smart Panel dials: no sensors dial next to the scene dial (which shows the sensor status)
- Smart Panel: no scene change shown right after a start

## [1.32.2.0] - 2026-12-03

- Smart Panel keys: Energy meters only for the plugs in the Power Circuit and Inverter Circuit totals (the others are unused), and only while they draw power (over 1 W, kept 30 s)
- Smart Panel keys: more readings when no plug draws power: the Sensors scene panel, motion, the purifier's air rating, PM2.5, PM10 and filter (an Air Purifier info key can now start on any of them)
- Smart Panel keys: grouped in reading order: power (Inverter, Power Circuit, plugs), then sensors and air, then the scene controls

## [1.32.0.0] - 2026-12-03

- Smart Panel scene dial: shows the sensor status (which brings up scene changes by itself) until the dial is touched, then the scene switcher; a turn starts picking at once. Left alone for 10 s (and not picking), the sensor status again

## [1.31.2.0] - 2026-12-03

- Smart Panel keys: every plug the helper reads can show as an Energy meter, without an Energy meter action set up for it (no more empty keys while setups are unknown)

- Smart Panel: no key per scene; one scene key (Scene Controller, Dynamic: each press shows the next scene or the bedroom, set 2 s after the last press), only when no dial shows the scene switcher; Movie Mode. The Controls layout puts these first on the keys

## [1.31.0.0] - 2026-12-03

- Energy meter: a Smart Panel setting, the watts above which the plug shows on a Smart Panel key (e.g. 10 for "while it is on", 200 for heavy use). One key shows the busiest plug above its mark, and keeps it while it is above 80 % of the mark for 30 s
- Smart Panel keys: the Sensors scene panel is one of the readings again; an empty key says which setups it is waiting for

## [1.30.4.0] - 2026-12-03

- Smart Panel keys: the Sensors scene panel (scene, power, bedroom) is one of the readings again; an empty key says which setups it is waiting for

## [1.30.2.0] - 2026-12-03

- Smart Panel keys: readings instead of scene buttons (the dial's scene switcher has the scenes and the bedroom lights): sensors, motion, the energy totals, the purifier and now each Energy meter (borrowed like the other setups); Movie Mode last. The bedroom and scene keys are in the Controls layout only

## [1.30.1.0] - 2026-12-03

- Smart Panel: the scene is the scene switcher on a dial (press and turn) and the Sensors scene panel on a key, instead of Scene Status; keys show scene changes through the Sensors panel
- Smart Panel: a live thing moves to where it belongs (a dial for Now Playing, TV Status, the purifier and the scene) when one is free, instead of staying on a key it got while the page was loading
- Smart Panel: one assignment per page change (not one per panel as they appear)

## [1.30.0.0] - 2026-12-03

- Smart Panel: a layout key (When idle: Layout key) steps through the layouts: Auto (Now Playing on a dial strip), Album art (the cover over a 2 x 2 block of keys), Now Playing (the cover plus skip back, skip forward, previous and next keys, over all the keys) and Controls (bedroom, Movie Mode and the scenes on the keys). Now Playing never takes a single key
- Smart Panel: dials get the controls (Now Playing, TV Status, AC, purifier, the scene picker), keys the readings (scene, sensors, energy totals, Sensor Readouts, purifier readings); Sensor Readouts are now borrowed too

## [1.29.4.0] - 2026-12-03

- Smart Panel: with more panels than readings, the rest show the scene controls (bedroom on / off, Movie Mode, one button per scene) and the Sensors motion panel instead of nothing; "When idle" offers these too
- Smart Panel: logs what each panel shows when that changes (for testing)

## [1.29.0.0] - 2026-12-03

- New Smart Panel action (key or dial): shows whatever matters now, drawn and controlled as the action it shows. Each gets a slot (1 to 12, keys and dials together); slot 1 gets the most important thing:
  - during a power cut, the Energy Total labelled Inverter Circuit (until 30 s after the power is back)
  - Now Playing while something plays (or was paused in the last 10 min), then TV Status while the TV is on; both give up their slot otherwise and take it back when they are needed
  - with three or more Smart Panels, what just changed: the scene (30 s), PM over 60 (until below 30), motion or a door opening (30 s)
  - otherwise each shows its "When idle" choice (Automatic: scene, purifier, sensors, Power Circuit total, AC, air quality); no two show the same thing
  - a panel you touch stays put for 10 s
- Smart Panels borrow the setups of your Now Playing, TV Status, Air Purifier, AC, Air Quality, Sensors and Energy Total actions (saved in the shared settings once seen), and add no polling of their own beyond light background checks of what is off screen

## [1.28.11.0] - 2026-12-03

- Air Purifier keys restyled like the Scene Controller and Sensors keys: transparent, a status dot and title at the top left, the value large in the centre, one line at the bottom, a ring when on
- Scene Controller: picking the scene that is already set sends nothing and goes straight back to the scene status

## [1.28.10.0] - 2026-12-03

- Scene Controller bedroom key / dial and the picker's bedroom entry name what a press will do ("Bedroom off" while the lights are on); the bulb and the line under it show the lights' state

## [1.28.9.0] - 2026-12-03

- Bedroom shown as "Bedroom on" / "Bedroom off" everywhere (Scene Status, Scene Controller, Sensors scene panel)
- Scene Controller (Dynamic) picker: the bedroom entry showed the opposite of the lights' state

## [1.28.8.0] - 2026-12-03

- Scene Controller, Movie Mode: turning it on takes a double press (within 1.5 s) or a long press (or long touch); turning it off is still one press
- Scene Controller (Dynamic): the picker offers the bedroom lights first, then the scenes
- Scene setup: ↑ ↓ buttons reorder the scenes (the order the Scene Controller steps through)

## [1.28.7.0] - 2026-12-03

- Scene Controller: no Stream Deck check mark over the key (pressing the scene already set, or Reset); the key's own drawing shows the state

## [1.28.6.0] - 2026-12-03

- Scene Controller dial (Dynamic): once press and turn has brought up the picker, plain turns move it too, each starting the 3 s countdown again

## [1.28.5.0] - 2026-12-03

- Scene Controller dial (Dynamic): press and turn picks a scene, and it is set when a 3 s countdown ends (shown on the strip; every move starts it again). A plain turn does nothing; a plain press resets after a failure. Once set, the scene shows as set for a moment

## [1.28.4.0] - 2026-12-03

- Scene Controller keys: transparent again, with the text and icons outlined in black and shadowed so they read on any wallpaper; the active scene has a ring in its status colour. Status pills (here and on Scene Status) have a darker backing

## [1.28.3.0] - 2026-12-03

- Scene Controller keys: a solid background (the Stream Deck wallpaper no longer shows through), a larger scene name, status pill and hint

## [1.28.2.0] - 2026-12-03

- Scene Status (and Scene Controller, Sensors scene panel): two scene switches on together show as setting, and as an error only after 5 s (setting a scene turns the new switch on before the scene logic turns the old one off). Meanwhile the new scene is the one named
- TV Status: on the Apple TV's input, the last app the Apple TV reported stays shown while nothing plays (the Apple TV names only the app playing media) (helper 1.25.2)

## [1.28.1.0] - 2026-12-03

- TV Status: a TV app (webOS) shows its icon at the top right of the Status page, from the TV through the helper (helper 1.25.1)

## [1.28.0.0] - 2026-12-03

- New Scene Controller action (dial or key), from the shared Scene Status setup. Each button can be set to one thing: set one scene (its switch on), Movie Mode on / off, bedroom lights on / off, or reset (the lock and scene-set switch off). Dynamic: shows the scene status; a dial turns to pick a scene and a press sets it (after a failure, a press with nothing picked resets), a tap switches the bedroom lights; a key steps through the scenes, setting the one shown 2 s after the last press
- Sensors, TV Status (dial) and Air Purifier (dial): a Show setting. Dynamic (default) keeps the paging and switching by itself; or one fixed panel / page per button, so several buttons can each show one
- TV Status: on the Apple TV's input (the input named Apple TV, or the one picked in Apple TV on), the Status page shows the Apple TV's current app, with its icon at the top right; HDMI inputs show an HDMI icon (helper 1.25.0)

## [1.27.1.0] - 2026-12-03

- TV Status dial: goes back to the Status page only when what it shows changes while the dial has been left alone for 10 s. A change while it is in use leaves the page as it is (it no longer goes back later)

## [1.27.0.0] - 2026-12-03

- TV Status dial: goes back to the Status page by itself when what it shows changes (power, input, picture mode, badges), once the dial has been left alone for 10 s. A change while the dial is in use waits until then

## [1.26.9.0] - 2026-12-03

- Sensors: the scene panel shows by itself (30 s) when any switch of the scene setup changes: a scene, Movie Mode, scene is set, executing, trigger, power or bedroom (and when the scene fails)

## [1.26.8.0] - 2026-12-03

- Air Purifier strip: when PM2.5 or PM10 goes above 60 it shows the air page by itself, and the main page again once both are below 30. A tap to another page in between cancels that until PM is below 30 again

## [1.26.7.0] - 2026-12-03

- Sensors: switches by itself, for 30 s, to the panel with news: motion panel when motion starts, sensors panel when a door opens, scene panel when the scene changes or fails. Then back to the panel picked with taps (a tap goes back at once)

## [1.26.6.0] - 2026-12-03

- TV Status and Now Playing: Muted also shows for a mute from the Apple TV remote with the sound on an eARC device (the TV does not hear of that mute; the Apple TV's volume drops to 0) (helper 1.24.4)

## [1.26.5.0] - 2026-12-03

- Sensors: a motion sensor's last motion time was off by the time zone's offset from UTC (e.g. "5h ago" for motion a minute ago in UTC+5:30)

## [1.26.4.0] - 2026-12-03

- TV Status: shows Muted (a crossed-out speaker) while the TV is muted, on the status and volume screens
- Now Playing: Muted shows while the TV is muted when the volume comes from a Homebridge accessory too (it was always shown as unmuted)

## [1.26.3.0] - 2026-12-03

- Sensors: a motion sensor's last motion comes from the sensor's trigger log on the Tapo hub, so motion that starts and ends between two reads is no longer missed (helper 1.24.3)

## [1.26.2.0] - 2026-12-03

- Scene Status: any change of the scene switches (Movie Mode included) shows as setting, and turns green only once the scene logic confirms it (the scene-set switch on and the lock off), instead of briefly showing the previous confirmation as set

## [1.26.1.0] - 2026-12-03

- Scene Status: the scene setup is shared by every Scene Status action (set it up once)
- Sensors: a scene panel after the motion panel, from the shared Scene Status setup. A dial press (or a key press) on it retries the scene after a failure

## [1.26.0.0] - 2026-12-03

- New Scene Status action (dial or key): the scene that is set, from one stateful switch per scene, and whether setting it worked (set, setting, failed, no scene), from the scene logic's switches. Each scene can have its own name during a power cut, and a power cut is shown under the name. An optional Movie Mode switch replaces the scene's name while it is on, and an optional switch shows whether the bedroom lights are off
- Scene Status: after a failure, a tap (or a dial press) retries: the lock and the scene-set switch go off, then the trigger switch on

## [1.25.7.0] - 2026-12-03

- Now Playing keys: the Lossless tile back to its earlier size; the Dolby Atmos and Dolby Audio tiles match it 1:1 (same height, padding and lettering size), only wider

## [1.25.6.0] - 2026-12-03

- Now Playing keys: the Dolby Atmos and Dolby Audio badges use the horizontal logo at nearly the key's full width, right aligned, instead of the stacked logo

## [1.25.5.0] - 2026-12-03

- Now Playing: Dolby Audio badge for Dolby tracks that play without spatial rendering, which were shown as Dolby Atmos. Dolby Atmos only shows while the track actually plays in Atmos, as the Apple TV shows it (helper 1.24.2)
- Now Playing keys: the Dolby badges sit on the same frosted tile as Lossless, so they read on light or busy artwork

## [1.25.4.0] - 2026-12-03

- Now Playing Dolby Atmos badge drawn from Dolby's own artwork: the horizontal lockup where it fits, the stacked lockup (Dolby over ATMOS) on keys, and the double-D with "Atmos" on the dial strip
- Now Playing dial: the app name is never shortened to make room for the format badge

## [1.25.3.0] - 2026-12-03

- TV Status: the Dolby Vision mark drawn from Dolby's own artwork (bold "Dolby", light "Vision"), in white

## [1.25.2.0] - 2026-12-03

- TV Status: Dolby Vision shown as the Dolby Vision lockup (double-D, "Dolby" a weight heavier than "Vision", white, no chip), as the Dolby Atmos badge on Now Playing; HDR shown as a white outlined HDR10 mark

## [1.25.1.0] - 2026-12-03

- Now Playing format badge legible on busy artwork: Lossless on frosted glass (the artwork under it blurred and darkened), Dolby Atmos with a soft dark glow behind it

## [1.25.0.0] - 2026-12-03

- Now Playing and TV Status: drawn speaker and sun glyphs in the style of Apple's system symbols instead of emoji. The speaker shows one to three waves by level, and a cross when muted

## [1.24.7.0] - 2026-12-03

- Now Playing Dolby Atmos badge: "Dolby" a weight heavier than "Atmos", as in the Dolby lockup Apple Music shows

## [1.24.6.0] - 2026-12-03

- Now Playing Dolby Atmos badge: the text in a rounded geometric face like Dolby's wordmark, as Apple Music's player shows it

## [1.24.5.0] - 2026-12-03

- Now Playing format badge as Apple Music's player shows it: Lossless with its compact mark on a soft translucent tile, Dolby Atmos as the logo and name alone

## [1.24.4.0] - 2026-12-03

- Now Playing format badge closer to Apple Music's: a capsule with a fine, soft outline on a faint shade

## [1.24.3.0] - 2026-12-03

- Now Playing Lossless badge: Apple Music's own Lossless mark

## [1.24.2.0] - 2026-12-03

- Now Playing format badge in the Apple Music style: a white outlined pill, and for Lossless the ribbon of wave strands Apple Music shows

## [1.24.1.0] - 2026-12-03

- Now Playing format badge: text and glyph in proportion (smaller text on the keys)

## [1.24.0.0] - 2026-12-03

- Now Playing: a Lossless, Hi-Res Lossless or Dolby Atmos badge when Apple Music plays in that format (the format actually playing, not the best the track offers). Dial: right of the app name (only the glyph when the line is full). Key: top right; split artwork: on the top-right key. Needs helper 1.24.0

## [1.23.1.0] - 2026-12-03

- TV Status Status page: larger badges, and the brightness and volume larger and bolder at the right (same layout)

## [1.23.0.0] - 2026-12-03

- Sensors: Tapo hub motion sensors (T100). A press or tap switches between the climate / doors panel and a Motion panel: Detected or Clear, and when motion was last seen (as long as the helper has been polling). An open door still takes over either panel. Needs helper 1.23.0

## [1.22.10.0] - 2026-12-03

- Now Playing dial: a TV setting (first TV by default). With its sound on the TV speakers (eARC off) the dial sets and shows the TV's own volume; with eARC on, the picked fan (or the Apple TV's volume buttons) as before. The home screen is unchanged
- Volume flash (Now Playing) and Volume page: the eARC badge and the current output of that TV, as on TV Status

## [1.22.9.0] - 2026-12-03

- TV Status: with eARC off (sound on the TV speakers) the volume is the TV's own, read and set through the helper (needs helper 1.22.0); with eARC on it is still the picked fan's
- Now Playing dial: a volume turn shows the Volume screen (as on TV Status) for 2 s, then the track again. At the right, where the sound goes: the picked fan's name, or the TV's eARC and output

## [1.22.8.0] - 2026-12-03

- Fix: the 2 s Volume screen on a turn on the TV Status Status page was missing from 1.22.6.0 and 1.22.7.0 (it did not make it into those builds). It is in this one

## [1.22.7.0] - 2026-12-03

- TV Status Volume screen: the sound output (eARC: ON / OFF chip and where the sound goes, as on the Input page) at the right above the bar, where the picture mode shows on the Brightness screen

## [1.22.6.0] - 2026-12-03

- TV Status dial: turning it on the Status page shows the Volume screen (large level and bar) for 2 s, then the Status page again. The Status page itself is unchanged, with the volume under the brightness

## [1.22.5.0] - 2026-12-03

- TV Status Inputs page: back to showing only the inputs the TV reports as connected (1.22.4.0 showed every ticked input). This keeps a turn from landing on an unplugged or off device

## [1.22.4.0] - 2026-12-03

- Fix: the TV Status Inputs page showed only the inputs the TV reported as connected (two of them). It now shows every input ticked in the settings, in the chosen order

## [1.22.3.0] - 2026-12-03

- TV Status dial: the first (Status) screen is back to its 1.22.1.0 layout (input name, picture mode, badges, brightness with the volume under it). The input-name-only screen of 1.22.2.0 is removed. Turning the dial there still changes the volume

## [1.22.2.0] - 2026-12-03

- TV Status dial: the first (Status) screen shows only the input name, large. Turning the dial there changes the volume and shows it for 2 s. Picture mode, brightness, badges and volume are on the other pages; keys are unchanged
- Sensors comfort: Cool below 24°, Dry below 40% humidity

## [1.22.1.0] - 2026-12-03

- TV Status home (Status) page: turning the dial changes the volume (when Volume from is set), like the Volume page
- Sensors redesigned in the style of the Air Purifier and AC strips:
  - Dial: status dot with the name on top and the state in colour at the right (comfort: Comfortable, Warm, Hot, Cold, Humid, Dry; Door open; All closed); one sensor shows Temp large with a Humidity column and bar, name and LOW BATT chip below; several sensors list a row each with a comfort dot, with page dots
  - Open doors: the name large with an OPEN chip and how many others are shut; all shut shows Closed in green
  - Keys: tinted tiles; a door open lights the tile red with the door icon, all shut lights it green

## [1.22.0.0] - 2026-12-03

- TV Status: volume next to the brightness. New setting **Volume from** (a Homebridge fan, its RotationSpeed, the same fan Now Playing uses as the TV's volume)
  - Status page: brightness on top, volume under it, at the right
  - New Volume page after Brightness (tap to reach it): turning sets the volume directly, like the Brightness page; Now Playing and Adjust dials on the same fan follow at once

## [1.21.0.0] - 2026-12-03

- Sensors: Tuya door sensors (and Tuya temperature / humidity sensors), next to the Tapo ones. They can be ticked together in one widget, and an open one of either kind shows the open doors
  - The sensor list names where each one is read from (the Tapo hub, or Tuya cloud) and marks offline ones
- Helper 1.21.0: reads Tuya cloud devices with the cloud project already in Homebridge's config (`TuyaDoorCloud` or `TuyaPlatform`), every 90 s to stay within the project's call quota

## [1.20.1.0] - 2026-12-03

- Sensors: rename each ticked sensor (a Name box under the list; empty keeps the sensor's own name)

## [1.20.0.0] - 2026-12-03

- **Sensors** action (key or dial): temperature and humidity of Tapo hub sensors (T310 / T315), or the open doors instead when a door sensor (T110) is open
  - Pick any number of sensors in the settings (ticked in order); more than fit take turns every 5 s, with page dots
  - Door open: the strip turns to the open doors' names in red (DOOR OPEN / DOORS OPEN); all shut shows the climate again
  - A press or tap reads the hub again. A sensor the hub reports offline is greyed; LOW BATT shows in red
- Helper 1.20.0: reads the paired sensors of the Tapo hubs (H100, H110) with the same Tapo login as the energy meters, `GET /sensors`. The sensors are Matter / HomeKit only on the Homebridge side, so the hub's local API is the way in

## [1.19.5.0] - 2026-12-03

- TV Status Input page: with the sound on eARC, the sound line names the device on the eARC port (HDMI 2): your name for that input, else the TV's

## [1.19.4.0] - 2026-12-03

- TV Status: reorder, rename and hide inputs. The settings list the TV's inputs with a checkbox (on the Inputs page or not), a name box and up / down buttons; the Inputs page follows that order
- TV Status Input page: the badge reads eARC: ON or eARC: OFF

## [1.19.3.0] - 2026-12-03

- TV Status Input page: the eARC badge shows whether the sound goes out over eARC now (eARC, ARC, or NO eARC), from the sound output. It showed the TV's eARC Support setting, which stays on with nothing connected

## [1.19.2.0] - 2026-12-03

- Release of 1.16.0.0 to 1.19.1.0 (tested). The temporary TV Status event logging from 1.19.1.0 is removed
- Docs: README feature list (TV Status pages, badges, eARC; purifier status dot), helper README (what it serves, updating and checking its version)

## [1.19.1.0] - 2026-12-03

- TV Status dial: the badges stay on one row (SCREEN OFF, HDR, GAME, HGIG), shrinking to fit instead of wrapping out of view
- Temporary: TV Status dial events are written to the plugin's log file, to find why taps do not change pages in a Dial Stack

## [1.19.0.0] - 2026-12-03

- **TV Status** dial pages, stepped through with a tap: Status, Inputs, Brightness, Input
  - Brightness: pick the TV's backlight bulb from Homebridge (Brightness from); turning sets it directly, like the Adjust dial (no waiting in the plugin, Adjust dials on the same bulb follow at once). The status pane shows that brightness too
  - Input: the HDMI port (HDMI 1), its configured name, eARC on / off and where the sound goes (eARC device, TV speakers, optical, ...)
  - SCREEN OFF is now a red badge next to SDR / GAME
- Helper 1.19.0: `/tv` adds `eArc` and `soundOutput` (sound settings `eArcSupport`, `soundOutput`, read live from a C3)

## [1.18.7.0] - 2026-12-03

- Now Playing and Adjust dials on the same fan (e.g. the HomePod volume) follow each other at once: turning either redraws the other straight away instead of after the hold and the next Homebridge poll

## [1.18.6.0] - 2026-12-03

- Fix (1.18.5 regression): turning the Now Playing dial with a Homebridge fan as its volume made the other dials lag. It now writes the fan exactly as the Adjust dial does: sent without waiting, the value held for 3 s instead of 8 s, and the strip redrawn without holding up other dial events

## [1.18.5.0] - 2026-12-03

- Now Playing dial with **Volume from** set to a Homebridge fan: turning sets that fan's rotation speed directly, like the Adjust dial (characteristic step x the Volume step setting per detent), instead of sending Apple TV volume presses

## [1.18.4.0] - 2026-12-03

- Now Playing dial: "Volume from" setting. Pick a Homebridge fan (any accessory with a rotation speed, such as a HomePod volume exposed as a fan) and the strip shows its rotation speed as the volume. Default: the helper (LG TV volume)

## [1.18.3.0] - 2026-12-03

- Now Playing strip: the TV volume moved to the app name's line (right end); the artwork, times and progress bar are back to their earlier layout

## [1.18.2.0] - 2026-12-03

- TV Status: when an input switch fails, the strip says why for 4 s (e.g. "Helper too old: update it") instead of nothing happening
- Now Playing strip: "Update helper" where the volume goes when the helper is older than 1.18.2 (older helpers send no volume)
- Helper 1.18.2: reports its version in /nowplaying and /tv, and logs it at start

## [1.18.1.0] - 2026-12-03

- Air Purifier strip: the status dot shows the air quality colour (as the rating text) while the purifier is on, and grey when it is off. Green only when there is no graded rating

## [1.18.0.0] - 2026-12-03

- **TV Status**: the picture mode (Filmmaker, Game Optimizer, Cinema Home, ...) and brightness (OLED Pixel Brightness) on the status pane. A second pane, like the Air Purifier's: tap to flip between Status and Inputs. On Inputs, press and turn to pick an input and release to switch (through the helper)
- **TV Input** and **TV Status** in a Dial Stack: Stream Deck does not send the release after a pressed turn there, so the input now switches 1.5 s after the dial stops turning. Dials that do send the release keep switching on release
- **Now Playing** dial: the TV volume (or Muted) on the strip, updated at once while turning. Volume step setting (1-5 presses per detent). Optional press and turn to skip tracks (right: next, left: previous); with it on, play/pause happens on release when the dial was not turned
- Helper: `/tv` adds picture mode brightness, volume and mute; `POST /tv/input` switches the TV's input (`tv/switchInput`, its only command to the TV); `/nowplaying` adds the TV's volume and mute when an LG TV is on (the Apple TV's volume buttons change the TV's volume over HDMI-CEC)
- Checked again against bscpylgtv's list for the 2023 models: frame rate, QMS, VRR and ALLM settings are not in the network API, so they cannot be shown

## [1.17.0.0] - 2026-12-02

- **TV Status** (dial strip or key) for LG webOS TVs: power (OFF, SCREEN OFF), the current input or app (inputs can be renamed), and chips for SDR / HDR / DOLBY VISION, GAME when Game Optimizer is on (ALLM switches to it), and HGIG or DTM for tone mapping. Press or tap to refresh
- Helper: `GET /tv` keeps a connection to each TV of Homebridge's webOS TV plugin (or `--lgtv-ip`) and reports its status as soon as it changes. The first connection shows a pairing prompt on the TV; the key is kept in `~/.nowplaying-helper`. Read only. The signal format (resolution, refresh rate, chroma, bit depth) and ALLM itself are not available over the TV's network API, so they are not shown

## [1.16.2.0] - 2026-12-02

- TV Input dial: hold it down and turn to pick an input, then let go to switch to it. Turning without pressing does nothing, so a brushed dial no longer changes the input. A plain press does nothing either. Tapping an input on the strip still switches at once

## [1.16.1.0] - 2026-12-02

- Lower memory use: the plugin no longer logs every event and command to its console. Most commands carry a key or strip image, and the console kept everything logged, so memory grew all the time (faster since the Energy reads run in the background)
- Short delays (dial sends, double-tap windows, purifier checks) share one background timer instead of starting a new one each time

## [1.16.0.0] - 2026-12-02

- **Energy Total** (dial strip or key): tick any number of plugs the helper can read, and see their total power, current and energy, with the average voltage. A total that covers only some of the plugs, or was calculated, is marked ≈. The strip shows how many plugs answered ("3 of 4 plugs"), and OFF when every plug is off. Press or tap to read them all again at once
- Energy Meter: no more lag. Readings were fetched one plug after another while the whole plugin waited (several seconds with many plugs, freezing every dial and key, e.g. the Air Purifier strip). They are now fetched in the background, all at once, and each button redraws when its reading arrives

## [1.15.5.0] - 2026-12-02

- Energy Meter: pressing the key, or pressing or tapping the dial, shows "Refreshing…" at once and reads that plug fresh (the helper skips its 2 s cache; Tuya plugs re-measure), then redraws. With an older helper the press still refreshes, from its cache

## [1.15.4.0] - 2026-12-02

- Air Purifier: auto is read from the fan speed while the purifier is on. The Dyson reports 0% in auto and the level's percent otherwise, so a speed above 0% always shows its fan number, not AUTO (the Auto switch could lag and show AUTO on a fan number). The 1 s check uses the same rule: if auto was asked for but the speed is still above 0%, auto is set again

## [1.15.3.0] - 2026-12-02

- Helper URL, user and password are set once for the whole plugin, like the Homebridge login: every Now Playing and Energy Meter action uses them, and new actions need no helper setup. The first action you open that still has its own helper settings moves them to the shared ones

## [1.15.2.0] - 2026-12-02

- Energy Meter, Tuya plugs: readings now change. A Tuya plug answers a plain query with values it measured a while ago, so the helper asks it to measure again (UPDATEDPS) before every read
- Energy Meter: a switched-off plug shows an **OFF** badge with its values greyed out. If it still shows watts or amps above zero while off, those are red (volts stay grey: an off plug still sees the mains). Needs the updated helper, which now reports on/off for Tapo, Tuya, WiZ and Homebridge plugs

## [1.15.1.0] - 2026-12-02

- Energy Meter settings: opening the settings page loads the helper's plug list straight away, so the chosen plug no longer shows "(not found now)" until **Find plugs again**. A plug is only marked not found once the helper has answered without it
- Helper: a Tapo plug that misses one 10-minute search stays in the list

## [1.15.0.0] - 2026-12-02

- Energy Meter reads plugs directly through the helper, not through Homebridge: Tapo plugs (P110, P115, P116M and other Matter models; watts, volts, amps and today's kWh) with the Tapo login already in Homebridge's config, Tuya plugs with TuyaLan's ids and keys (standard power DPs 18/19/20 when the plug sends them), WiZ sockets (watts), and Homebridge accessories with Eve power readings. The action's **Plug** menu lists what the helper found; **Find plugs again** makes it look again. Energy actions set up before keep working. Needs the updated helper
- TV Input: rename inputs (blank keeps the TV's name) and set their order with ↑ ↓, for the dial strip, the next-input key and the key menu

## [1.14.3.0] - 2026-12-02

- Helper login: the helper can require a username and password (Basic auth), set with `NOWPLAYING_HELPER_USERNAME` / `NOWPLAYING_HELPER_PASSWORD` or `--username` / `--password`. Now Playing and Energy Meter actions have **Helper user** and **Helper password** fields under Helper URL, sent with every request. A wrong login shows "Helper login wrong". Without a login on the helper, nothing changes. Restart the helper after updating

## [1.14.2.0] - 2026-12-02

- Air Purifier fan speed and Auto are applied reliably. The Dyson drops commands that come less than about a second apart, so turning the dial (or pressing a fan or Auto key) now only sets a target, which the strip shows at once. One second after the last change, the plugin reads the purifier's real state and sends one command at a time towards the target. Each command is checked 1.2 s later, and the next one is sent only if the state still does not match
- Auto is set with the purifier's Auto Mode switch first, then its auto/manual mode, then the speed. Auto is also read from that switch when the purifier has one
- If the purifier still does not match after 6 commands, the action shows the alert triangle and logs it, and the strip goes back to what the purifier reports

## [1.14.1.0] - 2026-12-02

- Air Purifier strip: the air quality page is the same as the Air Quality action's strip (rating with its dot, name top right, large PM2.5 and PM10 with units)
- Air Purifier strip: the info page you tap to stays until the next tap. It no longer goes back to the main page after 20 s, and it is kept when you switch Stream Deck pages

## [1.14.0.0] - 2026-12-02

- New Air Purifier action, for AirPurifier accessories (tested against homebridge-dyson-pure-cool, Dyson HushJet Purifier Compact). The plugin's Night Mode, Continuous Monitoring and Auto Mode switches and its Air Quality sensor are found by name
  - Dial: turn for fan speed 1–10, then Auto (turning down from Auto goes to 10). Press for power. Press and turn right for Night mode, left to leave it. Tap the strip for the next info page (fan and PM2.5 → air quality → filter life), which goes back to the main page after 20 s. Double tap for continuous monitoring
  - Keys, one control each: power (shows the fan speed or AUTO and PM2.5), fan speed (cycles 1–10, then Auto), fan up, fan down, Auto, Night mode, continuous monitoring, and info (each press shows the next reading: air quality, PM2.5, PM10, filter)
- New Energy Meter action (dial strip and key): watts, volts, amps and kWh of a plug that measures power. Pick which to show. A reading the plug does not report is calculated from the other two (P = V × I) and marked ≈. Homebridge UI's API leaves power readings out, so they come from the helper's new `/power` endpoint, which reads them from the bridge. Restart the helper after updating
- Air Quality strip: values that do not fit (e.g. 3-digit PM) shrink first; if they still do not fit, they scroll through once like the Now Playing title, then stay cut short with "…". The rating text does the same
- AC: the mode comes only from the Cool, Dry, Fan, Jet (Viraat) and Diet switches, never from the HeaterCooler's own mode; "—" when none is on. The strip shows the display light (the AC's Lightbulb) as a bulb chip, lit when on. The Viraat chip is gone, since Viraat now shows as the mode

## [1.13.0.0] - 2026-12-02

- AC dial strip, while the AC and its main switch are on: a tap toggles swing, and a double tap steps to the next mode. LG US-Q19KWZE3 order: Cool → Dry → Viraat → Diet Cool → Fan → Cool. Leaving Viraat turns Jet off. Taps never change power. While "Turn off the AC?" shows, a tap still confirms it
- A single tap acts after 0.35 s, once it is clear no second tap is coming
- The strip names Viraat as the mode while Jet is on, in amber
- Short delays (double-tap window, temperature send) run in a Web Worker so the hidden plugin page does not hold them back

## [1.12.0.0] - 2026-12-02

- AC dial: power no longer changes on a plain press or touch, so accidental touches do nothing
- To turn on, press and turn right while the AC is off. If the main switch is off, it goes on first, and the AC is started once it is back online: after 10 s, retried every 15 s. The strip shows "Turning on…". If the AC is not on after 2 minutes, the action shows an alert and logs it
- To turn off, take the fan to its lowest speed, then press and turn left. "Turn off the AC?" appears and stays until the strip is tapped, which turns the AC off, or the dial is turned right, which cancels
- AC keys are unchanged

## [1.11.0.0] - 2026-12-02

- AC: optional main switch, the smart plug that powers the AC. While it is off, the AC strip and keys are greyed out under a "… is off" warning, and any press or tap turns the plug on. Leave it empty to keep the old behaviour. A plug that Homebridge cannot read does not count as off
- AC fan speed: after the top speed comes Auto, on the fan key and with push-and-turn on the dial. Turning down from Auto goes back to the top speed. In Auto, the strip and the fan key show only AUTO, with no speed bars

## [1.10.0.0] - 2026-12-02

- New AC action for HeaterCooler accessories (tested against homebridge-lg-thinq)
- AC dial strip: set temperature, mode, room temperature, fan speed (or AUTO), swing and Jet. Turn for temperature; push and turn for fan speed; press or tap for power. Temperature changes are sent once the dial stops, so a fast turn is one request
- AC keys, one control each: power (shows the set temperature, mode and room temperature), temperature up and down, fan speed (cycles through the speeds, then auto), swing, Jet, display light, and each mode button the AC exposes. Keys light up while their setting is on
- Per-model profiles. LG US-Q19KWZE3 is cooling only (no Heat or Auto), Jet is named Viraat, the Diet switch is Diet Cool, and swing is labelled 4-way swing. Other models get generic names
- Values set from the Stream Deck show at once and are kept for a few seconds while LG's cloud catches up

## [1.9.3.0] - 2026-12-02

- Now Playing skip buttons: the arrows pointed the wrong way. Skip forward now turns clockwise and skip back anticlockwise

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
