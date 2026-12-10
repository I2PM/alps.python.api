"""The model check: SiSi with the Model Check button's settings, findings by section, optional validation (ported
from the Java port's ModelCheckTest)."""

from __future__ import annotations

import json

import pytest
from conftest import DATA

from alps_api import PassDocument, StateKind
from alps_api.sisi import ModelCheckOptions, Section, SiSiSettings, model_check, reports
from alps_api.sisi import _model_check
from alps_api.sisi import run as sisi_run


def example5() -> PassDocument:
    return PassDocument.load(DATA / "Example5.owl")


def test_findings_are_sorted_into_the_sections_of_the_add_in() -> None:
    model = example5().process_models[0]
    check = model_check(model)
    assert check.depth == 2
    assert check.simulated
    assert check.validation is None
    # Example5: two SID messages the behavior never uses (construction), a response that never comes
    # (additional), the end-state chances adding up to 87.5% (runtime chance)
    assert len(check.construction_problems) == 3, str(check)
    assert len(check.additional_problems) == 1, str(check)
    assert len(check.runtime_chance_problems) == 1, str(check)
    assert len(check.findings) == (len(check.construction_problems) + len(check.additional_problems)
                                   + len(check.runtime_chance_problems))
    assert check.advice.startswith("Fix the construction problems first")
    assert not check.is_clean
    text = str(check)
    assert "#### Construction Problems (3)" in text and "Advice: " in text, text


def test_the_json_is_valid_and_carries_counts_and_findings() -> None:
    check = model_check(example5().process_models[0])
    parsed = json.loads(check.to_json())
    assert parsed["depth"] == 2
    assert parsed["validation"] is None
    assert parsed["counts"]["construction"] == 3
    assert len(parsed["findings"]) == len(check.findings)
    assert parsed["findings"][0]["section"] == "CONSTRUCTION"
    assert _model_check._string('a"b\\c\n\u0001') == '"a\\"b\\\\c\\n\\u0001"'
    # the other escapes of JSON.stringify; everything else (also non-ASCII) as it is
    assert _model_check._string("\b\f\r\t\u001fä€\U0001F600/") == '"\\b\\f\\r\\t\\u001fä€\U0001F600/"'


def test_with_validation_an_unchanged_document_is_not_validated_twice() -> None:
    doc = example5()
    model = doc.process_models[0]
    options = ModelCheckOptions().with_validation()
    first = model_check(model, options)
    assert first.validation is not None
    assert not first.validation_reused
    second = model_check(model, options)
    assert second.validation_reused, "the document has not changed"
    assert first.validation is second.validation
    model.set_label("changed", "")
    assert not model_check(model, options).validation_reused, "changed documents are validated again"
    assert json.loads(second.to_json())["validation"]["reused"] is True


def test_validation_errors_stop_sisi_unless_asked_otherwise() -> None:
    doc = example5()
    model = doc.process_models[0]
    # a send state that is also an end state: types the ontology declares disjoint, a validation error
    behavior = model.layers[0].subjects[0].base_behavior
    assert behavior is not None
    behavior.create_state("SendAndEnd", StateKind.SEND).is_end_state = True
    stopped = model_check(model, ModelCheckOptions().with_validation())
    assert stopped.validation is not None and not stopped.validation.conforms, str(stopped)
    assert not stopped.simulated
    assert not stopped.findings
    assert "SiSi did not run" in stopped.advice
    assert "#### SiSi did not run" in str(stopped)
    forced = model_check(model, ModelCheckOptions().with_validation().simulating_despite_validation_errors())
    assert forced.simulated
    assert forced.validation_reused
    assert forced.advice.startswith("The ontology validation found")


def test_depth_is_one_to_five() -> None:
    with pytest.raises(ValueError):
        ModelCheckOptions().with_depth(0)
    with pytest.raises(ValueError):
        ModelCheckOptions().with_depth(6)
    assert ModelCheckOptions().with_depth(5).depth == 5


def test_a_snapshot_is_checked_by_sisi_only() -> None:
    model = example5().process_models[0]
    check = model_check(model.snapshot())
    assert [str(f) for f in check.findings] == [str(f) for f in model_check(model).findings]
    with pytest.raises(ValueError):
        model_check(model.snapshot(), ModelCheckOptions().with_validation())


def test_findings_have_sections_also_in_the_simulation_result() -> None:
    result = sisi_run(example5().process_models[0], SiSiSettings.model_check())
    assert [f.section for f in result.findings] == sorted((f.section for f in result.findings),
                                                          key=lambda s: s.value), "section by section"
    assert len(result.findings_of(Section.CONSTRUCTION)) == 3
    assert reports.findings_csv(result).startswith("section;severity;subject;element;message\nCONSTRUCTION;")
