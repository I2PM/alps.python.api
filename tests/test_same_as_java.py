"""The test models read exactly as alps.java.api reads them.

tests/expected/ holds the summaries the Java library gives for the models in tests/data (written by
``tools/compare_with_java.py --write-expected``); this test needs no Java.
"""

from __future__ import annotations

import pytest
from conftest import DATA, EXPECTED
from model_summary import summarize

from alps_api import PassDocument

MODELS = sorted(p.name for p in DATA.iterdir() if p.is_file())


@pytest.mark.parametrize("name", MODELS)
def test_reads_like_java(name: str) -> None:
    expected = (EXPECTED / f"{name}.txt").read_text(encoding="utf-8")
    assert summarize(PassDocument.load(DATA / name)) == expected
