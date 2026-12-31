"""The shared cases of the verification (alps.conformance/verification/cases): every report has exactly the findings
and the text of the Java module.

The suite is found as in test_conformance.py; without it, or without its cases, these tests are skipped.
"""

from __future__ import annotations

from pathlib import Path

import pytest
from test_conformance import SUITE

from alps_api import PassDocument, RdfFormat, verification
from alps_api.verification import FindingElement, Mode, VerificationReport

CASES = SUITE / "verification" / "cases" if SUITE else Path()
NAMES = sorted(p.parent.relative_to(CASES).as_posix() for p in CASES.rglob("case.txt")) if SUITE else []


@pytest.mark.skipif(not NAMES, reason="verification cases not found (set ALPS_CONFORMANCE)")
def test_cases_present() -> None:
    assert len(NAMES) > 1000


@pytest.mark.parametrize("name", NAMES)
def test_case(name: str) -> None:
    folder = CASES / name
    reports = _verify(folder)
    assert "".join(map(_expected, reports)) == (folder / "expected.txt").read_text(encoding="utf-8")
    assert "".join(map(str, reports)) == (folder / "report.txt").read_text(encoding="utf-8")


def _verify(folder: Path) -> list[VerificationReport]:
    documents: dict[str, PassDocument] = {}
    specifications = []
    implementation = None
    mode = Mode.OPEN_WORLD
    without = []
    for line in (folder / "case.txt").read_text(encoding="utf-8").splitlines():
        what, _, rest = line.partition(" ")
        if what == "mode":
            mode = Mode[rest.upper().replace("-", "_")]
        elif what == "without-layer":
            without.append(rest)
        elif what in ("specification", "implementation"):
            file, iri = rest.split(" ")
            if file not in documents:
                documents[file] = PassDocument.loads((folder / file).read_text(encoding="utf-8"), RdfFormat.TURTLE,
                                                     "http://example.org/base")
            model = verification.choose(documents[file], iri)
            if what == "specification":
                specifications.append(model)
            else:
                implementation = model
        else:
            assert what == "test", line
    assert implementation is not None
    return verification.verify_all(specifications, implementation, mode, without)


def _expected(report: VerificationReport) -> str:
    def iri(e: FindingElement | None) -> str:
        return "-" if e is None else e.iri

    findings = sorted({f"finding {f.severity.text.replace(' ', '-')} {f.rule} {iri(f.in_specification)}"
                       f" {iri(f.in_implementation)}" for f in report.findings})
    return "\n".join([f"report {report.specification.iri} {report.implementation.iri}",
                      f"result {report.result.text.replace(' ', '-')}", *findings]) + "\n"
