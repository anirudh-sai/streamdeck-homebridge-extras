#!/usr/bin/env python3
"""Sets up the Now Playing helper's Aqara cloud login (for the Sensors action), once.

Run with the helper's Python, in Terminal (it asks questions):
  ~/.homebridge/appletv-enhanced/.venv/bin/python3 ~/nowplaying-helper/set_aqara.py

First make a project at https://developer.aqara.com (sign in with the Aqara app's account):
Console -> Cloud Development -> Create project. It gives an App ID, a Key ID and an App Key.
This script asks for them and the account's e-mail or phone, has Aqara send you a
verification code, trades it for tokens, and keeps them in ~/.nowplaying-helper/aqara.json
(readable only by you). Nothing secret is printed. Then it lists what it can read.
"""

import asyncio
import getpass
import json
import os
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import aiohttp  # noqa: E402
import nowplaying_helper as helper  # noqa: E402

FILE = Path("~/.nowplaying-helper/aqara.json").expanduser()


async def main() -> None:
    account = input("Aqara account (e-mail or phone as used in the Aqara app): ").strip()
    app_id = input("App ID: ").strip()
    key_id = input("Key ID: ").strip()
    app_key = getpass.getpass("App Key: ").strip()
    if not (account and app_id and key_id and app_key):
        sys.exit("Everything is needed, nothing saved.")
    account_type = 0

    FILE.parent.mkdir(parents=True, exist_ok=True)
    async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=20)) as session:
        cloud = None
        # The account lives on one regional server: try each until one knows it.
        regions = sorted(helper.AQARA_DOMAINS, key=lambda r: r != "ger")  # Europe first, as the project's server
        for region in regions:
            candidate = helper.AqaraCloud.__new__(helper.AqaraCloud)
            candidate.path = FILE
            candidate.conf = {"appId": app_id, "keyId": key_id, "appKey": app_key, "region": region}
            try:
                await candidate._post(
                    session,
                    "config.auth.getAuthCode",
                    {"account": account, "accountType": account_type, "accessTokenValidity": "30d"},
                )
            except helper.PlugError as exc:
                print(f"  {region}: {exc}")
                continue
            cloud = candidate
            print(f"Aqara server: {region}. A verification code was sent to {account}.")
            break
        if cloud is None:
            sys.exit("No server accepted the account. Check the App ID, Key ID and App Key (and the account).")

        code = input("Verification code: ").strip()
        result = await cloud._post(
            session, "config.auth.getToken", {"authCode": code, "account": account, "accountType": account_type}
        )
        cloud.conf.update(
            {
                "account": account,
                "accessToken": result["accessToken"],
                "refreshToken": result["refreshToken"],
                "expiresAt": time.time() + int(result.get("expiresIn", 604800)),
            }
        )
        cloud._save()
        print(f"Saved {FILE} (mode 600).")

        devices = await cloud.devices(session)
        print(f"\n{len(devices)} Aqara device(s) on the account:")
        for info, values in devices:
            sensor = helper.aqara_sensor(info, values)
            kind = sensor["kind"] if sensor else "not shown (not a door or temperature sensor)"
            print(f"  {info.get('deviceName') or info.get('model')}  [{info.get('model')}]  -> {kind}")
            print(f"      resources: {', '.join(sorted(values)) or 'none'}")
    print("\nRestart the helper to pick it up:  launchctl kickstart -k gui/$(id -u)/local.streamdeck.nowplaying")


if __name__ == "__main__":
    asyncio.run(main())
