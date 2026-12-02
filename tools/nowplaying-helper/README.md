# Now Playing helper (runs on the Homebridge Mac)

The Stream Deck **Now Playing** action shows the Apple TV's app, artwork, title,
details and progress. Homebridge's API drops the title and artist that Apple TV
Enhanced publishes, so this small service reads them from the Apple TV directly
and serves them over HTTP on port 8765.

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

## 4. Point the Stream Deck at it

Add the **Now Playing** action to a dial (or key) and set **Helper URL** to
`http://<mac name or IP>:8765`. A fixed IP or a `.local` name is best.

## 5. Updating the helper

When a plugin release says to restart the helper, do this on the Mac. Nothing
new needs installing.

1. Copy the new `nowplaying_helper.py` over `~/nowplaying-helper/nowplaying_helper.py`.
2. Restart it. If it starts at login:

   ```sh
   launchctl unload ~/Library/LaunchAgents/local.streamdeck.nowplaying.plist
   launchctl load ~/Library/LaunchAgents/local.streamdeck.nowplaying.plist
   tail -f /tmp/nowplaying-helper.log
   ```

   If you run it by hand, stop it with Ctrl+C and run the same command again.
3. Check it: `curl http://localhost:8765/nowplaying` should still answer.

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
**Helper user** and **Helper password** on every Now Playing and Energy Meter
action, under Helper URL. A wrong login shows "Helper login wrong".

To test with curl: `curl -u streamdeck:'your password' http://localhost:8765/nowplaying`.
Without `-u` you should get `Helper login wrong`.

It is plain HTTP, so the login keeps other people on your network out, but anyone
who can watch the traffic can read it. Keep port 8765 off the internet either way.

## Energy Meter (`/power`)

The Stream Deck **Energy Meter** action uses the same helper, on the same URL
and port as Now Playing (`http://<mac name or IP>:8765`). Homebridge UI's API
leaves out the Eve power characteristics (watts, volts, amps, kWh), so the
helper reads them from the Homebridge bridge itself:

```
GET /power?bridge=<ip:port>&aid=<accessory id>
→ {"watts": ..., "volts": ..., "amps": ..., "kwh": ...}   (null where not reported)
```

The plugin works out the bridge and accessory id from the plug you pick, so
you never type them in. To test by hand, use any bridge port and accessory id
from Homebridge (a child bridge's port is on its page in Homebridge UI). A device
that does not measure power returns all nulls, which still shows the endpoint works:

```sh
curl "http://localhost:8765/power?bridge=<homebridge IP>:<bridge port>&aid=<accessory id>"
```

- **Bridge PIN:** read from `~/.homebridge/config.json`. If your Homebridge
  storage is elsewhere, add `--homebridge-config /path/to/config.json`, or give
  the PIN with `--hap-pin 123-45-678`.
- **Insecure mode:** Homebridge must run with `-I`. Homebridge UI turns it on
  for accessory control, so it normally already is. Without it the action
  shows "Bridge refused the PIN".
- Only bridges on private network addresses are read.
- The plug must measure power (e.g. Tapo P110, not P100). Otherwise the
  action shows "No power readings".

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
