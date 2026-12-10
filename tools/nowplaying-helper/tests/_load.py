"""Loads nowplaying_helper.py from the folder above (the file as it is in the repository)."""

import importlib.util
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
SOURCE = HERE.parent / "nowplaying_helper.py"

_spec = importlib.util.spec_from_file_location("nowplaying_helper", SOURCE)
nph = importlib.util.module_from_spec(_spec)
sys.modules["nowplaying_helper"] = nph
_spec.loader.exec_module(nph)
