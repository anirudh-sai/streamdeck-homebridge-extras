"""Golden test: the glow helper's whole answer for every test cover, against the one recorded.

The answers (tests/golden/*.json) were recorded from the code before a refactor: any change to a
segment, a light or the PC's LEDs fails here. Covers come from tests/covers (synthetic, in the
repository) and, when present, tests/covers-local (real album covers, kept out of the repository;
their answers in tests/covers-local/golden).

    python3 -m unittest discover -s tests          # check
    GLOW_RECORD=1 python3 -m unittest tests.test_render   # record (only for a wanted change)
"""

import json
import os
import tempfile
import unittest
from pathlib import Path

from _load import glow, DESK

HERE = Path(__file__).resolve().parent
SETS = [(HERE / "covers", HERE / "golden"), (HERE / "covers-local", HERE / "covers-local" / "golden")]
RECORD = os.environ.get("GLOW_RECORD") == "1"


def covers():
    for folder, golden in SETS:
        if folder.is_dir():
            for path in sorted(folder.iterdir()):
                if path.suffix.lower() in (".png", ".jpg", ".jpeg", ".img"):
                    yield path, golden / f"{path.stem}.json"


def answer(path: Path) -> dict:
    # Through JSON, as the helper receives it (tuples become lists, keys strings).
    return json.loads(json.dumps(glow.render(path.read_bytes(), DESK)))


def first_difference(want, got, where="answer"):
    if type(want) is not type(got):
        return f"{where}: {want!r} != {got!r}"
    if isinstance(want, dict):
        for k in sorted(set(want) | set(got), key=str):
            if k not in want or k not in got:
                return f"{where}.{k}: {'missing' if k not in got else 'new'}"
            diff = first_difference(want[k], got[k], f"{where}.{k}")
            if diff:
                return diff
        return None
    if isinstance(want, list):
        if len(want) != len(got):
            return f"{where}: {len(want)} items != {len(got)}"
        for i, (a, b) in enumerate(zip(want, got)):
            diff = first_difference(a, b, f"{where}[{i}]")
            if diff:
                return diff
        return None
    return None if want == got else f"{where}: {want!r} != {got!r}"


class GoldenRender(unittest.TestCase):
    def test_every_cover(self):
        seen = 0
        for path, golden in covers():
            seen += 1
            with self.subTest(cover=path.name):
                got = answer(path)
                got.pop("engine", None)  # the version moves with every release
                if RECORD:
                    golden.parent.mkdir(exist_ok=True)
                    golden.write_text(json.dumps(got, indent=1, sort_keys=True))
                    continue
                self.assertTrue(golden.exists(), f"no recorded answer for {path.name}")
                want = json.loads(golden.read_text())
                self.assertEqual(None, first_difference(want, got), path.name)
        self.assertGreater(seen, 20, "too few test covers found")


def synthetic():
    return sorted(p for p in (HERE / "covers").iterdir() if p.suffix.lower() in (".png", ".jpg"))


class GoldenFallbacks(unittest.TestCase):
    """The paths taken without a calibrated desk (no strip-map.json: the strip in rows) and
    without the cover's map (cover not read: the blob placement), for every synthetic cover."""

    def check(self, name: str, make):
        got = {p.name: json.loads(json.dumps(make(p))) for p in synthetic()}
        golden = HERE / "golden" / f"_{name}.json"
        if RECORD:
            golden.write_text(json.dumps(got, indent=1, sort_keys=True))
            return
        want = json.loads(golden.read_text())
        self.assertEqual(None, first_difference(want, got, name))

    def test_no_desk_map(self):
        with tempfile.TemporaryDirectory() as empty:
            self.check("no-desk-map", lambda p: _without_engine(glow.render(p.read_bytes(), Path(empty))))

    def test_no_cover_map(self):
        desk = glow.Desk(DESK).read()
        self.check("no-cover-map", lambda p: glow.strip_states(glow.cover_palette(p.read_bytes()), None, desk))


def _without_engine(out: dict) -> dict:
    out.pop("engine", None)
    return out


if __name__ == "__main__":
    unittest.main()
