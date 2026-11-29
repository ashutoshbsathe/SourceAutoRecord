"""Pytest path setup so py/ packages import cleanly without PYTHONPATH."""

import sys
from pathlib import Path

_PY_DIR = str(Path(__file__).resolve().parents[1])
if _PY_DIR not in sys.path:
    sys.path.insert(0, _PY_DIR)
