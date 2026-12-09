"""Typed editing: the same scenario as tools/JavaEditScenario.java must give exactly the same statements.

tests/expected/edit-*.nt hold the Java library's results; regenerate them with

    java -cp alps-java-api-1.1.0-all.jar tools/JavaEditScenario.java tests/expected tests/data/order-process.ttl
"""

from __future__ import annotations

from datetime import timedelta
from pathlib import Path

import pytest
from conftest import EXPECTED
from rdflib import Graph
from rdflib.compare import graph_diff, isomorphic, to_isomorphic

from alps_api import (
    BehaviorKind,
    LayerKind,
    Links,
    PassDocument,
    StateKind,
    SubjectKind,
    TransitionKind,
)
from alps_api.elements import iso_duration


def created() -> PassDocument:
    doc = PassDocument.create("http://example.org/edit")
    model = doc.create_process_model("Model")
    layer = model.create_layer("Base", LayerKind.BASE)
    layer.priority = 1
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
    t2.set_message(shop, invoice)
    cb.create_transition("T3", wait, done, TransitionKind.TIME).set_timeout(timedelta(hours=2, minutes=30))

    sb = shop.create_base_behavior("SBD_Shop")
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


def assert_same_statements(doc: PassDocument, expected_file: Path) -> None:
    expected = Graph().parse(expected_file, format="nt")
    actual = Graph().parse(data=doc.serialize(__import__("alps_api").RdfFormat.N_TRIPLES, links=Links.AS_STATED),
                           format="nt")
    if not isomorphic(actual, expected):
        _both, only_python, only_java = graph_diff(to_isomorphic(actual), to_isomorphic(expected))
        lines = [f"python only: {t}" for t in sorted(only_python)] + [f"java only: {t}" for t in sorted(only_java)]
        pytest.fail("differs from Java:\n" + "\n".join(lines[:40]))


def test_creating_and_changing_writes_what_java_writes() -> None:
    assert_same_statements(created(), EXPECTED / "edit-created.nt")


def test_deleting_writes_what_java_writes(data: Path) -> None:
    doc = PassDocument.load(data / "order-process.ttl")
    shop = doc.element_by_id("Shop")
    assert shop is not None
    shop.delete()
    assert_same_statements(doc, EXPECTED / "edit-deleted.nt")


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
