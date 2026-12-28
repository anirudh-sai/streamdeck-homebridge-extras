# Air freshener helper

A small macOS app that lets the Stream Deck plugin spray a Godrej Aer Smart Matic (a Bluetooth LE
air freshener) without the vendor's app, Homebridge or HomeKit. The rules for when to spray are in
the plugin (`src/StreamDeck.Homebridge/Freshener.fs`); this app only talks to the freshener.

## Install

On the Mac whose plugin reaches the Now Playing helper at `127.0.0.1`, within Bluetooth range:

```bash
./install.sh
```

It needs the Xcode command line tools (`swiftc`), builds into `~/airfreshener-helper` and starts at
login. Allow Bluetooth for **AirFreshenerHelper** when macOS asks (it asks again after every
rebuild). Its log is `~/airfreshener-helper/helper.log`.

Then, in the settings of a Scene Controller or Scene Status action, under **Bathroom freshener**, pick the
bathroom light and door sensor, and optionally a humidity sensor and a recent shower switch. **Someone home** (under Screen blackout) must be set too.

## When it sprays

Once the bathroom is empty (the light went off and the door has been closed for 20 s), while someone
is home, if:

- the last spray was over 30 minutes ago, or
- the light was on for over 5 minutes and the humidity never went above 80 %, or
- the recent shower switch turned on (once each time it does).

Also once when someone comes home, and on a press of the **Freshener** action. Never on a schedule.

## Turn off the freshener's own timer

It can spray every 10, 20 or 40 minutes by itself (started by its button or the vendor's app). The
Freshener key warns when that is on.

```bash
python3 -m venv ~/airfreshener-helper/venv && ~/airfreshener-helper/venv/bin/pip install bleak
~/airfreshener-helper/venv/bin/python ~/airfreshener-helper/clear-timer.py            # turn it off
~/airfreshener-helper/venv/bin/python ~/airfreshener-helper/clear-timer.py --status   # only look
```

## HTTP

On `127.0.0.1:8766` only.

| Request | Does |
|---|---|
| `GET /status` | Bluetooth state, last result, battery and timer as last read |
| `POST /check` | Reads the battery and timer now, no spray |
| `POST /spray` | Sprays once; 200 only once the freshener confirms |
| `POST /refill` | Tells the freshener a new refill is in (resets its spray count), no spray; 200 only once it confirms |

POSTs need the header `X-Air-Freshener: 1`.

The protocol notes come from [buttplug.io](https://buttplug.io/stpihkal/protocols/godrej/),
[home-automation-india](https://home-automation-india.github.io/esphome/godrej-aer-smart-matic/) and
[ov1d1u/godrej_aer](https://github.com/ov1d1u/godrej_aer).
