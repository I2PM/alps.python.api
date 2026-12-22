"""The conformance suite (alps.conformance): every model reads, validates, snapshots and simulates exactly as the
reference says, and every editing scenario writes exactly the expected statements.

The suite is found through the environment variable ALPS_CONFORMANCE, else next to this project
(../alps.conformance); without it these tests are skipped.
"""

from __future__ import annotations

import os
from pathlib import Path

import pytest
from conformance import canonical, merge_files, model_files, run_scenario
from rdflib import Graph
from rdflib.compare import graph_diff, isomorphic, to_isomorphic

from alps_api import Links, RdfFormat

_candidates = [os.environ.get("ALPS_CONFORMANCE", ""), str(Path(__file__).resolve().parents[2] / "alps.conformance")]
SUITE = next((Path(c) for c in _candidates if c and (Path(c) / "FORMAT.md").is_file()), None)
pytestmark = pytest.mark.skipif(SUITE is None, reason="conformance suite not found (set ALPS_CONFORMANCE)")

MODELS = sorted(p.relative_to(SUITE / "models").as_posix() for p in (SUITE / "models").rglob("*") if p.is_file()) \
    if SUITE else []
SCENARIOS = sorted(p.stem for p in (SUITE / "scenarios").glob("*.json")) if SUITE else []
MERGES = sorted(p.name for p in (SUITE / "merges").iterdir() if p.is_dir()) if SUITE and (SUITE / "merges").is_dir() \
    else []


@pytest.mark.parametrize("model", MODELS)
def test_model(model: str) -> None:
    expected_dir = SUITE / "expected" / model
    expected = {p.relative_to(expected_dir).as_posix(): p.read_text(encoding="utf-8")
                for p in expected_dir.rglob("*") if p.is_file()}
    actual = model_files(SUITE / "models" / model)
    assert sorted(actual) == sorted(expected), "the same files"
    for name, text in expected.items():
        if name == "canonical.ttl":
            continue
        assert actual[name] == text, f"{model}: {name}"
    if "canonical.ttl" in expected:
        written = actual["canonical.ttl"].encode("utf-8")
        assert written == _canonical_bytes(expected_dir / "canonical.ttl"), f"{model}: canonical.ttl"


@pytest.mark.parametrize("scenario", SCENARIOS)
def test_scenario(scenario: str) -> None:
    doc = run_scenario(SUITE, SUITE / "scenarios" / f"{scenario}.json")
    for links, suffix in ((Links.AS_STATED, "as-stated"), (Links.BOTH_DIRECTIONS, "both-directions")):
        expected = Graph().parse(SUITE / "expected" / "scenarios" / f"{scenario}.{suffix}.nt", format="nt")
        actual = Graph().parse(data=doc.serialize(RdfFormat.N_TRIPLES, links=links), format="nt")
        if not isomorphic(actual, expected):
            _, only_here, only_expected = graph_diff(to_isomorphic(actual), to_isomorphic(expected))
            lines = [f"not expected: {t}" for t in sorted(only_here)] + [f"missing: {t}" for t in sorted(only_expected)]
            pytest.fail(f"{scenario}.{suffix}:\n" + "\n".join(lines[:30]))
    expected_canonical = _canonical_bytes(SUITE / "expected" / "scenarios" / f"{scenario}.canonical.ttl")
    assert canonical(doc).encode("utf-8") == expected_canonical, f"{scenario}.canonical.ttl"


@pytest.mark.parametrize("case", MERGES)
def test_merge(case: str) -> None:
    expected_dir = SUITE / "expected" / "merges" / case
    actual = merge_files(SUITE / "merges" / case)
    expected_names = sorted(p.name for p in expected_dir.iterdir() if p.is_file())
    assert sorted(actual) == expected_names, "the same files"
    assert actual["conflicts.txt"] == (expected_dir / "conflicts.txt").read_text(encoding="utf-8"), \
        f"{case}: conflicts.txt"
    if "merged.ttl" in actual:
        assert actual["merged.ttl"].encode("utf-8") == _canonical_bytes(expected_dir / "merged.ttl"), \
            f"{case}: merged.ttl"


def _canonical_bytes(path: Path) -> bytes:
    """An expected canonical form, byte for byte; only line ends are normalized, for a checkout with CRLF (the
    form itself has no carriage return: one in a literal is written \\r)."""
    return path.read_bytes().replace(b"\r\n", b"\n")
