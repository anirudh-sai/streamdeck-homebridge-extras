# Status (branch `homekit-extras`)

Last updated 2026-12-03. Released: **v1.22.5.0** (tested). Feature list: [README.md](README.md).
Changes by version: [CHANGELOG.md](CHANGELOG.md).

## In progress

Nothing waiting for testing. v1.22.5.0 covers 1.20.0.0 to 1.22.5.0: the **Sensors** action (Tapo hub
and Tuya door / temperature / humidity sensors, renamable, comfort ratings), TV Status volume (a
Volume from fan, shown under the brightness, its own page, a turn on the Status page changes it),
and helper 1.21.0 (`/sensors`). Update the helper on the Mac for Sensors.

## Future scope

- **Aqara sensors** (FP2 presence sensor, G2H Pro hub and its Zigbee sensors): left for the Home
  Assistant migration, then read through HA's API (sensors only), like the other HomeKit-native
  and Matter sensors below. Tried and dropped: they are paired to Apple Home over HomeKit, so the
  helper cannot be a second controller; Aqara's open cloud API (developer.aqara.com) accepted the
  login only on the Europe server and found no devices, since the app account is on the India
  region, which Aqara's docs do not list; the Shortcuts command line refuses Home "Get state"
  ("Operation is not supported"). A Home automation pushing door events to the helper through a
  Shortcut was not tried. The Sensors widget would also need a presence view for the FP2.
- **Onvis motion sensor (Thread)**: HomeKit over Thread only, so the helper cannot read it.
  Also for the Home Assistant migration, with the Aqara sensors.

Not possible without extra hardware or a rooted TV: the signal format and frame rate
(4K 120, chroma, VRR, ALLM, QMS). The TV's network API refuses every call for them
(checked live on the C3). Options if wanted later: read the PC's own display mode for
the PC input (needs a small Windows helper), or an HDMI analyser such as an HDFury.

## Updating the Mac (helper)

```sh
cd ~/streamdeck-homebridge-extras && git pull
cp tools/nowplaying-helper/nowplaying_helper.py ~/nowplaying-helper/
launchctl kickstart -k gui/$(id -u)/local.streamdeck.nowplaying
tail -f /tmp/nowplaying-helper.log    # expect "Login required", "Plugs found: ..." and "LG TVs: ..."
```

The login, plist and plug setup are in [tools/nowplaying-helper/README.md](tools/nowplaying-helper/README.md).

## Open points

- **Purifier dial press** toggles power directly, unlike the AC's press-and-turn.
  Say if it should use the AC gesture.
- **Dyson filters:** the Homebridge plugin publishes one filter life, so a carbon
  and electrostatic split is not shown. To get both, the helper would read the
  purifier directly. Not started.
- **Homebridge Tuya power DPs:** Fridge, Water Purifier and Bedroom Plug are set
  to DPs 7/8/9 in TuyaLan, but the plugs report power on 18/19/20, so Homebridge
  and HomeKit show 0. The helper does not depend on this; fixing the TuyaLan
  config is only needed for Eve/Home. AC Main is set as `type: Plug` (P100) in
  homebridge-tapo; `PowerPlug` would publish its power in Homebridge too.
- **Hairdryer, Bedroom Plug:** did not answer during the check (offline?).
- **AC timings:** the 10 s boot delay after AC Main turns on, and the 15 s
  retries, are guesses.
- **HomeKit-native and Matter sensors:** deferred to the Home Assistant migration
  (read through HA's API, sensors only).
