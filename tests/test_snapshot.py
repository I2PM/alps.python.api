"""Snapshots. That they equal the Java library's is checked by test_same_as_java (the summaries include them)."""

from __future__ import annotations

from datetime import timedelta
from pathlib import Path

import pytest
from test_editing import created

from alps_api import (
    BehaviorKind,
    PassDocument,
    ProcessSnapshot,
    StandardPass,
    StateKind,
    StateSnapshot,
    SubjectKind,
    TransitionKind,
    TransitionSnapshot,
)

NS = "http://example.org/alps-test/order-process#"


def snapshot(data: Path) -> ProcessSnapshot:
    return PassDocument.load(data / "order-process.ttl").process_models[0].snapshot()


def test_objects_point_to_each_other(data: Path) -> None:
    snap = snapshot(data)
    customer = snap.subject("Customer")
    assert customer is not None and customer.kind is SubjectKind.FULLY_SPECIFIED
    assert snap.start_subjects == (customer,)
    state = customer.base_behavior.initial_state
    assert state.kind is StateKind.SEND and state.behavior.subject is customer
    send = state.outgoing_transitions[0]
    assert send.kind is TransitionKind.SEND
    assert send.partner is snap.subject("Shop"), "the same object, no lookup"
    assert send.message_type is snap.message_specification("OrderMessage")
    assert send.target.is_end_state


def test_matching_sends_and_receives(data: Path) -> None:
    snap = snapshot(data)
    send = snap.element(NS + "C_T1", TransitionSnapshot)
    receive = snap.element(NS + "S_T1", TransitionSnapshot)
    assert send is not None and receive is not None
    assert snap.matching_receives(send) == (receive,)
    assert snap.matching_sends(receive) == (send,)


def test_lookup_by_kind(data: Path) -> None:
    snap = snapshot(data)
    assert snap.element(NS + "C_SendOrder", StateSnapshot) is not None
    assert snap.element(NS + "C_SendOrder", TransitionSnapshot) is None
    assert snap.element("http://example.org/nothing") is None
    assert len(snap) == len(snap._by_iri)


def test_snapshots_are_immutable_and_do_not_follow_changes(data: Path) -> None:
    doc = PassDocument.load(data / "order-process.ttl")
    model = doc.process_models[0]
    snap = model.snapshot()
    customer = snap.subject("Customer")
    with pytest.raises(AttributeError):
        customer.kind = SubjectKind.INTERFACE  # type: ignore[misc]
    with pytest.raises(AttributeError):
        snap.subjects = ()  # type: ignore[misc]
    assert isinstance(customer.behaviors, tuple)

    doc.element_by_id("Shop").delete()
    assert snap.subject("Shop") is not None, "the snapshot keeps what it copied"
    assert model.snapshot().subject("Shop") is None


def test_values_and_timeouts() -> None:
    snap = created().process_models[0].snapshot()
    t3 = snap.element("http://example.org/edit#T3", TransitionSnapshot)
    assert t3.timeout == "PT2H30M"
    assert t3.timeout_duration == timedelta(hours=2, minutes=30)
    customer = snap.subject("Customer")
    assert customer.maximum_instances == 2
    assert customer.value("http://www.i2pm.net/standard-pass-ont#hasModelComponentID") == "Customer"
    assert snap.subject("Bank").referenced_subject is snap.subject("Shop")


def test_equal_by_kind_and_iri(data: Path) -> None:
    a, b = snapshot(data), snapshot(data)
    assert a.subject("Customer") == b.subject("Customer")
    assert len({a.subject("Customer"), b.subject("Customer")}) == 1
    assert repr(a.subject("Customer")) == "Subject Customer"


def test_labels_sorted_by_tag_independent_of_order() -> None:
    from alps_api import PassDocument, RdfFormat
    for order in ((0, 1, 2, 3), (3, 2, 1, 0)):
        labels = ['"b"@de', '"a"@de', '"z"@fr', '"y"@EN-gb']
        ttl = ("@prefix pass: <http://www.i2pm.net/standard-pass-ont#> .\n"
               "<http://e.org/x#S> a pass:FullySpecifiedSubject ; pass:hasModelComponentLabel "
               + " , ".join(labels[i] for i in order) + " .")
        doc = PassDocument.loads(ttl, RdfFormat.TURTLE, "http://e.org/x")
        s = doc.element("http://e.org/x#S")
        assert s.labels == {"de": "a", "en-GB": "y", "fr": "z"}
        assert list(s.labels) == ["de", "en-GB", "fr"]
        assert s.label == "y"


@pytest.mark.parametrize("name", ["A_Guard", "Z_Guard"])  # sorted before and after the shop
def test_behaviors_listed_twice_belong_to_the_extension(name: str) -> None:
    doc = created()
    model = doc.process_models[0]
    shop, customer, order = (doc.element_by_id(i) for i in ("Shop", "Customer", "Order"))
    guard = model.create_subject(name, SubjectKind.GUARD_EXTENSION)
    guard.extended_subject = shop
    behavior = guard.create_behavior("SBD_Guard", BehaviorKind.GUARD)
    shop.add_related(StandardPass.containsBehavior, behavior)
    assert behavior.subject == guard
    assert behavior in shop.behaviors

    end = behavior.create_state("GuardEnd", StateKind.DO)
    receive = behavior.create_transition("GuardReceive", behavior.create_state("GuardWait", StateKind.RECEIVE), end)
    exchanges = len(model.message_exchanges)
    receive.set_message(customer, order)
    assert len(model.message_exchanges) == exchanges  # the exchange with the shop serves the guard too

    snap = model.snapshot()
    (send,) = snap.matching_sends(snap.element(receive.iri))
    assert len(snap.matching_receives(send)) == 2
