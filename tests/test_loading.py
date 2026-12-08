"""Loading: formats, invalid IRIs, invalid literals, unreadable files."""

from __future__ import annotations

from pathlib import Path

import pytest

from alps_api import (
    Alps,
    InvalidIriError,
    IriHandling,
    LoadIssueKind,
    PassDocument,
    RdfFormat,
    StandardPass,
    Subject,
    UnreadableDocumentError,
)


def test_invalid_iris_are_repaired_and_reported(data: Path) -> None:
    seen = []
    doc = PassDocument.load(data / "invalid-iris.owl", on_issue=seen.append)
    issues = doc.load_issues
    assert issues == seen
    assert {i.kind for i in issues} == {LoadIssueKind.IRI_REPAIRED}
    first = issues[0]
    assert first.line == 11
    assert first.original == "http://example.org/models/SID 18#"
    assert first.replacement == "http://example.org/models/SID%2018#"
    assert first.occurrences == 2
    subject = doc.elements(Subject)[0]
    assert subject.iri == "http://example.org/models/SID%2018#%5BTest%5D_Subject"


def test_the_same_repair_in_json_ld(data: Path) -> None:
    xml = PassDocument.load(data / "invalid-iris.owl")
    json_ld = PassDocument.load(data / "invalid-iris.jsonld")
    assert [s.iri for s in json_ld.elements(Subject)] == [s.iri for s in xml.elements(Subject)]
    assert json_ld.elements(Subject)[0].label == "Subject [x]", "literal values are never changed"


def test_strict_mode_refuses_invalid_iris(data: Path) -> None:
    with pytest.raises(InvalidIriError) as refused:
        PassDocument.load(data / "invalid-iris.owl", iri_handling=IriHandling.STRICT)
    assert {i.kind for i in refused.value.issues} == {LoadIssueKind.IRI_INVALID}
    assert "SID 18" in str(refused.value)


def test_invalid_literals_are_kept_and_reported(data: Path) -> None:
    doc = PassDocument.load(data / "invalid-literals.ttl")
    messages = [i.message for i in doc.load_issues]
    assert messages[0] == ('line 14: invalid value "P1DT" for xsd:dayTimeDuration in hasSimpleSimDurationMeanValue'
                           ' of <http://example.org/alps-test/literals#S1> (2 occurrences)')
    assert len(messages) == 3
    s1 = doc.element("http://example.org/alps-test/literals#S1")
    assert s1 is not None
    assert s1.value(Alps.hasSimpleSimDurationMeanValue) == "P1DT", "not normalized to P1D"
    assert s1.maximum_instances is None, "'many' is no number"


def test_format_by_content_not_by_name(data: Path, tmp_path: Path) -> None:
    # Protégé writes JSON-LD into .owl files
    renamed = tmp_path / "saved by protege.owl"
    renamed.write_bytes((data / "invalid-iris.jsonld").read_bytes())
    assert len(PassDocument.load(renamed).elements(Subject)) == 1


def test_unreadable_files(tmp_path: Path) -> None:
    not_rdf = tmp_path / "page.xml"
    not_rdf.write_text('<?xml version="1.0"?><xml><file href="a.htm"/></xml>', encoding="utf-8")
    with pytest.raises(UnreadableDocumentError):
        PassDocument.load(not_rdf)
    broken = tmp_path / "broken.owl"
    broken.write_text('<rdf:RDF xmlns:rdf="http://www.w3.org/1999/02/22-rdf-syntax-ns#">&</rdf:RDF>',
                      encoding="utf-8")
    with pytest.raises(UnreadableDocumentError):
        PassDocument.load(broken)


def test_loads_from_a_string() -> None:
    ttl = f"""
        @prefix pass: <{StandardPass.NS}> .
        <http://example.org/m#M> a pass:PASSProcessModel ; pass:contains <http://example.org/m#S> .
        <http://example.org/m#S> a pass:FullySpecifiedSubject ; pass:hasModelComponentID "S" .
    """
    doc = PassDocument.loads(ttl, RdfFormat.TURTLE, "http://example.org/m")
    assert [s.id for s in doc.process_models[0].subjects] == ["S"]
    assert doc.element_by_id("S") == doc.elements(Subject)[0]
