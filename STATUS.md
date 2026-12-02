# Status (branch `homekit-extras`)

Last updated 2026-12-03. Released: **v1.19.5.0** (tested). Feature list: [README.md](README.md).
Changes by version: [CHANGELOG.md](CHANGELOG.md).

## In progress

Nothing waiting for testing. v1.19.5.0 adds TV Status input reorder / rename / hide, eARC: ON / OFF from the sound output, and the eARC device's name. v1.19.2.0 covers 1.16.0.0 to 1.19.1.0: Energy Total, lower
memory, TV Input and TV Status dials (pages: Status, Inputs, Brightness, Input), Now Playing
volume (from a Homebridge fan, e.g. the HomePod), and helper 1.19.0.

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
