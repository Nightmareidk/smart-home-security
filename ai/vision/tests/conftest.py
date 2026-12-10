import sys
from pathlib import Path

import pytest

VISION = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(VISION))
sys.path.append(str(VISION.parent / "face"))  # engine, matcher, store (as main.py does)


@pytest.fixture(autouse=True)
def private_data(tmp_path, monkeypatch):
    """Every test gets its own empty jarvis-data folder: no test can read or change the real one."""
    monkeypatch.setenv("HOME_JARVIS_DATA", str(tmp_path / "jarvis-data"))
    return tmp_path / "jarvis-data"
