"""Validation: findings and the options that switch it on and off.

That the findings equal the Java library's is checked by test_same_as_java (the summaries include them).
"""

from __future__ import annotations

from pathlib import Path

import pytest
from rdflib import Literal, URIRef

from alps_api import Check, PassDocument, Severity, StandardPass, State, ValidationOptions

NS = "http://example.org/alps-test/order-process#"


def broken(data: Path) -> PassDocument:
    """The order process with a transition whose source state was removed, and an unreachable dead end."""
    doc = PassDocument.load(data / "order-process.ttl")
    send = doc.element(NS + "C_SendOrder")
    assert isinstance(send, State)
    transition = send.outgoing_transitions[0]
    transition.remove_related(StandardPass.hasSourceState, send)
    return doc


def test_findings(data: Path) -> None:
    report = broken(data).validate()
    assert not report.conforms
    rules = report.count_by_rule()
    assert rules["transition-source"] == 1
    assert "state-dead-end" in rules
    first = report.issues[0]
    assert first.severity is Severity.ERROR, "errors come first"
    assert first.rule == "transition-source"
    assert first.check is Check.STRUCTURE
    assert first.message.startswith("Transition 'C_T1': A transition needs exactly one source state")


def test_a_correct_model_conforms(data: Path) -> None:
    report = PassDocument.load(data / "order-process.ttl").validate()
    assert report.conforms
    assert {i.severity for i in report} == {Severity.INFO}


def test_options_select_checks_rules_and_severities(data: Path) -> None:
    doc = broken(data)
    assert len(doc.validate(ValidationOptions.off())) == 0
    only_behavior = doc.validate(ValidationOptions().only(Check.BEHAVIOR))
    assert {i.check for i in only_behavior} == {Check.BEHAVIOR}
    without = doc.validate(ValidationOptions().disable("transition-source"))
    assert not without.of_rule("transition-source")
    errors_only = doc.validate(ValidationOptions(minimum_severity=Severity.ERROR))
    assert {i.severity for i in errors_only} == {Severity.ERROR}


def test_validate_on_load(data: Path) -> None:
    reports = []
    options = ValidationOptions(validate_on_load=True, on_report=reports.append)
    doc = PassDocument.load(data / "order-process.ttl", validation=options)
    assert len(reports) == 1 and reports[0].conforms
    assert doc.validation_options is options


def test_rejected_save_leaves_the_file_intact(data: Path, tmp_path: Path) -> None:
    doc = broken(data)
    out = tmp_path / "model.ttl"
    out.write_text("previous content", encoding="utf-8")
    doc.validation_options = ValidationOptions(reject_save_with_errors=True)
    assert doc.validation_options.validate_on_save, "implied"
    with pytest.raises(ValueError, match="error"):
        doc.save(out)
    assert out.read_text(encoding="utf-8") == "previous content"
    doc.validation_options = ValidationOptions()
    doc.save(out)
    assert out.read_text(encoding="utf-8") != "previous content"


def test_an_unchanged_document_reuses_its_validation(data: Path) -> None:
    doc = PassDocument.load(data / "order-process.ttl")
    customer = doc.element(NS + "Customer")
    assert customer is not None
    assert doc.current_validation is None, "never validated"
    first = doc.validate()
    assert doc.current_validation is first
    assert doc.validate() is first, "validating the unchanged document again gives the same report"
    assert doc.validate(ValidationOptions().without(Check.INTERACTION)) is not first, "other checks: validated anew"

    revision = doc.revision
    customer.set_label("Kunde", "de")
    assert doc.revision > revision, "a change through the API counts"
    assert doc.current_validation is None, "after a change the validation is no longer current"
    assert doc.validate() is not first

    doc.validate()
    raw = doc.raw_graph
    raw.add((URIRef("http://example.org/x"), URIRef("http://example.org/p"), Literal("direct")))
    assert doc.current_validation is None, "a change made directly in the raw graph counts too"
