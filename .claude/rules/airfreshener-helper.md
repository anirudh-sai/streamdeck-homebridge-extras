---
paths:
  - "tools/airfreshener-helper/**"
  - "src/StreamDeck.Homebridge/Freshener*"
  - "src/StreamDeck.Homebridge/Pi/Components/ActionFreshener.fs"
---

# Bathroom freshener: decisions

Godrej Aer Smart Matic over Bluetooth LE. Rules in `Freshener.fs` (pure `step` function), wiring in
`PluginAgent.fs` ("Bathroom freshener"), Bluetooth in `tools/airfreshener-helper/main.swift`.

## Architecture

- **No Homebridge accessory, no HomeKit automation.** HomeKit is near its automation limit. The
  plugin only reads switch and light states from Homebridge.
- **A separate signed app does the Bluetooth.** macOS grants Bluetooth per app; a background service
  such as Homebridge cannot reliably show the prompt. Rebuilding the app (ad hoc signature) makes
  macOS ask again, so avoid needless rebuilds and tell the user when one is coming.
- **Connect per spray, then disconnect**: saves the freshener's batteries, and nothing needs pairing
  or reconnecting after a battery change. A failed connection forgets the saved ID and scans by name.
- **Loopback only, POSTs need a header**, and the CORS preflight is answered only for a local page
  (`null` / `file://`), so a website cannot spray.
- **Only the plugin next to the helper acts** (helper URL at 127.0.0.1), so two Stream Decks never
  both spray.

## Spray rules (the user's)

- Never on a schedule. Never while Someone home is off or unknown.
- A visit = the light was on. It ends once the light is off and the door closed for 20 s (so
  shutting the door before the light comes on is not "empty").
- After a visit, spray if: the last spray was > 30 min ago, OR (light on > 5 min AND humidity never
  > 80 %), OR a shower is due. This is either/or: a shower after 30 min still sprays.
- Recent shower turning on = one spray, whatever the time and humidity; still counts up to 15 min
  after the visit ended, unless that visit got a spray. Already on at startup does not count.
- Someone home turning on after >= 2 min off = one spray (waits for the light to go off).
- An unknown or offline input decides nothing.
- **At most one spray per request**: a command that went out is never sent again, acknowledged or
  not. Only a spray that did not reach the freshener is retried (3 tries, 20 s apart).
- A manual press ignores the rules and restarts the 30 minutes.

## Display

- Smart Panels: a key for 2 min after a spray, taking a plug's place; otherwise the very last
  fallback. Never a dial, and never beside a Freshener action on the same page. Two presses within 5 s there, as
  those keys change by themselves; one press on its own key.
- Battery and timer are read after each spray, else every 6 h (15 min while a warning shows).
  Low at 2.5 V; under 2.4 V the freshener confirms sprays without spraying.
- Refill reset: hold the key or dial, then press within 5 s. It never sprays, and only ever happens by
  hand.
- Another Stream Deck shows the last spray and battery the acting one shares through the Now Playing
  helper (`/smart/sync` times `freshener`, `freshenerdevice`). A press there is an ask (`freshenerask`)
  that the acting one carries out once, if under 20 s old, and answers (`fresheneranswer`). The rules
  and Bluetooth stay on one Mac.
- The built-in timer only raises a warning. Turning it off is a manual step (`clear-timer.py`).

## Protocol

- Service `6e400000-…`; write commands to `6e400003-…` (without response); replies notify on
  `6e400001-…`. Subscribing to it reports an error but the replies still come.
- CBOR maps `{mT, mN: mT + 50, …}`; the reply has `mT + 50` and `ack: 200`. A reply can span several
  notifications.
- 104 spray (`rI: 0`), 107 status (`bV` mV, `cS` timer code; 0 and 111 = off), 109 read schedules,
  108 remove schedules, 106 stop timer (`sS: true`), 105 reset refill (`rR: true`). The status's `sC`
  holds the sprays since the refill was reset (sum its numbers; a refill is about 2200). The unit may drop the link after a command:
  one connection per step in `clear-timer.py`.

## Working on it

- Ask before sending a real spray; use `POST /check` to test the link.
- Test rule changes by running `step` over simulated visits (compiled `Freshener.fs.js` in Node).
- Do not send 106 or 108 without the user asking.
