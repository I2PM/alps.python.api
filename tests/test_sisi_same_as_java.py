"""SiSi gives the Java port's results on the test models: tests/expected/sisi/<model>/ holds the tables the Java
port wrote (java -jar alps-sisi-0.1.0-cli.jar <model> --csv <folder>); this test needs no Java."""

from __future__ import annotations

import pytest
from conftest import DATA, EXPECTED

from alps_api import PassDocument
from alps_api.sisi import reports, run

MODELS = sorted(p.name for p in (EXPECTED / "sisi").iterdir())


@pytest.mark.parametrize("name", MODELS)
def test_simulates_like_java(name: str) -> None:
    folder = EXPECTED / "sisi" / name
    models = PassDocument.load(DATA / name).process_models
    assert len(models) == 1
    result = run(models[0])
    for table, text in (("subjects.csv", reports.subjects_csv(result)),
                        ("end-states.csv", reports.end_states_csv(result)),
                        ("findings.csv", reports.findings_csv(result))):
        expected = (folder / table).read_text(encoding="utf-8").replace("\r\n", "\n")
        assert text == expected, table
