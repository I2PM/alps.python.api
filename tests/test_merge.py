"""The three-way merge (alps.conformance FORMAT.md, merges)."""

from __future__ import annotations

import pytest

from alps_api import (
    Links,
    PassDocument,
    PassElement,
    PassMerge,
    RdfFormat,
    State,
    StateKind,
    Subject,
    SubjectBehavior,
    Transition,
)

M = "http://example.org/merge#"
SP = "http://www.i2pm.net/standard-pass-ont#"


def base_text() -> str:
    """A customer who sends an order and is done."""
    doc = PassDocument.create("http://example.org/merge")
    layer = doc.create_process_model("Model").create_layer("Layer")
    customer = layer.create_subject("Customer")
    customer.set_label("Customer", "en")
    shop = layer.create_subject("Shop")
    order = layer.create_message_specification("Order")
    sbd = customer.create_base_behavior("SBD")
    send = sbd.create_state("Send", StateKind.SEND)
    done = sbd.create_state("Done", StateKind.DO)
    done.is_end_state = True
    sbd.create_transition("T", send, done).set_message(shop, order)
    return canonical(doc)


def copy() -> PassDocument:
    return PassDocument.loads(BASE, RdfFormat.TURTLE, "http://example.org/merge")


def canonical(doc: PassDocument) -> str:
    return doc.serialize(RdfFormat.CANONICAL_TURTLE).decode("utf-8")


BASE = base_text()


def get(doc: PassDocument, element_id: str, kind: type[PassElement]):
    element = doc.element_by_id(element_id, kind)
    assert element is not None, element_id
    return element


def texts(result: PassMerge.Result) -> list[str]:
    return [c.text for c in result.conflicts]


def test_independent_changes_merge_cleanly() -> None:
    ours = copy()
    get(ours, "Customer", Subject).set_label("Client", "en")
    theirs = copy()
    sbd = get(theirs, "SBD", SubjectBehavior)
    check = sbd.create_state("Check", StateKind.DO)
    t = get(theirs, "T", Transition)
    done = t.target
    t.target = check
    sbd.create_transition("T2", check, done)

    r = PassMerge.three_way(copy(), ours, theirs)
    assert r.clean, texts(r)
    assert get(r.merged, "Customer", Subject).label == "Client"
    assert get(r.merged, "T", Transition).target.id == "Check"
    assert r.merged.validate().conforms
    # Merging is symmetric in its result
    assert canonical(PassMerge.three_way(copy(), theirs, ours).merged) == canonical(r.merged)


def test_both_changing_one_value_conflicts() -> None:
    ours = copy()
    get(ours, "Customer", Subject).set_label("Client", "en")
    theirs = copy()
    get(theirs, "Customer", Subject).set_label("Buyer", "en")
    get(theirs, "Customer", Subject).set_label("Kunde", "de")  # a different key: no conflict

    r = PassMerge.three_way(copy(), ours, theirs)
    assert texts(r) == [f"VALUE <{M}Customer> <{SP}hasModelComponentLabel> @en"
                        ' | base: "Customer"@en | ours: "Client"@en | theirs: "Buyer"@en']
    assert r.conflicts[0].kind is PassMerge.Kind.VALUE
    assert get(r.merged, "Customer", Subject).labels == {"de": "Kunde", "en": "Buyer"}, \
        "both values are kept; of two English labels, labels shows the smaller"


def test_both_retargeting_a_transition_conflicts() -> None:
    ours = copy()
    get(ours, "T", Transition).target = get(ours, "SBD", SubjectBehavior).create_state("A", StateKind.DO)
    theirs = copy()
    get(theirs, "T", Transition).target = get(theirs, "SBD", SubjectBehavior).create_state("B", StateKind.DO)

    conflicts = texts(PassMerge.three_way(copy(), ours, theirs))
    assert (f"VALUE <{M}T> <{SP}hasTargetState> | base: <{M}Done> | ours: <{M}A> | theirs: <{M}B>"
            in conflicts), conflicts


def test_deleting_what_the_other_side_changed_conflicts() -> None:
    ours = copy()
    get(ours, "Done", State).delete()
    theirs = copy()
    get(theirs, "Done", State).set_label("Finished", "en")

    conflicts = texts(PassMerge.three_way(copy(), ours, theirs))
    assert f"DELETED <{M}Done> | deleted in ours, changed in theirs" in conflicts, conflicts
    # The other way round
    reverse = texts(PassMerge.three_way(copy(), theirs, ours))
    assert f"DELETED <{M}Done> | deleted in theirs, changed in ours" in reverse, reverse


def test_new_validation_errors_conflict() -> None:
    # Both retarget T: the merged transition has two targets, which neither side had
    ours = copy()
    get(ours, "T", Transition).target = get(ours, "SBD", SubjectBehavior).create_state("A", StateKind.DO)
    theirs = copy()
    get(theirs, "T", Transition).target = get(theirs, "SBD", SubjectBehavior).create_state("B", StateKind.DO)
    assert ours.validate().conforms
    assert theirs.validate().conforms

    r = PassMerge.three_way(copy(), ours, theirs)
    invalid = [c.text for c in r.conflicts if c.kind is PassMerge.Kind.INVALID]
    assert invalid, texts(r)
    for line in invalid:
        assert line.startswith("INVALID ") and " | " in line, line
    assert len(invalid) == len(r.merged.validate().errors), "every error of the merge is new here"


def test_the_direction_of_a_link_does_not_matter() -> None:
    # ours is the same model written with links as stated: no change, so theirs' edit is the result
    as_stated = copy().serialize(RdfFormat.N_TRIPLES, links=Links.AS_STATED)
    ours = PassDocument.loads(as_stated, RdfFormat.N_TRIPLES, "http://example.org/merge")
    theirs = copy()
    get(theirs, "Shop", Subject).set_label("Shop", "en")
    r = PassMerge.three_way(copy(), ours, theirs)
    assert r.clean, texts(r)
    assert canonical(r.merged) == canonical(theirs)


def test_added_on_both_sides_from_nothing() -> None:
    empty = PassDocument.create("http://example.org/merge")
    r = PassMerge.three_way(empty, copy(), copy())
    assert r.clean, texts(r)
    assert canonical(r.merged) == BASE


def test_refused_documents_cannot_be_merged() -> None:
    refused = PassDocument.loads("""
_:x a <http://www.w3.org/2002/07/owl#Restriction> .
<http://example.org/A> <http://www.w3.org/2000/01/rdf-schema#subClassOf> _:x .
<http://example.org/B> <http://www.w3.org/2000/01/rdf-schema#subClassOf> _:x .
""", RdfFormat.TURTLE, "http://example.org/")
    with pytest.raises(ValueError, match="Cannot write canonical Turtle"):
        PassMerge.three_way(copy(), refused, copy())
