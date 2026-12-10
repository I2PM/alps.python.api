"""Editing keeps the inferences up to date incrementally: they must equal a full recomputation, and stay fast."""

import time

from alps_api import LayerKind, PassDocument, StateKind
from alps_api import _inference


def test_incremental_inferences_equal_a_full_recomputation_and_editing_stays_fast():
    doc = PassDocument.create("http://example.org/incremental")
    layer = doc.create_process_model("M").create_layer("L", LayerKind.BASE)
    shop = layer.create_subject("Shop")
    clerk = layer.create_subject("Clerk")
    order = layer.create_message_specification("Order")
    sbd = shop.create_base_behavior("SBD")
    started = time.time()
    prev = None
    for i in range(500):
        s = sbd.create_state(f"S{i}", StateKind.SEND if i % 3 == 0 else StateKind.DO)
        if prev is not None:
            t = sbd.create_transition(f"T{i}", prev, s)
            if prev.kind is StateKind.SEND:
                t.set_message(clerk, order)
        prev = s
        sbd.states  # read between edits, as building code does
    prev.is_end_state = True
    # removals, each checked against a full recomputation below
    states = sbd.states
    for t in sbd.transitions[:50]:
        t.target = states[0]  # re-linking: a removal and an addition
    states[2].is_initial_state = True  # the old initial state loses its type, but stays a state
    for i in range(3, 200, 3):
        states[i].delete()  # cascading deletes
    prev.is_end_state = False
    sbd.create_state("After", StateKind.DO)
    assert states[0].has_type("http://www.i2pm.net/standard-pass-ont#State")
    assert time.time() - started < 20
    fresh = _inference.materialize(doc.raw_graph, doc._current_hierarchy())
    assert set(doc.graph) == set(fresh)
