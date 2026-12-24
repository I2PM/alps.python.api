"""Typed editing. That editing writes exactly the statements alps.java.api writes is checked by the conformance
suite's scenarios (test_conformance.py); scenarios/build-order-process.json is the same script as created()."""

from __future__ import annotations

from datetime import timedelta
from pathlib import Path

import pytest

from alps_api import (
    BehaviorKind,
    LayerKind,
    PassDocument,
    State,
    StateKind,
    Subject,
    SubjectBehavior,
    SubjectKind,
    TransitionKind,
)
from alps_api.elements import iso_duration


def created() -> PassDocument:
    doc = PassDocument.create("http://example.org/edit")
    model = doc.create_process_model("Model")
    layer = model.create_layer("Base", LayerKind.BASE)
    layer.priority = 1
    model.create_layer("Extension", LayerKind.EXTENSION)
    customer = layer.create_subject("Customer")
    shop = layer.create_subject("Shop")
    bank = layer.create_subject("Bank", SubjectKind.INTERFACE)
    customer.is_start_subject = True
    customer.maximum_instances = 2
    order = layer.create_message_specification("Order")
    invoice = layer.create_message_specification("Invoice")

    cb = customer.create_base_behavior("SBD_Customer")
    send = cb.create_state("SendOrder", StateKind.SEND)
    wait = cb.create_state("WaitInvoice", StateKind.RECEIVE)
    done = cb.create_state("Done", StateKind.DO)
    done.is_end_state = True
    cb.create_transition("T1", send, wait).set_message(shop, order)
    t2 = cb.create_transition("T2", wait, done)
    t2.priority = 2
    t2.set_message(shop, invoice)
    cb.create_transition("T3", wait, done, TransitionKind.TIME).set_timeout(timedelta(hours=2, minutes=30))

    sb = shop.create_base_behavior("SBD_Shop")
    sb.priority = 2
    receive = sb.create_state("Receive", StateKind.RECEIVE)
    answer = sb.create_state("Answer", StateKind.SEND)
    end = sb.create_state("End", StateKind.DO)
    end.is_end_state = True
    sb.create_transition("S1", receive, answer).set_message(customer, order)
    sb.create_transition("S2", answer, end).set_message(customer, invoice)

    customer.create_behavior("Guard_Customer", BehaviorKind.GUARD)
    answer.is_initial_state = True
    receive.is_initial_state = True
    bank.referenced_subject = shop
    extra = layer.create_message_exchange("Extra", customer, bank, order)
    extra.receiver = shop

    temp = cb.create_state("Temp", StateKind.DO)
    cb.create_transition("T4", done, temp)
    temp.delete()
    layer.create_message_specification("Unused").delete()
    done.is_end_state = False
    done.is_end_state = True
    t2.target = done
    return doc


def test_the_created_model_reads_back() -> None:
    doc = created()
    model = doc.process_models[0]
    customer = doc.element_by_id("Customer")
    assert model.start_subjects == [customer]
    cb = customer.base_behavior
    assert cb.initial_state.id == "SendOrder"
    assert [s.id for s in cb.end_states] == ["Done"]
    t1 = doc.element_by_id("T1")
    assert t1.kind is TransitionKind.SEND and t1.partner.id == "Shop" and t1.message_type.id == "Order"
    assert doc.element_by_id("T3").timeout == "PT2H30M"
    assert doc.element_by_id("Temp") is None and doc.element_by_id("T4") is None
    assert doc.validate().conforms


def test_new_layers_and_behaviors_get_priorities() -> None:
    # As the PASS tools write it: layers numbered in creation order, behaviors 1
    doc = PassDocument.create("http://example.org/edit")
    model = doc.create_process_model("Model")
    layer = model.create_layer("Base", LayerKind.BASE)
    assert layer.priority == 1
    assert model.create_layer("Extension", LayerKind.EXTENSION).priority == 2
    layer.priority = 7
    assert model.create_layer("Third").priority == 8
    customer = layer.create_subject("Customer")
    sbd = customer.create_base_behavior("SBD_Customer")
    assert sbd.priority == 1
    assert customer.create_behavior("Guard", BehaviorKind.GUARD).priority == 1
    sbd.priority = 3
    assert sbd.priority == 3
    a = sbd.create_state("A", StateKind.DO)
    b = sbd.create_state("B", StateKind.DO)
    sent = sbd.create_transition("T", a, b)
    sent.priority = 2
    assert sent.priority == 2
    report = doc.validate()
    assert not report.of_rule("behavior-priority")
    assert not report.of_rule("layer-priority")


def test_element_by_id_with_kind() -> None:
    doc = created()
    customer = doc.element_by_id("Customer")
    sbd = doc.element_by_id("SBD_Customer")
    assert doc.element_by_id("Customer", Subject) is customer
    assert doc.element_by_id("SBD_Customer", SubjectBehavior) is sbd
    assert doc.element_by_id("Customer", State) is None, "not of that kind"
    assert doc.element_by_id("Nobody", Subject) is None
    # Several elements with one ID: of those of the kind, the one with the smallest IRI
    dup = sbd.create_state("Dup", StateKind.DO)
    dup.id = "Customer"
    assert doc.element_by_id("Customer", Subject) is customer
    assert doc.element_by_id("Customer", State) is dup


def test_rejected_edits_change_nothing() -> None:
    doc = created()
    before = len(doc.raw_graph)
    t3 = doc.element_by_id("T3")
    with pytest.raises(ValueError):
        t3.set_message(doc.element_by_id("Shop"), doc.element_by_id("Order"))
    with pytest.raises(ValueError):
        doc.element_by_id("Customer").create_base_behavior("Second")
    with pytest.raises(ValueError):
        doc.element_by_id("SBD_Customer").create_state("X", StateKind.OTHER)
    other = PassDocument.create("http://example.org/other").create_process_model("M").create_subject("S")
    with pytest.raises(ValueError):
        doc.element_by_id("T1").set_message(other, doc.element_by_id("Order"))
    assert len(doc.raw_graph) == before


@pytest.mark.parametrize(("delta", "text"), [
    (timedelta(hours=2, minutes=30), "PT2H30M"), (timedelta(days=2), "PT48H"), (timedelta(0), "PT0S"),
    (timedelta(seconds=1.5), "PT1.5S"), (timedelta(minutes=5, seconds=2), "PT5M2S")])
def test_durations_are_written_like_java(delta: timedelta, text: str) -> None:
    assert iso_duration(delta) == text


def test_typed_values_stay_as_given() -> None:
    model = PassDocument.create("http://example.org/m").create_process_model("M")
    for kind, value in (("integer", "007"), ("dayTimeDuration", "PT0H30M"), ("boolean", "1"), ("integer", "x")):
        model.set_value("http://example.org/p", value, "http://www.w3.org/2001/XMLSchema#" + kind)
        assert model.value("http://example.org/p") == value
