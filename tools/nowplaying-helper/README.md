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

## Notes

- **Watch Apple TV Enhanced after starting it.** The helper opens its own
  connection to the Apple TV. Apple TVs accept several, but if Apple TV Enhanced
  starts logging disconnects, stop the helper and tell whoever maintains this.
- **No password.** Anyone on your network can read what is playing and send
  play/pause and volume. Keep port 8765 off the internet.
- App icons come from the App Store. Apple's tvOS-only apps (Music, TV, Movies,
  Podcasts, Fitness) are mapped to their App Store listings in `ICON_ALIASES` in
  the script. Apps with no listing (Photos, Settings, Computers, App Store, Search,
  Arcade, and apps removed from the store) show a letter badge.
- When pairing, use AirPlay credentials too (see above): without them the Apple TV
  sends no title, app or artwork.
