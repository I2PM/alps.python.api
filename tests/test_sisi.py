"""SiSi, ported with the Java port's tests and their hand-worked values.

With ALPS_SISI_DUMP=<folder>, each test also saves the model it simulates there, so the Java port can be run on
exactly the same models (tools/compare_sisi_with_java.py <folder>).
"""

from __future__ import annotations

import math
import os
import sys
from datetime import timedelta
from pathlib import Path

import pytest
from conftest import DATA
from rdflib import RDFS, Literal, URIRef

from alps_api import (
    BehaviorKind,
    LayerKind,
    Links,
    PassDocument,
    ProcessModel,
    StandardPass,
    StateKind,
    SubjectKind,
    TransitionKind,
)
from alps_api.elements import iso_duration
from alps_api.sisi import Severity, SiSiSettings, SimulationResult, reports
from alps_api.sisi import _data as data
from alps_api.sisi import run as sisi_run
from alps_api.sisi._engine import normal_upper_tail_chance

DAY_TIME = "http://www.w3.org/2001/XMLSchema#dayTimeDuration"
DOUBLE = "http://www.w3.org/2001/XMLSchema#double"
EPS = 1e-6


def run(model: ProcessModel, settings: SiSiSettings | None = None) -> SimulationResult:
    dump = os.environ.get("ALPS_SISI_DUMP")
    if dump:
        name = os.environ.get("PYTEST_CURRENT_TEST", "model").split("::")[-1].split(" ")[0]
        Path(dump).mkdir(parents=True, exist_ok=True)
        model.document.save(Path(dump) / f"{name}.ttl", links=Links.AS_STATED)
    return sisi_run(model, settings)


def hours(t) -> float:
    return t.mean_nanos / 3_600_000_000_000 if hasattr(t, "mean_nanos") else t / 3_600_000_000_000


def h(nanos: int) -> float:
    return nanos / 3_600_000_000_000


def has(result: SimulationResult, text: str) -> bool:
    return any(text in f.message for f in result.findings)


def state(b, element_id: str, kind: StateKind, mean: timedelta | None):
    s = b.create_state(element_id, kind)
    if mean is not None:
        s.set_value(data.DURATION_MEAN, iso_duration(mean), DAY_TIME)
    return s


def chance(t, value: float) -> None:
    t.set_value(data.CHOICE_CHANCE, repr(value), DOUBLE)


# ====================================================================== one subject

@pytest.fixture
def clerk():
    doc = PassDocument.create("http://example.org/sisi-test")
    model = doc.create_process_model("Model")
    layer = model.create_layer("Layer", LayerKind.BASE)
    subject = layer.create_subject("Clerk")
    return model, layer, subject.create_base_behavior("SBD_Clerk")


def test_a_sequence_adds_up(clerk) -> None:
    model, _, sbd = clerk
    a = state(sbd, "A", StateKind.DO, timedelta(hours=1))
    b = state(sbd, "B", StateKind.DO, timedelta(hours=2))
    b.is_end_state = True
    sbd.create_transition("AB", a, b)
    r = run(model).subject("Clerk")
    assert r.simulated
    assert h(r.active_duration.mean_nanos) == pytest.approx(3, abs=EPS)
    assert h(r.active_duration.min_nanos) == pytest.approx(3, abs=EPS)
    assert h(r.active_duration.max_nanos) == pytest.approx(3, abs=EPS)
    assert r.active_duration.known
    assert r.end_state_chances["B"] == pytest.approx(1, abs=EPS)


def test_choices_are_weighted_by_their_chances(clerk) -> None:
    model, _, sbd = clerk
    a = state(sbd, "A", StateKind.DO, timedelta(hours=1))
    b = state(sbd, "B", StateKind.DO, timedelta(hours=2))
    c = state(sbd, "C", StateKind.DO, timedelta(hours=4))
    b.is_end_state = True
    c.is_end_state = True
    chance(sbd.create_transition("AB", a, b), 0.25)
    chance(sbd.create_transition("AC", a, c), 0.75)
    r = run(model).subject("Clerk")
    assert h(r.active_duration.mean_nanos) == pytest.approx(1 + 0.25 * 2 + 0.75 * 4, abs=EPS)
    assert h(r.active_duration.min_nanos) == pytest.approx(3, abs=EPS), "absolute min: the shortest path"
    assert h(r.active_duration.max_nanos) == pytest.approx(5, abs=EPS), "absolute max: the longest path"
    assert h(r.active_duration.standard_deviation_nanos) == pytest.approx(
        math.sqrt(0.25 * 4 + 0.75 * 16 - 3.5 * 3.5), abs=1e-4)
    assert r.end_state_chances["B"] == pytest.approx(0.25, abs=EPS)
    assert r.end_state_chances["C"] == pytest.approx(0.75, abs=EPS)
    weighted = run(model, SiSiSettings().with_absolute_min_max(False)).subject("Clerk")
    assert h(weighted.active_duration.min_nanos) == pytest.approx(1 + 0.25 * 2 + 0.75 * 4, abs=EPS)


def test_loops_are_cut_off_at_the_recursion_depth(clerk) -> None:
    model, _, sbd = clerk
    work = state(sbd, "Work", StateKind.DO, timedelta(hours=1))
    done = state(sbd, "Done", StateKind.DO, None)
    done.is_end_state = True
    chance(sbd.create_transition("Again", work, work), 0.5)
    chance(sbd.create_transition("Finish", work, done), 0.5)
    result = run(model)
    r = result.subject("Clerk")
    # Work occurs up to 3 times on a path: done after 1, 2 or 3 rounds; the 4th visit is cut off
    assert r.end_state_chances["Done"] == pytest.approx(0.5 + 0.25 + 0.125, abs=EPS)
    assert r.sum_of_end_state_chances == pytest.approx(0.875, abs=EPS)
    assert any(f.message.startswith("Note: Sum of chances") for f in result.findings), result.report()
    deeper = run(model, SiSiSettings().with_max_recursion_depth(6)).subject("Clerk")
    assert deeper.sum_of_end_state_chances > 0.98


def test_a_timeout_takes_the_chance_of_the_state_taking_longer(clerk) -> None:
    model, _, sbd = clerk
    a = sbd.create_state("A", StateKind.DO)
    a.set_value(data.DURATION_MEAN, "PT1H", DAY_TIME)
    a.set_value(data.DURATION_DEVIATION, "PT30M", DAY_TIME)
    ok = state(sbd, "Ok", StateKind.DO, None)
    late = state(sbd, "Late", StateKind.DO, None)
    ok.is_end_state = True
    late.is_end_state = True
    sbd.create_transition("Done", a, ok)
    sbd.create_transition("TooLong", a, late, TransitionKind.TIME).set_timeout(timedelta(hours=2))
    r = run(model).subject("Clerk")
    tail = normal_upper_tail_chance(2)  # the timeout is 2 sigmas above the mean
    assert tail == pytest.approx(0.02275, abs=1e-4)
    assert r.end_state_chances["Late"] == pytest.approx(tail, abs=1e-6)
    assert r.end_state_chances["Ok"] == pytest.approx(1 - tail, abs=1e-6)


def test_only_a_maximum_means_a_uniform_duration(clerk) -> None:
    model, _, sbd = clerk
    a = sbd.create_state("A", StateKind.DO)
    a.set_value(data.DURATION_MAX, "PT4H", DAY_TIME)
    a.is_end_state = True
    r = run(model).subject("Clerk")
    assert h(r.active_duration.mean_nanos) == pytest.approx(2, abs=EPS)
    assert h(r.active_duration.standard_deviation_nanos) == pytest.approx(4 / math.sqrt(12), abs=1e-4)
    assert h(r.active_duration.min_nanos) == pytest.approx(0, abs=EPS)
    assert h(r.active_duration.max_nanos) == pytest.approx(4, abs=EPS)


def test_messages_from_subjects_without_behavior_share_the_chance(clerk) -> None:
    model, layer, sbd = clerk
    a = layer.create_subject("A")
    b = layer.create_subject("B")
    m1 = layer.create_message_specification("M1")
    m2 = layer.create_message_specification("M2")
    wait = sbd.create_state("Wait", StateKind.DO)
    receive = sbd.create_state("Receive", StateKind.RECEIVE)
    x = state(sbd, "X", StateKind.DO, timedelta(hours=1))
    y = state(sbd, "Y", StateKind.DO, timedelta(hours=3))
    x.is_end_state = True
    y.is_end_state = True
    sbd.create_transition("ToReceive", wait, receive)
    sbd.create_transition("GotM1", receive, x).set_message(a, m1)
    sbd.create_transition("GotM2", receive, y).set_message(b, m2)
    r = run(model).subject("Clerk")
    assert r.end_state_chances["X"] == pytest.approx(0.5, abs=EPS)
    assert r.end_state_chances["Y"] == pytest.approx(0.5, abs=EPS)
    assert h(r.active_duration.mean_nanos) == pytest.approx(2, abs=EPS)
    assert not r.active_duration.known, "A and B have no behavior: their messages' times are unknown"


def test_costs_and_billed_time(clerk) -> None:
    model, _, sbd = clerk
    a = state(sbd, "A", StateKind.DO, timedelta(hours=2))
    a.set_value(data.COST_PER_EXECUTION, "50", DOUBLE)
    b = state(sbd, "B", StateKind.DO, timedelta(hours=1))
    b.set_value(data.COST_PER_EXECUTION, "10", DOUBLE)
    b.is_end_state = True
    sbd.create_transition("AB", a, b)
    r = run(model).subject("Clerk")
    assert r.costs.mean == pytest.approx(60, abs=EPS)
    assert h(r.billed_duration.mean_nanos) == pytest.approx(3, abs=EPS), "do states are billed"


def test_the_model_check_reports_broken_behaviors(clerk) -> None:
    model, _, sbd = clerk
    send = sbd.create_state("Send", StateKind.SEND)  # a send state without a send transition
    x = state(sbd, "X", StateKind.DO, None)
    unreachable = state(sbd, "Unreachable", StateKind.DO, None)
    x.is_end_state = True
    unreachable.is_end_state = True
    sbd.create_transition("Wrong", send, x, TransitionKind.DO)  # a do transition from a send state
    result = run(model)
    assert has(result, "send states must have at least one out-going send transition"), result.report()
    assert has(result, "has invalid outgoing Transition: Wrong"), result.report()
    assert has(result, "shape: Unreachable not in a valid path"), result.report()


def test_a_behavior_without_start_state_is_reported(clerk) -> None:
    model, _, _ = clerk
    result = run(model)
    assert has(result, "No Start State found in SBD of: Clerk"), result.report()
    assert not result.subject("Clerk").simulated


def test_too_many_paths_are_reported_instead_of_using_up_the_memory(clerk) -> None:
    model, _, sbd = clerk
    previous = state(sbd, "S0", StateKind.DO, None)
    for i in range(1, 41):
        following = state(sbd, f"S{i}", StateKind.DO, None)
        sbd.create_transition(f"T{i}a", previous, following)
        sbd.create_transition(f"T{i}b", previous, following)
        previous = following
    previous.is_end_state = True

    result = run(model, SiSiSettings().with_max_path_steps(20_000))  # the default takes Python half a minute
    assert not result.subject("Clerk").simulated
    assert has(result, "The behavior of Clerk is not simulated: the paths of the model have more than 20000 steps in"
                       " total"), result.report()
    assert not has(result, "not in a valid path"), result.report()


def test_the_limit_of_path_steps_can_be_changed(clerk) -> None:
    model, _, sbd = clerk
    a, b, c = (state(sbd, element_id, StateKind.DO, None) for element_id in "ABC")
    sbd.create_transition("AB", a, b)
    sbd.create_transition("BC", b, c)
    c.is_end_state = True
    assert SiSiSettings().max_path_steps == 200_000
    assert not run(model, SiSiSettings().with_max_path_steps(2)).subject("Clerk").simulated
    assert run(model, SiSiSettings().with_max_path_steps(3)).subject("Clerk").simulated


def test_a_path_may_have_500_steps(clerk) -> None:
    model, _, sbd = clerk
    previous = state(sbd, "S1", StateKind.DO, None)
    for i in range(2, 501):
        following = state(sbd, f"S{i}", StateKind.DO, None)
        sbd.create_transition(f"T{i}", previous, following)
        previous = following
    end = state(sbd, "End", StateKind.DO, None)
    end.is_end_state = previous.is_end_state = True
    limit = sys.getrecursionlimit()
    assert run(model).subject("Clerk").simulated
    assert sys.getrecursionlimit() == limit
    sbd.create_transition("T501", previous, end)
    assert has(run(model), "a path has more than 500 steps")


def test_durations_are_read_leniently() -> None:
    assert data.parse_days("PT5M2,4S") == pytest.approx(5.0 / (24 * 60) + 2.4 / (24 * 3600), abs=1e-12)
    assert data.parse_days("P1DT12H") == pytest.approx(1.5, abs=1e-12)
    assert data.parse_days("P0DT0H0M0S") == pytest.approx(0, abs=1e-12)
    assert data.parse_days("P1DT") is None
    assert data.parse_days("five minutes") is None


# ====================================================================== communication

@pytest.fixture
def shop_model():
    doc = PassDocument.create("http://example.org/sisi-communication")
    model = doc.create_process_model("Model")
    layer = model.create_layer("Layer", LayerKind.BASE)
    customer = layer.create_subject("Customer")
    shop = layer.create_subject("Shop")
    order = layer.create_message_specification("Order")
    answer = layer.create_message_specification("Answer")
    c = customer.create_base_behavior("SBD_Customer")
    s = shop.create_base_behavior("SBD_Shop")
    return model, layer, customer, shop, order, answer, c, s


def request_and_answer(customer, shop, order, answer, c, s) -> None:
    """Customer: send Order (1 h), wait for Answer, done. Shop: receive Order, process (2 h), send Answer (30 min)."""
    send_order = state(c, "SendOrder", StateKind.SEND, timedelta(hours=1))
    wait = state(c, "WaitForAnswer", StateKind.RECEIVE, None)
    done = state(c, "Done", StateKind.DO, None)
    done.is_end_state = True
    c.create_transition("OrderSent", send_order, wait).set_message(shop, order)
    c.create_transition("AnswerReceived", wait, done).set_message(shop, answer)
    receive = state(s, "ReceiveOrder", StateKind.RECEIVE, None)
    process = state(s, "Process", StateKind.DO, timedelta(hours=2))
    send_answer = state(s, "SendAnswer", StateKind.SEND, timedelta(minutes=30))
    end = state(s, "End", StateKind.DO, None)
    end.is_end_state = True
    s.create_transition("OrderReceived", receive, process).set_message(customer, order)
    s.create_transition("Processed", process, send_answer)
    s.create_transition("AnswerSent", send_answer, end).set_message(customer, answer)


def test_the_answer_takes_the_shops_response_time(shop_model) -> None:
    model, layer, customer, shop, order, answer, c, s = shop_model
    request_and_answer(customer, shop, order, answer, c, s)
    answer.set_value(data.TRANSMISSION_MEAN, "PT1H", DAY_TIME)
    result = run(model)
    cust, sh = result.subject("Customer"), result.subject("Shop")
    # the shop answers 2.5 h after receiving the order; the answer takes 1 h to arrive
    assert h(cust.waiting_duration.mean_nanos) == pytest.approx(3.5, abs=EPS), result.report()
    assert h(cust.active_duration.mean_nanos) == pytest.approx(1 + 3.5, abs=EPS), result.report()
    assert cust.active_duration.known, result.report()
    # the shop is activated by the customer's first send, after the customer's 1 h in SendOrder
    assert h(sh.waiting_until_activation.mean_nanos) == pytest.approx(1, abs=EPS), result.report()
    assert h(sh.active_duration.mean_nanos) == pytest.approx(2.5, abs=EPS), result.report()
    assert cust.end_state_chances["Done"] == pytest.approx(1, abs=EPS)


def test_a_receiving_start_state_that_is_also_an_end_state_gets_known_times(shop_model) -> None:
    model, layer, customer, shop, order, answer, c, s = shop_model
    send_order = state(c, "SendOrder", StateKind.SEND, timedelta(hours=1))
    wait = state(c, "WaitForAnswer", StateKind.RECEIVE, None)
    done = state(c, "Done", StateKind.DO, None)
    done.is_end_state = True
    c.create_transition("OrderSent", send_order, wait).set_message(shop, order)
    c.create_transition("AnswerReceived", wait, done).set_message(shop, answer)
    receive = state(s, "ReceiveOrder", StateKind.RECEIVE, None)
    receive.is_end_state = True  # the shop may stay waiting for the next order
    process = state(s, "Process", StateKind.DO, timedelta(hours=2))
    send_answer = state(s, "SendAnswer", StateKind.SEND, None)
    s.create_transition("OrderReceived", receive, process).set_message(customer, order)
    s.create_transition("Processed", process, send_answer)
    s.create_transition("AnswerSent", send_answer, receive).set_message(customer, answer)
    result = run(model)
    sh = result.subject("Shop")
    assert sh.waiting_until_activation.known, result.report()
    assert h(sh.waiting_until_activation.mean_nanos) == pytest.approx(1, abs=EPS), result.report()
    assert sh.active_duration.known, result.report()
    assert result.subject("Customer").active_duration.known, result.report()


def test_the_answers_chances_come_from_the_shops_choices(shop_model) -> None:
    model, layer, customer, shop, order, answer, c, s = shop_model
    reject = layer.create_message_specification("Reject")
    send_order = state(c, "SendOrder", StateKind.SEND, None)
    wait = state(c, "Wait", StateKind.RECEIVE, None)
    ok = state(c, "Ok", StateKind.DO, None)
    rejected = state(c, "Rejected", StateKind.DO, None)
    ok.is_end_state = True
    rejected.is_end_state = True
    c.create_transition("OrderSent", send_order, wait).set_message(shop, order)
    c.create_transition("GotAnswer", wait, ok).set_message(shop, answer)
    c.create_transition("GotReject", wait, rejected).set_message(shop, reject)
    receive = state(s, "ReceiveOrder", StateKind.RECEIVE, None)
    decide = state(s, "Decide", StateKind.DO, timedelta(hours=1))
    send_answer = state(s, "SendAnswer", StateKind.SEND, None)
    send_reject = state(s, "SendReject", StateKind.SEND, None)
    end1 = state(s, "End1", StateKind.DO, None)
    end2 = state(s, "End2", StateKind.DO, None)
    end1.is_end_state = True
    end2.is_end_state = True
    s.create_transition("OrderReceived", receive, decide).set_message(customer, order)
    yes = s.create_transition("Yes", decide, send_answer)
    no = s.create_transition("No", decide, send_reject)
    yes.set_value(data.CHOICE_CHANCE, "0.6", DOUBLE)
    no.set_value(data.CHOICE_CHANCE, "0.4", DOUBLE)
    s.create_transition("AnswerSent", send_answer, end1).set_message(customer, answer)
    s.create_transition("RejectSent", send_reject, end2).set_message(customer, reject)
    result = run(model)
    cust = result.subject("Customer")
    assert cust.end_state_chances["Ok"] == pytest.approx(0.6, abs=EPS), result.report()
    assert cust.end_state_chances["Rejected"] == pytest.approx(0.4, abs=EPS), result.report()
    assert h(cust.active_duration.mean_nanos) == pytest.approx(1, abs=EPS), "either answer comes after 1 h"


def test_interface_subjects_answer_as_their_response_definition_says(shop_model) -> None:
    model, layer, customer, shop, order, answer, c, s = shop_model
    external = layer.create_subject("External", SubjectKind.INTERFACE)
    request = layer.create_message_specification("Request")
    reply = layer.create_message_specification("Reply")
    external.set_value(data.INTERFACE_RESPONSES, """<responseObjects xmlns=""><responseObject>
  <inquierySubject>Customer</inquierySubject><inquieryMessage>Request</inquieryMessage>
  <responseMessage>Reply</responseMessage><responseTimeMean>0.1</responseTimeMean>
  <responseTimeDeviation>0</responseTimeDeviation><responseTimeMin></responseTimeMin>
  <responseTimeMax></responseTimeMax><responseChanceValue>1</responseChanceValue>
</responseObject></responseObjects>""")
    send = state(c, "SendRequest", StateKind.SEND, None)
    wait = state(c, "Wait", StateKind.RECEIVE, None)
    done = state(c, "Done", StateKind.DO, None)
    done.is_end_state = True
    c.create_transition("Sent", send, wait).set_message(external, request)
    c.create_transition("Replied", wait, done).set_message(external, reply)
    shop.delete()
    result = run(model)
    cust = result.subject("Customer")
    assert h(cust.waiting_duration.mean_nanos) == pytest.approx(0.1 * 24, abs=EPS), result.report()  # 0.1 day
    assert cust.active_duration.known


def test_messages_of_the_interaction_that_no_behavior_uses_are_reported(shop_model) -> None:
    model, layer, customer, shop, order, answer, c, s = shop_model
    request_and_answer(customer, shop, order, answer, c, s)
    unused = layer.create_message_specification("Complaint")
    layer.create_message_exchange("CustomerComplains", customer, shop, unused)
    result = run(model)
    messages = {f.message for f in result.findings}
    assert "The message > Complaint < is defined to be send in the SID but never send in SBD" in messages
    assert "The message > Complaint < is defined to be received in the SID but never received in SBD" in messages


# ====================================================================== choice segments, extensions, guards

@pytest.fixture
def alps_layer():
    doc = PassDocument.create("http://example.org/sisi-alps")
    model = doc.create_process_model("Model")
    return model, model.create_layer("Layer", LayerKind.BASE)


def choice_segment_model(layer):
    """A (1 h), then a choice segment whose two paths take 2 h and 3 h, then the end."""
    clerk = layer.create_subject("Clerk")
    b = clerk.create_base_behavior("SBD")
    a = state(b, "A", StateKind.DO, timedelta(hours=1))
    segment = state(b, "Segment", StateKind.CHOICE_SEGMENT, None)
    path1 = state(b, "Path1", StateKind.CHOICE_SEGMENT_PATH, None)
    path2 = state(b, "Path2", StateKind.CHOICE_SEGMENT_PATH, None)
    p1 = state(b, "P1", StateKind.DO, timedelta(hours=2))
    p2 = state(b, "P2", StateKind.DO, timedelta(hours=3))
    end = state(b, "End", StateKind.DO, None)
    end.is_end_state = True
    segment.add_related(StandardPass.contains, path1)
    segment.add_related(StandardPass.contains, path2)
    path1.add_related(StandardPass.contains, p1)
    path2.add_related(StandardPass.contains, p2)
    path1.add_related(StandardPass.hasInitialState, p1)
    path2.add_related(StandardPass.hasInitialState, p2)
    b.create_transition("ToSegment", a, segment)
    b.create_transition("P1Done", p1, path1)  # the end of a path: a transition to the path itself
    b.create_transition("P2Done", p2, path2)
    b.create_transition("AfterSegment", segment, end)
    return path2


def test_choice_segment_paths_run_one_after_the_other(alps_layer) -> None:
    model, layer = alps_layer
    choice_segment_model(layer)
    result = run(model)
    r = result.subject("Clerk")
    assert h(r.active_duration.mean_nanos) == pytest.approx(1 + 2 + 3, abs=EPS), result.report()
    assert r.end_state_chances["End"] == pytest.approx(1, abs=EPS), result.report()
    assert not result.findings_of(Severity.ERROR), result.report()


def test_an_optional_path_does_not_count_for_the_minimum(alps_layer) -> None:
    model, layer = alps_layer
    path2 = choice_segment_model(layer)
    path2.set_value(data.OPTIONAL_TO_START, "true", "http://www.w3.org/2001/XMLSchema#boolean")
    r = run(model).subject("Clerk")
    assert h(r.active_duration.mean_nanos) == pytest.approx(6, abs=EPS)
    assert h(r.active_duration.min_nanos) == pytest.approx(3, abs=EPS), "path 2 (3 h) may be skipped"


def test_an_extension_answers_for_its_base_subject(alps_layer) -> None:
    model, layer = alps_layer
    customer = layer.create_subject("Customer")
    service = layer.create_subject("Service")
    request = layer.create_message_specification("Request")
    info = layer.create_message_specification("Info")
    c = customer.create_base_behavior("SBD_Customer")
    send = state(c, "SendRequest", StateKind.SEND, None)
    wait = state(c, "WaitForInfo", StateKind.RECEIVE, None)
    done = state(c, "Done", StateKind.DO, None)
    done.is_end_state = True
    c.create_transition("Sent", send, wait).set_message(service, request)
    c.create_transition("GotInfo", wait, done).set_message(service, info)
    s = service.create_base_behavior("SBD_Service")
    receive = state(s, "ReceiveRequest", StateKind.RECEIVE, None)
    process = state(s, "Process", StateKind.DO, timedelta(hours=1))
    process.is_end_state = True
    s.create_transition("GotRequest", receive, process).set_message(customer, request)
    # the extension adds: after Process, send Info to the customer (2 h)
    extension = layer.create_subject("ServiceExtension", SubjectKind.EXTENSION)
    extension.extended_subject = service
    e = extension.create_behavior("SBD_Extension", BehaviorKind.EXTENSION)
    at_process = state(e, "AtProcess", StateKind.REFERENCE, None)
    at_process.is_initial_state = False
    send_info = state(e, "SendInfo", StateKind.SEND, timedelta(hours=2))
    back = state(e, "BackToProcess", StateKind.REFERENCE, None)
    e.create_transition("Extend", at_process, send_info)
    e.create_transition("InfoSent", send_info, back).set_message(customer, info)
    result = run(model)
    cust = result.subject("Customer")
    assert cust.active_duration.known, result.report()
    assert h(cust.active_duration.mean_nanos) == pytest.approx(2, abs=EPS), "the extension's first send takes 2 h"
    assert has(result, "is an extension behavior"), result.report()
    assert result.subject("ServiceExtension").simulated, "entered at its state reference"


def test_guard_behaviors_are_noted_and_warned_about(alps_layer) -> None:
    model, layer = alps_layer
    service = layer.create_subject("Service")
    s = service.create_base_behavior("SBD_Service")
    state(s, "Work", StateKind.DO, timedelta(hours=1)).is_end_state = True
    guard = layer.create_subject("Interrupt", SubjectKind.GUARD_EXTENSION)
    guard.extended_subject = service
    g = guard.create_behavior("SBD_Guard", BehaviorKind.GUARD)
    state(g, "Handle", StateKind.DO, timedelta(minutes=10)).is_end_state = True
    result = run(model)
    assert has(result, "Interrupt is a guard behavior"), result.report()
    assert any(f.message.startswith("Warning: the model contains guard behaviors") for f in result.findings)
    assert h(result.subject("Service").active_duration.mean_nanos) == pytest.approx(1, abs=EPS)


# ====================================================================== value stream and reports

NS = "http://example.org/sisi-vsm#"


@pytest.fixture
def vsm_model():
    doc = PassDocument.create("http://example.org/sisi-vsm")
    model = doc.create_process_model("Model")
    layer = model.create_layer("Layer", LayerKind.BASE)
    b = layer.create_subject("Clerk & Co").create_base_behavior("SBD")

    def vsm_state(element_id, mean, category):
        s = state(b, element_id, StateKind.DO, mean)
        if category is not None:
            s.set_value(data.VSM_TIME_CATEGORY, category)
        return s

    main = vsm_state("Main", timedelta(hours=2), "Main Processing Time")
    secondary = vsm_state("Secondary", timedelta(hours=1), "Secondary Processing Time")
    waiting = vsm_state("Waiting", timedelta(minutes=30), "Waiting Time")
    waiting.is_end_state = True
    b.create_transition("T1", main, secondary)
    b.create_transition("T2", secondary, waiting)
    # an element category on the main state, as the exporter writes it: a class of the model with a label
    category = URIRef(NS + "DoState_Category_c1")
    doc.raw_graph.add((category, RDFS.label, Literal("Approval")))
    main.add_type(str(category))
    return model, layer


def test_states_count_for_their_vsm_time_category(vsm_model) -> None:
    model, _ = vsm_model
    r = run(model).subject("Clerk & Co")
    assert h(r.vsm_main_processing.mean_nanos) == pytest.approx(2, abs=EPS)
    assert h(r.vsm_secondary_processing.mean_nanos) == pytest.approx(1, abs=EPS)
    assert h(r.vsm_waiting.mean_nanos) == pytest.approx(0.5, abs=EPS)
    assert h(r.active_duration.mean_nanos) == pytest.approx(3.5, abs=EPS)


def test_element_categories_are_named_by_their_label(vsm_model) -> None:
    model, _ = vsm_model
    r = run(model).subject("Clerk & Co")
    assert len(r.category_times) == 1
    approval = r.category_times[0]
    assert approval.name == "Approval"
    assert h(approval.total.mean_nanos) == pytest.approx(2, abs=EPS)
    assert h(approval.do_states.mean_nanos) == pytest.approx(2, abs=EPS)
    assert h(approval.send_states.mean_nanos) == pytest.approx(0, abs=EPS)
    # from a snapshot alone the category is named by its ID
    from_snapshot = sisi_run(model.snapshot(), SiSiSettings()).subject("Clerk & Co")
    assert from_snapshot.category_times[0].name == "c1"


def test_the_value_stream_summary_adds_up_messages_and_subjects(vsm_model) -> None:
    model, layer = vsm_model
    m1 = layer.create_message_specification("M1")
    m2 = layer.create_message_specification("M2")
    m1.set_value(data.TRANSMISSION_MEAN, "PT1H", DAY_TIME)
    m1.set_value(data.VSM_MESSAGE_TYPE, "Conveyance Time (internal)")
    m2.set_value(data.TRANSMISSION_MEAN, "PT2H", DAY_TIME)
    m2.set_value(data.VSM_MESSAGE_TYPE, "Information Flow (external)")
    v = run(model).value_stream
    assert h(v.message_transmission.mean_nanos) == pytest.approx(3, abs=EPS)
    assert h(v.conveyance_internal) == pytest.approx(1, abs=EPS)
    assert h(v.information_flow_external) == pytest.approx(2, abs=EPS)
    assert h(v.conveyance_external) == pytest.approx(0, abs=EPS)
    assert h(v.main_processing.mean_nanos) == pytest.approx(2, abs=EPS)
    assert h(v.secondary_processing.mean_nanos) == pytest.approx(1, abs=EPS)
    assert h(v.waiting.mean_nanos) == pytest.approx(0.5, abs=EPS)
    assert v.process_categories[0].name == "Approval"


def test_reports_contain_the_results(vsm_model) -> None:
    model, _ = vsm_model
    result = run(model)
    csv = reports.subjects_csv(result)
    lines = csv.rstrip("\n").split("\n")
    assert len(lines) == 2, csv
    assert lines[0].startswith("subject;simulated;activeKnown;")
    assert lines[1].startswith("Clerk & Co;true;true;"), lines[1]
    assert ";3.50;" in lines[1], "the active mean in hours"
    assert "Clerk & Co;Waiting;1.0000" in reports.end_states_csv(result)
    html = reports.html(result, "Test <model>")
    assert html.startswith("<!DOCTYPE html>")
    assert "<title>Test &lt;model&gt;</title>" in html, "titles are escaped"
    assert "Clerk &amp; Co" in html, "names are escaped"
    assert "Value stream summary" in html
    assert ">Approval<" in html
    assert ">3.50<" in html


# ====================================================================== Visio SiSi's own results

def test_example5_matches_visio_sisi() -> None:
    """Visio SiSi saved its results for Example5 in the subject shapes of Example5.vsdx (in days); Example5.owl was
    exported from the same drawing."""
    result = sisi_run(PassDocument.load(DATA / "Example5.owl").process_models[0])

    def days(expected_days: float, nanos: int) -> None:
        assert h(nanos) == pytest.approx(expected_days * 24, abs=0.001)

    s1 = result.subject("Subject 1")
    days(0.445065625, s1.active_duration.mean_nanos)
    days(0.4043115828564661, s1.active_duration.standard_deviation_nanos)
    days(0.1139, s1.active_duration.min_nanos)
    days(1.624325, s1.active_duration.max_nanos)
    days(0.10695, s1.waiting_duration.mean_nanos)
    assert not s1.active_duration.known  # it waits for "Answer B", which is never sent
    assert s1.response_paths_known and s1.first_send_paths_known
    s2 = result.subject("Subject 2")
    days(0.10695, s2.active_duration.mean_nanos)
    days(0.1, s2.waiting_duration.mean_nanos)
    days(0.003475, s2.waiting_until_activation.mean_nanos)
    assert s2.active_duration.known
    assert any("Answer B" in f.message and "could not get a response" in f.message
               for f in result.findings_of(Severity.WARNING))


