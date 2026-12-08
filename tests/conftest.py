from __future__ import annotations

import sys
from pathlib import Path

import pytest

TESTS = Path(__file__).resolve().parent
sys.path.insert(0, str(TESTS))

DATA = TESTS / "data"
EXPECTED = TESTS / "expected"


@pytest.fixture
def data() -> Path:
    return DATA
