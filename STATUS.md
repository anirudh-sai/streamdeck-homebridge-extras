# Status (branch `homekit-extras`)

Last updated 2026-12-02. Released: **v1.15.5.0** (tested). Feature list: [README.md](README.md).
Changes by version: [CHANGELOG.md](CHANGELOG.md).

## In progress

Built, pushed, waiting for testing (not released):

- **1.16.0.0** Energy Total action; energy reads in the background (fixes the deck lag).
- **1.16.1.0** Lower memory: no console logging of every event and image; one shared delay timer.
- **1.16.2.0** TV Input dial: press and turn to pick, release to switch; a plain turn does nothing.
- **1.17.0.0** TV Status action (LG webOS) and the helper's `/tv`. Needs the helper update
  below, then accepting the "Stream Deck helper" prompt on the TV once. Signal format and
  ALLM are not readable over the TV's network API (checked on the C3).
- **1.18.0.0** TV Status: picture mode, brightness, an Inputs pane (press and turn, release to
  switch). Dial Stack release fallback (TV Input too). Now Playing: TV volume on the strip,
  volume step setting, optional press and turn to skip tracks. Needs the helper update.
  Frame rate, QMS and VRR are not in the network API either (checked against bscpylgtv).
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
