import shutil
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))


@pytest.fixture
def demo(tmp_path, monkeypatch):
    """A scratch copy of the drone demo, in its own working directory."""
    monkeypatch.chdir(tmp_path)
    return Path(shutil.copy(ROOT / "drone_demo.json", tmp_path / "demo.json"))
