"""Turns off the Godrej Aer Smart Matic's own timer: saves what it holds to original-timer.json,
removes its stored schedules, stops the running interval, then reads both back.

  clear-timer.py            clear the timer and schedules
  clear-timer.py --status   only read them, change nothing
  clear-timer.py --force    clear even if the current ones could not be read (no backup)
"""
import asyncio
import json
import os
import sys
import time

CHAR = "6e40000%d-b5a3-f393-e0a9-e50e24dcca9e"
BACKUP = os.path.expanduser("~/airfreshener-helper/original-timer.json")
DAYS = ("Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun")
INTERVAL = {112: 10, 121: 10, 131: 10, 113: 20, 122: 20, 132: 20, 114: 40, 123: 40, 133: 40}
STARTED_BY = {11: "the app", 12: "a schedule", 13: "its button"}
BREAK = object()


def item(b, i):
    """One CBOR value at i: (value, next index). IndexError: the message is not complete yet."""
    head = b[i]
    i += 1
    major, info = head >> 5, head & 31
    if major == 7:
        return {20: False, 21: True, 31: BREAK}.get(info), i
    if info < 24:
        n = info
    elif info < 28:
        size = 1 << (info - 24)
        if i + size > len(b):
            raise IndexError
        n = int.from_bytes(b[i:i + size], "big")
        i += size
    elif info == 31 and major in (4, 5):
        n = None
    else:
        raise ValueError("unexpected CBOR")
    if major == 0:
        return n, i
    if major == 1:
        return -1 - n, i
    if major in (2, 3):
        if i + n > len(b):
            raise IndexError
        raw = bytes(b[i:i + n])
        return (raw.hex() if major == 2 else raw.decode("utf-8", "replace")), i + n
    if major not in (4, 5):
        raise ValueError("unexpected CBOR")
    values = []
    want = None if n is None else n * (2 if major == 5 else 1)
    while want is None or len(values) < want:
        value, i = item(b, i)
        if value is BREAK:
            break
        values.append(value)
    return (dict(zip(values[::2], values[1::2])) if major == 5 else values), i


def describe(status, schedules):
    code = status.get("cS") or 0
    if code in INTERVAL:
        print(f"  Timer: every {INTERVAL[code]} min, started by {STARTED_BY.get(code // 10, '?')}")
    else:
        print(f"  Timer: off (code {code})")
    entries = schedules.get("S") or []
    print(f"  Schedules: {len(entries) or 'none'}")
    for entry in entries:
        mask, hour, minute, sprays, every = bytes.fromhex(entry["s"])
        days = ", ".join(d for k, d in enumerate(DAYS) if mask & (64 >> k))
        print(f"    {days}: from {hour:02d}:{minute:02d}, every {every} min, {sprays} sprays")
    return code not in INTERVAL and not entries


async def exchange(kinds):
    """Sends these messages on a connection of their own; the replies, None for each not answered."""
    from bleak import BleakClient, BleakScanner

    found = [None] * len(kinds)
    try:
        device = await BleakScanner.find_device_by_name("Smart Matic", timeout=20)
        if not device:
            print("  (freshener not found)")
            return found
        async with BleakClient(device, timeout=20) as client:
            buffer, replies = bytearray(), asyncio.Queue()

            def on_data(_, data):
                buffer.extend(data)
                try:
                    message, _end = item(buffer, 0)
                except IndexError:
                    return  # more to come
                except ValueError:
                    buffer.clear()
                    return
                buffer.clear()
                if isinstance(message, dict):
                    replies.put_nowait(message)

            try:
                await client.start_notify(CHAR % 1, on_data)
            except Exception:
                pass  # the unit refuses the subscription but still answers
            await asyncio.sleep(0.5)
            for n, (kind, extra) in enumerate(kinds):
                buffer.clear()
                message = b"\xbf\x62mT\x18" + bytes([kind]) + b"\x62mN\x18" + bytes([kind + 50]) + extra + b"\xff"
                await client.write_gatt_char(CHAR % 3, message, response=False)
                try:
                    while found[n] is None:
                        reply = await asyncio.wait_for(replies.get(), 6)
                        if reply.get("mT") == kind + 50:
                            found[n] = reply
                except asyncio.TimeoutError:
                    pass
    except Exception as e:
        print(f"  (connection lost: {e or type(e).__name__})")
    return found


async def read():
    """The status and the schedules, in up to 3 tries."""
    for _ in range(3):
        status, schedules = await exchange([(107, b""), (109, b"")])
        if status and schedules:
            return status, schedules
        await asyncio.sleep(3)
    return None, None


async def main():
    only_read, force = "--status" in sys.argv, "--force" in sys.argv
    print("Reading the freshener...")
    status, schedules = await read()
    if status and schedules:
        print("Now:")
        if describe(status, schedules):
            print("Nothing to clear: the timer is off.")
            return
    elif only_read or not force:
        sys.exit("Could not read the current timer, so nothing was changed. Try again (or add --force).")
    if only_read:
        return
    if status and schedules and not os.path.exists(BACKUP):
        with open(BACKUP, "w") as f:
            json.dump({"readAt": time.ctime(), "status": status, "schedules": schedules}, f, indent=1)
        print(f"Saved to {BACKUP}")

    for attempt in range(1, 4):
        if not schedules or schedules.get("S"):
            (removed,) = await exchange([(108, b"")])
            print(f"Remove schedules: {'confirmed' if removed and removed.get('ack') == 200 else 'not confirmed'}")
            await asyncio.sleep(3)
        (stopped,) = await exchange([(106, b"\x62sS\xf5")])
        print(f"Stop timer (try {attempt}): {'confirmed' if stopped and stopped.get('ack') == 200 else 'not confirmed'}")
        await asyncio.sleep(3)
        status, schedules = await read()
        if status and schedules:
            print("After:")
            if describe(status, schedules):
                print("Done: the timer is off.")
                return
    sys.exit("The timer is still on, or could not be read back.")


if __name__ == "__main__":
    asyncio.run(main())
