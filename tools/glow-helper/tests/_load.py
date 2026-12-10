"""Loads glow_helper.py from the folder above (the file as it is in the repository)."""

import importlib.util
import logging
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
SOURCE = HERE.parent / "glow_helper.py"
DESK = HERE / "fixtures" / "desk"  # strip-map.json and album-lights.json as calibrated

_spec = importlib.util.spec_from_file_location("glow_helper", SOURCE)
glow = importlib.util.module_from_spec(_spec)
sys.modules["glow_helper"] = glow
_spec.loader.exec_module(glow)
logging.getLogger("glow").setLevel(logging.WARNING)
