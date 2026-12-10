"""Unit tests: the colour helpers, the desk files and the socket server."""

import json
import shutil
import tempfile
import unittest
from pathlib import Path

from aiohttp.test_utils import TestClient, TestServer
from aiohttp import web

from _load import glow, DESK

COVERS = Path(__file__).resolve().parent / "covers"


class Hues(unittest.TestCase):
    def test_hue_apart(self):
        self.assertEqual(glow.hue_apart(10, 350), 20)
        self.assertEqual(glow.hue_apart(350, 10), 20)
        self.assertEqual(glow.hue_apart(0, 180), 180)
        self.assertEqual(glow.hue_apart(725, 5), 0)

    def test_strip_translate_undoes_strip_seen(self):
        # Sending strip_translate(h) shows h again (within rounding), outside the reds the
        # translator pins to pure red.
        for h in range(12, 347):
            with self.subTest(hue=h):
                self.assertLessEqual(glow.hue_apart(glow.strip_seen(glow.strip_translate(h)), h), 2)

    def test_reds_go_out_pure(self):
        for h in (348, 355, 0, 5, 10):
            self.assertEqual(glow.strip_translate(h), 0)
            self.assertEqual(glow.led_hue(h), 0)

    def test_light_hue_translators(self):
        self.assertEqual(glow.light_hue(123.4, "screen"), 123)
        self.assertEqual(glow.light_hue(200, "strip"), glow.strip_translate(200))
        self.assertEqual(glow.light_hue(200, ""), glow.led_hue(200))

    def test_led_hue_in_range(self):
        for h in range(0, 720, 7):
            self.assertTrue(0 <= glow.led_hue(h) < 360)
            self.assertTrue(0 <= glow.strip_translate(h) < 360)


class DeskFiles(unittest.TestCase):
    def test_calibrated_desk(self):
        desk = glow.Desk(DESK).read()
        self.assertEqual(desk["landmarks"]["streamdeck"], 29)
        self.assertEqual(desk["landmarks"]["irblaster"], 35)
        self.assertAlmostEqual(desk["positions"][35], 0.5)
        self.assertIn(30, desk["upper"])
        self.assertEqual(desk["spans"]["tvstands"], [32, 38])

    def test_missing_and_broken_files(self):
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp)
            empty = glow.Desk(folder).read()
            self.assertEqual(empty["positions"], {})
            self.assertEqual(empty["rows"], [list(range(glow.STRIP_SEGMENTS))])
            self.assertEqual(glow.Desk(folder).extras(), [])
            (folder / "strip-map.json").write_text("{not json")
            (folder / "album-lights.json").write_text("[1, 2]")
            self.assertEqual(glow.Desk(folder).read()["positions"], {})
            self.assertEqual(glow.Desk(folder).extras(), [])

    def test_extras(self):
        extras = {e[0]: e for e in glow.Desk(DESK).extras()}
        self.assertEqual(extras["Footwell"], ("Footwell", 2, (0.7, 1.0), 0.75, "strip"))
        self.assertEqual(extras["PC"][4], "screen")
        self.assertEqual(extras["table front"][2], (0.35, 0.65))


class RenderShape(unittest.TestCase):
    def test_answer_shape(self):
        out = glow.render((COVERS / "split.png").read_bytes(), DESK)
        self.assertEqual(out["engine"], glow.ENGINE_VERSION)
        self.assertEqual(len(out["states"]), glow.STRIP_SEGMENTS)
        for st in out["states"]:
            self.assertEqual(len(st), 4)
            self.assertTrue(0 <= st[0] < 360 and 0 <= st[1] <= 100)
            self.assertIn(st[2], (0, glow.STRIP_LEVEL))  # full brightness or off, never dimmed
        self.assertEqual(set(out["lights"]), {"table front", "footwell", "wall unit", "pc"})

    def test_unreadable_cover(self):
        with self.assertRaises(Exception):
            glow.render(b"not an image", DESK)


class Server(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.folder = Path(self.tmp.name)
        for name in ("strip-map.json", "album-lights.json"):
            shutil.copy(DESK / name, self.folder / name)
        self.engine = glow.Engine(self.folder)
        app = web.Application()
        app.add_routes([web.post("/render", self.engine.handle_render), web.get("/health", self.engine.handle_health)])
        self.client = TestClient(TestServer(app))
        await self.client.start_server()

    async def asyncTearDown(self):
        await self.client.close()
        self.tmp.cleanup()

    async def test_health(self):
        resp = await self.client.get("/health")
        self.assertEqual(resp.status, 200)
        body = await resp.json()
        self.assertEqual(body["engine"], glow.ENGINE_VERSION)
        self.assertTrue(body["stamp"].startswith(glow.STAMP))

    async def test_render_and_cache(self):
        cover = (COVERS / "teal-yellow.png").read_bytes()
        resp = await self.client.post("/render", data=cover)
        self.assertEqual(resp.status, 200)
        first = await resp.json()
        self.assertEqual(len(first["states"]), glow.STRIP_SEGMENTS)
        self.assertEqual((self.folder / "last-cover.img").read_bytes(), cover)
        self.assertEqual(len(self.engine.cache), 1)
        again = await (await self.client.post("/render", data=cover)).json()
        self.assertEqual(first, again)
        self.assertEqual(len(self.engine.cache), 1)

    async def test_desk_change_clears_cache(self):
        cover = (COVERS / "split.png").read_bytes()
        await self.client.post("/render", data=cover)
        before = (await (await self.client.get("/health")).json())["stamp"]
        path = self.folder / "album-lights.json"
        saved = json.loads(path.read_text())
        saved["extra"] = saved["extra"][:1]
        path.write_text(json.dumps(saved))
        import os
        os.utime(path, (1, 1))
        out = await (await self.client.post("/render", data=cover)).json()
        self.assertEqual(set(out["lights"]), {"table front"})
        self.assertNotEqual(before, out["stamp"])

    async def test_empty_and_bad_bodies(self):
        self.assertEqual((await self.client.post("/render", data=b"")).status, 400)
        resp = await self.client.post("/render", data=b"garbage")
        self.assertEqual(resp.status, 500)
        self.assertIn("error", await resp.json())


if __name__ == "__main__":
    unittest.main()
