# Status (branch `homekit-extras`)

Last updated 2026-12-02. Released: **v1.9.2.0**. Everything after that is built and
pushed to this branch but **not tested on the device and not released**. It gets
released (GitHub release, README features, release notes) once testing confirms it
works.

Latest build: **1.15.3.0**. Build it with `dotnet fsi build.fsx -- -p build` or take
the packed `.streamDeckPlugin` from the build PC.

## What is waiting for testing

| Version | Change | Needs the Mac? |
|---|---|---|
| 1.9.3.0 | Now Playing skip arrows point the right way | No |
| 1.10.0.0 | **AC** action (LG ThinQ): dial strip and keys, per-model profile (US-Q19KWZE3: cooling only, Viraat, Diet Cool, 4-way swing) | No |
| 1.11.0.0 | AC main switch (smart plug) with "… is off" overlay; fan speed goes to Auto after the top speed | No |
| 1.12.0.0 | AC power only by press-and-turn: right turns on (main switch first), left at lowest fan asks "Turn off the AC?" | No |
| 1.13.0.0 | AC strip: tap = swing, double tap = next mode (Cool → Dry → Viraat → Diet Cool → Fan) | No |
| 1.14.0.0 | **Air Purifier** action (Dyson); **Energy Meter** action; Air Quality values shrink and scroll; AC mode read from the mode switches, display-light bulb chip | Energy Meter: yes (helper `/power`) |
| 1.14.1.0 | Purifier air page looks like the Air Quality strip; the info page stays where you put it | No |
| 1.14.2.0 | Purifier fan and Auto applied one command at a time, with a check 1.2 s after each (the Dyson drops commands under a second apart) | No |
| 1.14.3.0 | Helper login (Basic auth) in the helper and the plugin | Yes |
| 1.15.1.0–1.15.3.0 | Plug list loads when settings open; Tuya plugs re-measure before each read; OFF state (grey, red if still drawing); helper URL and login set once for all actions | 1.15.2: yes (new helper) |
| 1.15.0.0 | Energy Meter reads Tapo (incl. Matter P116M), Tuya and WiZ plugs directly through the helper, picked from a **Plug** menu; TV Input rename and reorder | Yes (new helper) |

## Tasks on the Mac

1. **Get the code**
   - First time: `git clone -b homekit-extras https://github.com/anirudh-sai/streamdeck-homebridge-extras.git ~/streamdeck-homebridge-extras`
   - After that: `cd ~/streamdeck-homebridge-extras && git pull`
2. **Install the new helper**
   `cp ~/streamdeck-homebridge-extras/tools/nowplaying-helper/nowplaying_helper.py ~/nowplaying-helper/`
3. **Set the helper login.** In `~/Library/LaunchAgents/local.streamdeck.nowplaying.plist`,
   add this block before `<key>RunAtLoad</key>`, with your own password:
   ```xml
   <key>EnvironmentVariables</key>
   <dict>
       <key>NOWPLAYING_HELPER_USERNAME</key>
       <string>streamdeck</string>
       <key>NOWPLAYING_HELPER_PASSWORD</key>
       <string>your password</string>
   </dict>
   ```
4. **Restart the helper**
   ```sh
   launchctl unload ~/Library/LaunchAgents/local.streamdeck.nowplaying.plist
   launchctl load ~/Library/LaunchAgents/local.streamdeck.nowplaying.plist
   tail -f /tmp/nowplaying-helper.log
   ```
   Expect `Login required (user streamdeck)` and `Connected to <Apple TV>`.
   This version of the helper has not been run yet. If it fails to start, copy
   the error from the log.
5. **Check it**
   - `curl -u streamdeck:'your password' http://localhost:8765/nowplaying` answers as before
   - `curl http://localhost:8765/nowplaying` (no login) returns `Helper login wrong`
   - `curl -u streamdeck:'your password' http://localhost:8765/power/devices` lists
     the plugs, and the log shows `Plugs found: …` (Tapo needs Third-Party
     Compatibility on in the Tapo app)

## Tasks on the Stream Deck PC

1. Install the 1.15.3.0 `.streamDeckPlugin`.
2. Open any **Now Playing** or **Energy Meter** action and set **Helper URL**
   (`http://<mac name or IP>:8765`), **Helper user** and **Helper password** once.
   They are shared by every such action, like the Homebridge login.
3. Test, then report what works and what does not:
   - **AC:** turn on with press-and-turn right (with AC Main off, then on), turn
     off with the fan at its lowest (press, turn left, tap). Check tap for swing,
     double tap for the mode cycle, and the Viraat mode and bulb chip.
   - **Purifier:** fan 1–10 and Auto from the dial and keys. Check that it ends up
     where the strip says within a few seconds, and that no alert triangle appears.
     Check Night mode (press-and-turn), info pages (tap) and monitoring (double tap).
   - **Air Quality:** 3-digit PM values fit.
   - **Now Playing:** still works with the login, and the skip arrows point the right way.
   - **Energy Meter:** pick each plug from **Plug** (AC Main, PC main, wall unit
     main, Fridge, Water Purifier, Radiator, Power Strip, WiZ socket). Check the
     watts against the Tapo / Smart Life apps.
   - **TV Input:** rename an input, move one with ↑ ↓, and check the strip and
     the next-input key follow.

## Open points

- **Purifier dial press** toggles power directly, unlike the AC's press-and-turn.
  Say if it should use the AC gesture.
- **Dyson filters:** the Homebridge plugin publishes one filter life, so a carbon
  and electrostatic split is not shown. To get both, the helper would read the
  purifier directly. Not started.
- **Homebridge Tuya power DPs:** Fridge, Water Purifier and Bedroom Plug are set
  to DPs 7/8/9 in TuyaLan, but the plugs report power on 18/19/20, so Homebridge
  and HomeKit show 0. The helper ignores this; fixing the TuyaLan config is only
  needed for Eve/Home. AC Main is set as 	ype: Plug (P100) in homebridge-tapo;
  PowerPlug would publish its power in Homebridge too.
- **Hairdryer, Bedroom Plug:** did not answer during the check (offline?).
- **Purifier verification:** not yet known whether Homebridge UI's per-accessory
  read returns the Dyson's latest state or a cached one. If cached, the plugin may
  resend a command that already worked. That is harmless.
- **AC timings:** the 10 s boot delay after AC Main turns on, and the 15 s
  retries, are guesses.
- **HomeKit-native and Matter sensors:** deferred to the Home Assistant migration
  (read through HA's API, sensors only).
