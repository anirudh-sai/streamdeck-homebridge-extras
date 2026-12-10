"""Scenario traces: the table light logic (scenes, the album glow, the power spot, the other
lights, the PC) driven through scripted scenarios in a fake home (world.py). Each scenario's
trace (every request to a light, Homebridge, the glow engine or the PC, and every log line) is
compared with the one recorded in tests/golden; a refactor must leave them all the same.

    python3 -m unittest discover -s tests                       # check
    NPH_RECORD=1 python3 -m unittest discover -s tests          # record (for a wanted change)
"""

import json
import os
import unittest
from pathlib import Path

import world as w
from _load import nph


def nph_error(text):
    return nph.PlugError(text)

GOLDEN = Path(__file__).resolve().parent / "golden"
RECORD = os.environ.get("NPH_RECORD") == "1"


class Scenario(unittest.IsolatedAsyncioTestCase):
    maxDiff = None

    async def run_world(self, name: str, script, prepare=None, **options):
        world = w.World(**options)
        if prepare:
            prepare(world)  # before the helper's objects start (files they read at start)
        await world.start()
        try:
            await script(world)
        finally:
            await world.stop()
        events = world.trace.events
        golden = GOLDEN / f"{name}.json"
        if RECORD:
            GOLDEN.mkdir(exist_ok=True)
            golden.write_text(json.dumps(events, indent=1) + "\n")
            return events
        want = json.loads(golden.read_text())
        for i, (a, b) in enumerate(zip(want, events)):
            self.assertEqual(a, b, f"{name}: event {i} differs (before it: {want[max(0, i - 3):i]})")
        self.assertEqual(len(want), len(events), f"{name}: {len(events)} events, recorded {len(want)}")
        return events

    # The album glow -------------------------------------------------------------------------

    async def test_glow_cover_change_pause_and_hand_back(self):
        async def script(x):
            x.glow("cover-a", 200)
            x.glow("cover-b", 20)
            await x.ticks(3, label="scene set, nothing playing")
            x.np.play("Song A", "cover-a")
            await x.ticks(3, label="playing cover A")
            await x.ticks(3, seconds=3, label="same cover: engine and PC watched")
            x.np.play("Song B", "cover-b")
            await x.ticks(3, label="cover B")
            x.np.pause()
            await x.ticks(5, seconds=10, label="paused past the hold")
            x.np.play("Song B", "cover-b")
            await x.ticks(3, label="playing again")
            x.np.app_id = "com.google.ios.youtube"
            await x.ticks(2, label="another app")

        await self.run_world("glow_cover_change_pause_and_hand_back", script)

    async def test_glow_dark_cover_turns_lights_off_and_back(self):
        async def script(x):
            x.glow("dark", 0, dark=True)
            x.glow("bright", 120)
            x.np.play("Black", "dark")
            await x.ticks(3, label="dark cover: other lights off")
            x.trace.add("file", json.loads((x.folder / "album-darkened.json").read_text()))
            x.np.play("Green", "bright")
            await x.ticks(3, label="bright cover: lights on again")
            x.trace.add("file", (x.folder / "album-darkened.json").exists())

        await self.run_world("glow_dark_cover", script)

    async def test_glow_engine_down_and_back(self):
        async def script(x):
            x.glow("cover-a", 200)
            x.engine_up = False
            x.np.play("Song A", "cover-a")
            await x.ticks(3, label="engine down")
            await x.ticks(6, label="still down: retried every 10 s")
            x.engine_up = True
            await x.ticks(6, label="engine back")
            x.engine_stamp = "1.0/2"
            await x.ticks(4, seconds=3, label="new engine file: cover drawn again")

        await self.run_world("glow_engine_down_and_back", script)

    async def test_glow_album_switch_and_fp2(self):
        async def script(x):
            x.glow("cover-a", 200)
            x.np.play("Song A", "cover-a")
            await x.ticks(3, label="glow on")
            x.switch(w.ALBUM_SWITCH, False)
            await x.ticks(3, label="album switch off: scene look back")
            x.switch(w.ALBUM_SWITCH, True)
            await x.ticks(3, label="album switch on: glow at once")
            x.switch(w.FP2, True)
            await x.ticks(3, label="FP2 off state on: glow steps aside")
            x.switch(w.FP2, False)
            await x.ticks(3, label="FP2 clear")

        await self.run_world("glow_album_switch_and_fp2", script)

    async def test_glow_outside_switch_off_until_next_song(self):
        async def script(x):
            x.glow("cover-a", 200)
            x.glow("cover-b", 300)
            x.np.play("Song A", "cover-a")
            await x.ticks(3, label="glow on")
            x.light_switched("table front", False)
            x.light_switched("Table", False)
            await x.ticks(4, label="switched off in the Home app")
            x.light_switched("table front", True)
            x.light_switched("Table", True)
            await x.ticks(4, label="on again, same song: still paused")
            x.np.play("Song B", "cover-b")
            await x.ticks(4, label="next song: glow back")

        await self.run_world("glow_outside_switch_off", script)

    async def test_glow_lights_off_unreadable_and_failing(self):
        async def script(x):
            x.glow("cover-a", 200)
            x.glow("cover-b", 20)
            x.glow("cover-c", 120)
            x.light_switched("wall unit", False)
            x.np.play("Song A", "cover-a")
            await x.ticks(3, label="glow starts with the wall unit off: left alone")
            x.light_switched("wall unit", True)
            x.unreadable.add(w.WALL)
            x.np.play("Song B", "cover-b")
            await x.ticks(3, label="wall unit on, its look not readable: still left alone")
            x.unreadable.clear()
            x.np.play("Song C", "cover-c")
            await x.ticks(3, label="look readable: taken in")
            x.np.play("Song A", "cover-a")
            await x.tick(0.5, label="quick skips: settle and gap")
            x.np.play("Song B", "cover-b")
            await x.ticks(5, seconds=0.5)
            x.lights[w.TABLE].fail = nph_error("strip not answering")
            x.np.play("Song C", "cover-c")
            await x.ticks(3, label="the strip fails once")
            await x.ticks(2, label="tried again")

        await self.run_world("glow_lights_off_unreadable_failing", script)

    async def test_glow_dark_kept_over_restart(self):
        def prepare(x):
            look = {"hap": {"hue": 30, "sat": 80, "bri": 100}}
            (x.folder / "album-darkened.json").write_text(json.dumps({"looks": {w.FOOT: look, w.WALL: look}}))
            x.light_switched("smart light strip", False)
            x.light_switched("wall unit", False)

        async def script(x):
            x.glow("bright", 120)
            x.np.play("Green", "bright")
            await x.ticks(3, label="restarted mid dark cover: lights put on with the glow")
            x.trace.add("file", (x.folder / "album-darkened.json").exists())
            x.np.pause()
            await x.ticks(5, seconds=10, label="paused: looks from before")

        await self.run_world("glow_dark_kept_over_restart", script, prepare=prepare)

    async def test_test_pattern(self):
        async def script(x):
            await x.ticks(2, label="idle")
            for pattern in ({"pattern": "blocks"}, {"pattern": "markers", "segments": [29, 35]},
                            {"pattern": "rainbow"}, {"pattern": "spots", "spots": {"6": [120, 100]}},
                            {"pattern": "legs"}, {"pattern": "split"}):
                (x.folder / "strip-test.json").write_text(json.dumps(pattern))
                await x.ticks(2, label=f"pattern {pattern['pattern']}")
            (x.folder / "strip-test.json").unlink()
            await x.ticks(2, label="pattern removed: scene look back")

        await self.run_world("test_pattern", script)

    # Scenes ---------------------------------------------------------------------------------

    async def test_scene_set_again_and_new_scene(self):
        async def script(x):
            x.glow("cover-a", 200)
            x.np.play("Song A", "cover-a")
            await x.ticks(3, label="glow on")
            x.switch(w.EXECUTING, True)
            await x.ticks(2, label="scene logic running")
            x.switch(w.EXECUTING, False)
            await x.ticks(4, label="scene set again: its look, then the glow")
            x.switch(w.MOOD, False)
            x.switch(w.WORK, True)
            x.switch(w.IS_SET, False)
            await x.ticks(2, label="Work scene setting")
            x.switch(w.IS_SET, True)
            await x.ticks(5, label="Work scene set")

        await self.run_world("scene_set_again_and_new_scene", script)

    async def test_scene_conditions_and_window(self):
        async def script(x):
            await x.ticks(2, label="idle")
            x.switch(w.NEED_ON, False)
            x.switch(w.MOOD, False)
            x.switch(w.WORK, True)
            await x.ticks(4, label="Work scene, a must-be-on switch off")
            await x.ticks(4, seconds=60, label="window passes")
            x.switch(w.NEED_ON, True)
            x.switch(w.WORK, False)
            x.switch(w.MOOD, True)
            x.switch(w.EXECUTING, True)
            await x.ticks(2, label="Mood: lock on")
            x.switch(w.EXECUTING, False)
            await x.ticks(4, label="Mood set")
            x.down_bridges.add(w.SCENES)
            await x.ticks(2, label="bridge down")
            x.down_bridges.clear()
            await x.ticks(2, label="bridge back")

        await self.run_world("scene_conditions_and_window", script)

    async def test_light_through_homebridge_without_stand_in(self):
        async def script(x):
            await x.ticks(2, label="idle")
            x.light_switched("Table", False)
            await x.ticks(2, label="Table off in Homebridge")
            x.lights[w.TABLE].on = True
            await x.ticks(31, label="Homebridge stale: checked with the light")

        await self.run_world("light_without_stand_in", script, table_on_from=False)

    # The power spot -------------------------------------------------------------------------

    async def test_power_cut_with_light_off(self):
        async def script(x):
            x.glow("cover-a", 200)
            x.np.play("Song A", "cover-a")
            await x.ticks(3, label="glow on")
            x.switch(w.SUPPLY, False)
            x.switch(w.EXECUTING, True)
            await x.ticks(2, label="power cut: scene logic running")
            x.light_switched("table front", False)
            x.light_switched("Table", False)
            x.switch(w.EXECUTING, False)
            await x.ticks(5, label="scene turned the desk off: spot red")
            x.trace.add("file", json.loads((x.folder / "supply-spot.json").read_text()))
            await x.ticks(3, label="still out")
            x.switch(w.SUPPLY, True)
            x.switch(w.EXECUTING, True)
            await x.ticks(2, label="power back: scene logic running")
            x.switch(w.EXECUTING, False)
            await x.ticks(5, label="spot green")
            await x.ticks(4, seconds=4, label="green over: look from before")
            x.trace.add("file", (x.folder / "supply-spot.json").exists())

        await self.run_world("power_cut_light_off", script)

    async def test_power_cut_with_light_on(self):
        async def script(x):
            await x.ticks(2, label="idle, no music")
            x.switch(w.SUPPLY, False)
            await x.ticks(4, label="power cut, light stays on: spot over its look")
            x.switch(w.SUPPLY, True)
            await x.ticks(4, label="power back")
            await x.ticks(4, seconds=4, label="green over")

        await self.run_world("power_cut_light_on", script, openrgb=False)


if __name__ == "__main__":
    unittest.main()
