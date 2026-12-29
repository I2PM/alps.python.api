"""The SiSi engine: path trees, subject runs, response paths and the simulation (port of the Java SiSi's PathTree,
SubjectRun, MacroRun, ResponsePath, ResponseObject and Simulation, which port the Visio add-in's VBA).

The structure and the order of all calculations follow the Java port, so both give the same numbers.
"""

from __future__ import annotations

import logging
import math
import xml.etree.ElementTree as ET
from collections.abc import Callable
from enum import Enum

from ..elements import BehaviorKind, StateKind, SubjectKind, TransitionKind
from ..snapshot import (
    ElementSnapshot,
    MessageSpecificationSnapshot,
    ProcessSnapshot,
    StateSnapshot,
    SubjectBehaviorSnapshot,
    SubjectSnapshot,
    TransitionSnapshot,
)
from . import _data as data
from ._distribution import CostDistribution, Distribution
from ._java import collapse_whitespace, double_to_string, fixed, jmax, jmin, jround, parse_double, stream_sum, trim
from .results import (
    CategoryTime,
    CostStats,
    Finding,
    MessageCategoryTime,
    Section,
    Severity,
    SimulationResult,
    SiSiSettings,
    SubjectResult,
    TimeStats,
    ValueStreamSummary,
)

#: SiSi's log: a summary of every run at INFO; subjects, findings and iterations at DEBUG.
log = logging.getLogger("alps_api.sisi")

#: How many earlier messages to the same subject are tried when looking for the one a message answers.
MAXIMUM_RESPONSE_CONTEXT_SKIPS = 5
#: How many steps one path may have; the calculation follows a path recursively.
MAXIMUM_PATH_LENGTH = 500
_NANOS_PER_DAY = 24.0 * 60 * 60 * 1_000_000_000


def name_of(e: ElementSnapshot | None) -> str:
    """SiSi's name of a subject or message: its label (whitespace collapsed), else its ID."""
    if e is None:
        return ""
    label = e.label
    return trim(collapse_whitespace(label if label is not None else e.name))


def describe_state(s: StateSnapshot) -> str:
    label = s.label
    return "state: " + s.name + (f" - (Label: {collapse_whitespace(label)})" if label is not None else "")


def describe_transition(t: TransitionSnapshot) -> str:
    label = t.label
    return t.name + (f" - (Label: {collapse_whitespace(label)})" if label is not None else "")


# ====================================================================== response paths and objects

class ResponsePath:
    """One path through a behavior that ends in sending a message: from receiving an inquiry to sending the response
    (response path), from the start to a first send, or from receiving a message to sending to a third subject
    (trigger path). The nodes run backwards: the sending state first, the start of the path last."""

    __slots__ = ("path_duration", "chance", "correspondence_subject", "triggered_subject", "inquiry_message",
                 "response_message", "nodes")

    def __init__(self) -> None:
        self.path_duration = Distribution()
        self.chance = 1.0
        self.correspondence_subject = ""
        self.triggered_subject = ""
        self.inquiry_message = ""
        self.response_message = ""
        self.nodes: list[PathTree] = []

    def copy(self) -> ResponsePath:
        r = ResponsePath()
        r.correspondence_subject = self.correspondence_subject
        r.inquiry_message = self.inquiry_message
        r.response_message = self.response_message
        r.triggered_subject = self.triggered_subject
        r.chance = self.chance
        r.path_duration = self.path_duration.copy()
        r.path_duration.known = False  # a cloned path is used in a new context and recalculated
        r.nodes.extend(self.nodes)
        return r

    def contains_receive_from(self, subject: str) -> bool:
        """Whether, before its last node, the path receives from the subject without sending to it afterwards."""
        result = False
        for p in self.nodes[:-1]:
            if not result:
                if p.is_receive_path() and subject == p.response_context_subject:
                    result = True
            elif p.is_send_path() and subject == p.inquiry_context_subject:
                result = False
        return result

    def contains_send_to(self, subject: str) -> bool:
        return any(p.is_send_path() and subject == p.inquiry_context_subject for p in self.nodes[:-1])

    def same_as(self, other: ResponsePath) -> bool:
        """Same correspondence, messages, chance and the same states reached by the same transitions."""
        if (self.correspondence_subject != other.correspondence_subject
                or self.inquiry_message != other.inquiry_message or self.response_message != other.response_message
                or self.chance != other.chance or len(self.nodes) != len(other.nodes)):
            return False
        for p in self.nodes:
            found = False
            for o in other.nodes:
                if p.state == o.state:
                    if p.input is None and o.input is None:
                        found = True
                        break
                    if p.input is not None and o.input is not None and p.input == o.input:
                        found = True
                        break
            if not found:
                return False
        return True

    def recalculate_chance(self) -> None:
        """The product of the chances of all nodes but the last (the start of the path)."""
        self.chance = 1.0
        for p in self.nodes[:-1]:
            self.chance *= p.chance

    def calculate_time_and_chance(self) -> None:
        self.path_duration = Distribution.known_zero()
        self.chance = 1.0
        known_before_last = True
        last_index = len(self.nodes) - 1
        for i, p in enumerate(self.nodes):
            last = i == last_index
            if not last:
                if not p.internal_duration.known and p.is_receive_path() and p.used_trigger_path:
                    p.try_to_determine_duration()
                self.chance *= p.chance
                if self.path_duration.known:
                    self.path_duration.known = p.resulting_waiting_time.known
            else:
                known_before_last = self.path_duration.known
            self.path_duration.add(p.internal_duration)
            if last and not p.internal_duration.known and self.correspondence_subject:
                self.path_duration.known = known_before_last
            subject_of_receive = p.response_context_subject if p.is_receive_path() else "-1"
            if self.correspondence_subject != subject_of_receive:
                self.path_duration.add(p.resulting_waiting_time)
                if self.path_duration.known:
                    self.path_duration.known = p.resulting_waiting_time.known


class ResponseType(Enum):
    RESPONSE = 0
    FIRST_SEND = 1
    TRIGGER = 2


class ResponseObject:
    """All paths of a subject that lead to one kind of answer, with their combined time and chance."""

    def __init__(self, type_: ResponseType, simulation: Simulation):
        self.type = type_
        self.paths: list[ResponsePath] = []
        self.average_duration = Distribution()
        self.chance = 0.0
        self.correspondence_subject = ""
        self.target_subject = ""
        self.inquiry_message = ""
        self.response_message = ""
        self._alternatives: list[ResponseObject] | None = None
        self._sequence_parts: list[ResponseObject] | None = None
        self.uncapped_chance_sum = 0.0
        self.settings = simulation.settings
        self.simulation = simulation

    def integrate_in_sequence(self, other: ResponseObject) -> None:
        """Adds another object in sequence: chances multiply, times add up."""
        if self._alternatives is not None:
            if self._sequence_parts is None:
                self._sequence_parts = []
            self._sequence_parts.append(other)
            self._recalculate_from_integrated()
            return
        self.average_duration.add(other.average_duration)
        self.chance *= other.chance

    def integrate_as_alternative(self, other: ResponseObject) -> None:
        """Adds another object as an alternative: chances add up (at most 100%), times are mixed."""
        if self._alternatives is None:
            self._alternatives = []
        self._alternatives.append(other)
        self._recalculate_from_integrated()

    def _recalculate_from_integrated(self) -> None:
        total = weighted_mean = weighted_second_moment = weighted_min = weighted_max = 0.0
        absolute_min = absolute_max = 0.0
        first = True
        all_known = True
        if self._alternatives is not None:
            for a in self._alternatives:
                p = a.chance
                d = a.average_duration
                total += p
                weighted_mean += p * d.mean
                weighted_second_moment += p * (d.standard_deviation * d.standard_deviation + d.mean * d.mean)
                weighted_min += p * d.min
                weighted_max += p * d.max
                if first:
                    absolute_min = d.min
                    absolute_max = d.max
                    first = False
                else:
                    absolute_min = jmin(absolute_min, d.min)
                    absolute_max = jmax(absolute_max, d.max)
                if not d.known:
                    all_known = False
        self.uncapped_chance_sum = total
        result = Distribution()
        if total > 0:
            result.mean = weighted_mean / total
            result.standard_deviation = math.sqrt(jmax(0, weighted_second_moment / total - result.mean * result.mean))
            if self.settings.use_absolute_min_max:
                result.min = absolute_min
                result.max = absolute_max
            else:
                result.min = weighted_min / total
                result.max = weighted_max / total
        resulting_chance = jmin(1, total)
        if self._sequence_parts is not None:
            for s in self._sequence_parts:
                result.add(s.average_duration)
                resulting_chance *= s.chance
                if not s.average_duration.known:
                    all_known = False
        result.known = all_known
        self.average_duration = result
        self.chance = resulting_chance

    def add_path_if_new(self, path: ResponsePath) -> None:
        for p in self.paths:
            if p.same_as(path):
                return
        self.paths.append(path)

    def try_to_calculate_chance_and_time(self) -> None:
        if not self.paths and self._alternatives is not None:
            self._recalculate_from_integrated()
            return
        self.average_duration = Distribution.known_zero()
        if not self.paths:
            return
        weight_sum = 0.0
        self.chance = 0.0
        for p in self.paths:
            p.recalculate_chance()
            weight_sum += p.chance
        first = True
        min_min = max_max = 0.0
        absolute = self.settings.use_absolute_min_max
        for p in self.paths:
            if not p.path_duration.known:
                p.calculate_time_and_chance()
            if self.average_duration.known:
                self.average_duration.known = p.path_duration.known
            if weight_sum > 0:
                self.average_duration.add_weighted(p.path_duration, p.chance / weight_sum)
            else:
                self.average_duration.add_weighted(p.path_duration, 0)
                if self.simulation.error_report_run:
                    self._report_zero_chance(p)
            if absolute:
                if first:
                    min_min = p.path_duration.min
                    max_max = p.path_duration.max
                    first = False
                else:
                    min_min = jmin(min_min, p.path_duration.min)
                    max_max = jmax(max_max, p.path_duration.max)
            self.chance += p.chance
        if absolute:
            self.average_duration.min = min_min
            self.average_duration.max = max_max

    def _report_zero_chance(self, p: ResponsePath) -> None:
        if self.type is ResponseType.RESPONSE:
            message = (f"Warning: 0 Chance Paths in Standard ResponseObject conttacting: {p.correspondence_subject}"
                       f" asking for message: {p.inquiry_message}")
        elif self.type is ResponseType.TRIGGER:
            message = (f"Warning: 0 Chance for path to trigger subject: {p.triggered_subject}  - with message: "
                       f"{p.response_message} - Correspondent: {p.correspondence_subject} - Inquirey Message: "
                       f"{p.inquiry_message}")
        else:
            message = (f"Warning: 0 Chance for path to first-send trigger subject: {p.triggered_subject}"
                       f"  - with message: {p.response_message}")
        self.simulation.report(Severity.WARNING, "", "", message)

    def refresh_chance_from_paths(self) -> None:
        if not self.paths:
            return  # summing objects and interface definitions have no paths
        total = 0.0
        for p in self.paths:
            p.recalculate_chance()
            total += p.chance
        self.chance = total

    def set_all_paths_to_unknown_duration(self) -> None:
        for p in self.paths:
            p.path_duration.known = False


# ====================================================================== the path tree

class PathTree:
    """One node of SiSi's path tree: a state as reached along one path through a behavior, with the chance of taking
    this path from the parent, and the times of the state and of everything after it. The tree is unrolled, so a
    state on a loop occurs once per visit, up to the recursion depth."""

    def __init__(self, run: SubjectRun, parent: PathTree | None, state: StateSnapshot | None,
                 input_: TransitionSnapshot | None, chance: float):
        self.run = run
        self.parent = parent
        # the number of steps from the start of the path to this one, including those of the calling macro states
        self.length = (run.simulation.caller_path_length if parent is None else parent.length) + 1
        self.state = state
        self.input = input_
        self.response_context_subject = ""
        self.response_context_message = ""
        self.inquiry_context_subject = ""
        self.inquiry_context_message = ""
        self.input_receive_correspondence: SubjectRun | None = None
        self.input_receive_timeout_chance = 0.0
        self.input_receive_user_cancel_chance = 0.0
        self.chance = chance
        self.original_receive_chance = 1.0
        self.receive_response_object: ResponseObject | None = None
        self._receive_uses_first_send = False
        self._receive_correspondence: SubjectRun | None = None
        self.used_trigger_path = False
        self.children: dict[str, PathTree] = {}
        self.terminal = False
        self.cut_off_by_recursion_depth = False
        self.check_only = False
        self.end_state = False
        self.internal_duration = Distribution()
        self.internal_waiting_time = Distribution()
        self.resulting_waiting_time = Distribution()
        self.overall = Distribution()
        self.overall_waiting = Distribution()
        self.overall_billed = Distribution()
        self.internal_billed = Distribution()
        self.overall_cost = CostDistribution()
        self.internal_cost = 0.0
        self.vsm_type = 0
        self.vsm_main = Distribution()
        self.vsm_secondary = Distribution()
        self.vsm_waiting = Distribution()
        self.category_key = ""
        self.category_durations: dict[str, Distribution] = {}
        self._own_category_duration: Distribution | None = None
        self._macro: SubjectRun | None = None
        self._macro_called = False

    @staticmethod
    def new_root(run: SubjectRun, start: StateSnapshot) -> PathTree:
        return PathTree(run, None, start, None, 1.0)

    @staticmethod
    def _terminal(run: SubjectRun, parent: PathTree, chance: float) -> PathTree:
        t = PathTree(run, parent, None, None, chance)
        t.terminal = True
        t.overall = Distribution.known_zero()
        t.overall_waiting = Distribution.known_zero()
        t.vsm_main = Distribution.known_zero()
        t.vsm_secondary = Distribution.known_zero()
        t.vsm_waiting = Distribution.known_zero()
        return t

    def sim(self) -> Simulation:
        return self.run.simulation

    def is_receive_path(self) -> bool:
        return self.input is not None and self.input.kind is TransitionKind.RECEIVE

    def is_send_path(self) -> bool:
        return self.input is not None and self.input.kind is TransitionKind.SEND

    # ------------------------------------------------------------------ building

    def initialize(self) -> bool:
        """Builds this path and everything after it; False if it leads nowhere."""
        self.sim().count_path_step(self.length)
        if self._occurrences(self.state) > self.run.settings.max_recursion_depth:
            # visited too often on this branch without reaching an end: the branch ends here
            self.cut_off_by_recursion_depth = True
            self.end_state = False
            self.internal_duration.known = False
            self.try_to_determine_duration()
            return True
        self.end_state = self.state.is_end_state or self.state.kind is StateKind.REFERENCE
        valid = self._create_follow_up_paths()
        self.internal_duration.known = False
        self.try_to_determine_duration()
        return valid

    def _occurrences(self, s: StateSnapshot) -> int:
        n = 0
        p: PathTree | None = self
        while p is not None:
            if s == p.state:
                n += 1
            p = p.parent
        return n

    def _create_follow_up_paths(self) -> bool:
        run = self.run
        state = self.state
        outgoing = state.outgoing_transitions
        sum_of_child_chances = 0.0
        timeout_chance = 0.0
        duration_timeout = None
        sum_of_user_cancels = 0.0
        number_of_user_cancels = 0
        number_of_standard_choice_paths = 0
        receive_state = state.kind is StateKind.RECEIVE

        for t in outgoing:
            choice_chance = self._choice_chance(t)
            sum_of_child_chances += choice_chance
            if t.kind is TransitionKind.TIME and data.is_duration_timeout(t):
                if duration_timeout is None:
                    duration_timeout = t
                    timeout_chance = 0.0 if receive_state else self._timeout_chance_for_function_state(t)
                    sum_of_child_chances -= choice_chance
                else:
                    run.finding(Severity.WARNING, state, describe_state(state)
                                + " - Note: for usefull simulation only duration based timeOut Transition possible ")
            if t.kind is TransitionKind.USER_CANCEL:
                sum_of_user_cancels += choice_chance
                number_of_user_cancels += 1
            if (t.kind is not TransitionKind.RECEIVE and t.kind is not TransitionKind.TIME
                    and not (t.kind is TransitionKind.USER_CANCEL and receive_state)):
                number_of_standard_choice_paths += 1
        if self.end_state and not receive_state:
            sum_of_child_chances += self._end_stay_chance()

        equal_split_reported = False
        do_transition_labels: set[str] = set()
        received_from: dict[str, set[str]] = {}
        for t in outgoing:
            target = t.target
            if target is None:
                run.finding(Severity.ERROR, t, "transition: " + describe_transition(t) + " has no target state")
                continue
            # choice segments: their paths run one after the other, then the segment's follow-up state
            surrounding_path = _choice_path_of(state)
            if (surrounding_path is not None and target.kind is not StateKind.CHOICE_SEGMENT_PATH
                    and surrounding_path != _choice_path_of(target)):
                run.finding(Severity.ERROR, state, f"Error in State: {state.name} - State is in choice segement path,"
                            f" but target state {target.name} is not in the same choice segment path. This is not"
                            " allowed!")
            if target.kind is StateKind.CHOICE_SEGMENT:
                paths = _choice_paths(target)
                first_path = paths[0] if paths else None
                target = None if first_path is None else self._initial_state_of_path(first_path)
                if target is None:
                    run.finding(Severity.WARNING, state, describe_state(state) + ". Warning! Found a choice segement"
                                " but could not find any initial states in any choice segement path")
                    return False
            elif target.kind is StateKind.CHOICE_SEGMENT_PATH:
                nxt = _next_choice_path(target)
                target = self._follow_up_state_of_choice_segment(target) if nxt is None \
                    else self._initial_state_of_path(nxt)
                if target is None:
                    if run.first_visit(t):
                        run.finding(Severity.ERROR, t, "transition: " + describe_transition(t)
                                    + " has no valid target")
                    continue
            choice_chance = self._choice_chance(t)
            new_chance = 0.0
            if t.kind is TransitionKind.RECEIVE:
                if 0 <= sum_of_user_cancels <= 1:
                    new_chance = (1 - timeout_chance) - sum_of_user_cancels
            elif t.kind is TransitionKind.USER_CANCEL and receive_state:
                if 0 <= choice_chance <= 1:
                    new_chance = choice_chance
            elif t.kind is TransitionKind.TIME:
                new_chance = timeout_chance if timeout_chance > 0 else 0.0
            elif sum_of_child_chances > 0:
                new_chance = (choice_chance / sum_of_child_chances) * (1 - timeout_chance)
            else:
                if number_of_standard_choice_paths > 0:
                    new_chance = (1.0 / number_of_standard_choice_paths) * (1 - timeout_chance)
                if not equal_split_reported:
                    run.finding(Severity.WARNING, state, describe_state(state) + ". Warning! The choice chances of"
                                " the outgoing transitions sum up to 0 or less. The chances are split equally.")
                    equal_split_reported = True

            child = PathTree(run, self, target, t, new_chance)
            child.check_only = self.check_only
            receiver = ""
            sent_message = ""
            if t.kind is TransitionKind.RECEIVE:
                child.response_context_subject = name_of(t.partner)
                child.response_context_message = name_of(t.message_type)
                child.input_receive_timeout_chance = timeout_chance
                if number_of_user_cancels > 0:
                    if 0 <= sum_of_user_cancels <= 1:
                        child.input_receive_user_cancel_chance = sum_of_user_cancels
                    else:
                        run.finding(Severity.WARNING, state, describe_state(state) + ". Warning! The User Cancel"
                                    " Transition Chances add up to more than 100% and cancel any chances of receive.")
                run.messages_received_in_sbd.add(child.response_context_message)
            if t.kind is TransitionKind.SEND:
                receiver = name_of(t.partner)
                sent_message = name_of(t.message_type)
                child.inquiry_context_subject = receiver
                child.inquiry_context_message = sent_message
                run.messages_sent_in_sbd.add(sent_message)

            valid = child.initialize()
            if valid:
                self.children[t.iri] = child

            # register response, first-send and trigger paths (not for a branch cut off by the recursion depth)
            if valid and not child.cut_off_by_recursion_depth and not self.check_only \
                    and t.kind is TransitionKind.SEND:
                if self.is_in_a_direct_response_context_from(receiver):
                    self.backtrace_and_register_response_time(None, receiver, sent_message)
                else:
                    self.backtrace_and_register_first_send_and_trigger_path(None, receiver, sent_message)
                    # several answers to one request: registered as a further answer to the last message received
                    if self.is_in_a_multi_response_context_for_subject(receiver):
                        self.backtrace_and_register_response_time(None, receiver, sent_message)

            if run.first_visit(t):
                self._check_transition(t, do_transition_labels, received_from)

        if self.end_state:
            if receive_state:
                new_chance = 1 - sum_of_child_chances
            else:
                stay = self._end_stay_chance()
                new_chance = 0.0 if stay == 0 else stay / sum_of_child_chances
            self.children[state.iri] = PathTree._terminal(run, self, new_chance)

        self._check_state(len(outgoing))
        if self.children:
            run.states_in_tree.add(state.iri)
        return bool(self.children)

    # ------------------------------------------------------------------ choice segments

    def _initial_state_of_path(self, path: StateSnapshot) -> StateSnapshot | None:
        initial = path.initial_inner_state
        if initial is None:
            initial = path.inner_states[0] if path.inner_states else None
        if initial is None:
            self.run.finding(Severity.WARNING, path, f"Could not find an Initial State in choice segement path:"
                             f" {path.name}. Please make sure that the initial Transition is connected")
        return initial

    def _follow_up_state_of_choice_segment(self, path_or_segment: StateSnapshot) -> StateSnapshot | None:
        segment = path_or_segment
        if path_or_segment.kind is StateKind.CHOICE_SEGMENT_PATH:
            segment = path_or_segment.containing_state or path_or_segment
        result = None
        for t in segment.outgoing_transitions:
            if t.kind is not TransitionKind.DO:
                continue
            if result is not None:
                self.run.finding(Severity.WARNING, segment, "Warning: Found more than one outgoing Do Transition"
                                 f" after Choice Segement: {segment.name}")
            result = t.target
            self.run.first_visit(t)
        if result is None:
            self.run.finding(Severity.ERROR, segment, f"Could not find a follow up state after Choice Segement"
                             f" {segment.name}. Please make sure that at least one Do transistion leads from the"
                             " choice segment to another state")
        else:
            self.run.states_in_tree.add(segment.iri)
        return result

    def _is_in_optional_choice_segment_path(self) -> bool:
        path = _choice_path_of(self.state)
        if path is None:
            return False
        value = path.value(data.OPTIONAL_TO_START)
        return value is not None and value.lower() == "true"

    def _choice_chance(self, t: TransitionSnapshot) -> float:
        found = data.chance(t, data.CHOICE_CHANCE)
        return found if found is not None else data.DEFAULT_CHOICE_CHANCE

    def _end_stay_chance(self) -> float:
        found = data.chance(self.state, data.END_STAY_CHANCE)
        return found if found is not None else 1.0

    def _check_transition(self, t: TransitionSnapshot, do_transition_labels: set[str],
                          received_from: dict[str, set[str]]) -> None:
        run, state, k = self.run, self.state, t.kind
        if state.kind is StateKind.SEND:
            invalid = k in (TransitionKind.RECEIVE, TransitionKind.DO)
        elif state.kind is StateKind.RECEIVE:
            invalid = k in (TransitionKind.SEND, TransitionKind.DO)
        elif state.kind is StateKind.DO:
            invalid = k in (TransitionKind.RECEIVE, TransitionKind.SEND)
        else:
            invalid = False
        if invalid:
            run.finding(Severity.ERROR, t, describe_state(state) + " has invalid outgoing Transition: "
                        + describe_transition(t))
        if k is TransitionKind.DO and state.kind is StateKind.DO:
            label = t.label if t.label is not None else ""
            if label in do_transition_labels:
                run.finding(Severity.WARNING, state, "Do-State: " + describe_state(state)
                            + f" - multiple outgoing Do-Transitions with the same label found ({label})")
            do_transition_labels.add(label)
        if k is TransitionKind.SEND:
            if t.partner is None:
                run.finding(Severity.ERROR, t, "transition: " + describe_transition(t) + " - Missing receiving subject")
            if t.message_type is None:
                run.finding(Severity.ERROR, t, "transition: " + describe_transition(t) + " - Missing send message")
        if k is TransitionKind.RECEIVE:
            if t.partner is None:
                run.finding(Severity.ERROR, t, "transition: " + describe_transition(t) + " - Missing sending subject")
            if t.message_type is None:
                run.finding(Severity.ERROR, t, "transition: " + describe_transition(t)
                            + " - Missing received message")
            elif t.partner is not None:
                sender = name_of(t.partner)
                message = name_of(t.message_type)
                seen = received_from.setdefault(sender, set())
                if message in seen:
                    run.finding(Severity.ERROR, state, "receivestate: " + describe_state(state) + "  - two outgoing"
                                f" transitions with the same receiver/message combination found({sender}/{message})")
                seen.add(message)

    def _check_state(self, number_of_outgoing: int) -> None:
        run, state = self.run, self.state
        if state.kind is StateKind.SEND:
            sends = sum(1 for t in state.outgoing_transitions if t.kind is TransitionKind.SEND)
            if sends > 1:
                run.finding(Severity.ERROR, state, describe_state(state)
                            + " - send states must have only one outgoing send transition!")
            if sends == 0:
                run.finding(Severity.ERROR, state, describe_state(state)
                            + " - send states must have at least one out-going send transition.")
            failed = sum(1 for t in state.outgoing_transitions if t.kind is TransitionKind.SENDING_FAILED)
            if failed > 1:
                run.finding(Severity.WARNING, state, describe_state(state)
                            + " - send states should have only one outgoing sending failed transition!")
        if state.kind is StateKind.RECEIVE and number_of_outgoing == 0:
            run.finding(Severity.ERROR, state, describe_state(state)
                        + " - receive states must have at least one out-going receive transition.")

    # ------------------------------------------------------------------ timeouts

    def _timeout_chance_for_function_state(self, timeout: TransitionSnapshot) -> float:
        d = data.state_duration(self.state, self.run.settings.sigmas_for_min_max)
        timeout_time = data.timeout(timeout)
        if d.max < timeout_time:
            if d.mean > 0:
                self.run.finding(Severity.WARNING, self.state, "Warning! State: " + describe_state(self.state)
                                 + ".  With current Settings Max time Value < timeOutValue! time-out branch will not"
                                 " be counted")
            return 0.0
        sigma = d.standard_deviation
        if sigma <= 0:
            sigma = (d.max - d.mean) / self.run.settings.sigmas_for_min_max
        if timeout_time == 0:
            self.run.finding(Severity.WARNING, timeout, "Found Time Transition with 0 Time in State: "
                             + describe_state(self.state))
        if sigma > 0:
            return normal_upper_tail_chance((timeout_time - d.mean) / sigma)
        return 1.0 if d.mean > timeout_time else 0.0

    def chance_of_exceeding(self, duration: Distribution, time: float) -> float:
        result = 0.0
        sigma = duration.standard_deviation
        sigmas = self.run.settings.sigmas_for_min_max
        if sigma <= 0 and sigmas > 0:
            if duration.max > duration.mean:
                sigma = (duration.max - duration.mean) / sigmas
            elif duration.min < duration.mean:
                sigma = (duration.mean - duration.min) / sigmas
        if sigma > 0:
            result = normal_upper_tail_chance((time - duration.mean) / sigma)
        elif duration.mean > time:
            result = 1.0
        if duration.mean <= duration.max <= time:
            result = 0.0
        if duration.min <= duration.mean and duration.min > time:
            result = 1.0
        return result

    def _is_timeout_path_of_receive_state(self) -> bool:
        return (self.parent is not None and self.parent.parent is not None and self.parent.state is not None
                and self.parent.state.kind is StateKind.RECEIVE and self.input is not None
                and data.is_duration_timeout(self.input))

    # ------------------------------------------------------------------ the tree's times and chances

    def refresh_original_receive_chance(self) -> None:
        if self.receive_response_object is None:
            return
        self.receive_response_object.refresh_chance_from_paths()
        self.original_receive_chance = self.receive_response_object.chance
        if self._receive_uses_first_send and self._receive_correspondence is not None:
            self.original_receive_chance *= self._receive_correspondence.activation_chance_seen_from(
                self.run.name, None)

    def try_to_determine_tree_duration(self) -> None:
        sum_of_receive_chances = 0.0
        receive_timeout_chance = 0.0
        receive_user_cancel_chance = 0.0
        has_receive_child = False
        terminal_child = None
        timeout_child = None
        for c in list(self.children.values()):
            if not c.overall.known:
                c.try_to_determine_tree_duration()
            if c.is_receive_path():
                c.refresh_original_receive_chance()
                sum_of_receive_chances += c.original_receive_chance
                receive_timeout_chance = c.input_receive_timeout_chance
                receive_user_cancel_chance = c.input_receive_user_cancel_chance
                has_receive_child = True
            if c.terminal:
                terminal_child = c
            if timeout_child is None and c.input is not None and data.is_duration_timeout(c.input):
                timeout_child = c
        use_receive_timeout = has_receive_child and timeout_child is not None and self.parent is not None
        receive_timeout_time = 0.0
        if use_receive_timeout:
            receive_timeout_chance = 0.0
            receive_timeout_time = data.timeout(timeout_child.input)
        remaining = (1 - receive_timeout_chance) - receive_user_cancel_chance
        if remaining < 0:
            remaining = 0.0
            if self.sim().error_report_run:
                self.run.finding(Severity.WARNING, self.state, "Warning: timeout and user cancel chances of state "
                                 + self.state.name + " add up to more than 100%")
        sum_in_time = 0.0
        for c in self.children.values():
            if not c.is_receive_path():
                continue
            if sum_of_receive_chances > 0:
                if terminal_child is None or sum_of_receive_chances > 1:
                    c.chance = (c.original_receive_chance / sum_of_receive_chances) * remaining
                else:
                    c.chance = c.original_receive_chance * remaining
            else:
                c.chance = 0.0
                if self.sim().error_report_run:
                    label = self.state.label if self.state.label is not None else self.state.name
                    self.run.finding(Severity.WARNING, self.state, "Warning: 0% chance for receiving after state: "
                                     + f"{label}({self.state.name})")
            if use_receive_timeout:
                c.chance *= 1 - self.chance_of_exceeding(c.resulting_waiting_time, receive_timeout_time)
                sum_in_time += c.chance
        if terminal_child is not None and has_receive_child:
            terminal_child.chance = (1 - sum_of_receive_chances) * remaining if sum_of_receive_chances < 1 else 0.0
        if use_receive_timeout:
            if terminal_child is not None:
                terminal_child.chance = 0.0
            timeout_child.chance = jmax(0, remaining - sum_in_time)

        if self.parent is None and not self.run.waiting_until_activation.known:
            self._determine_waiting_until_activation()
        self.try_to_determine_duration()

    def _determine_waiting_until_activation(self) -> None:
        """For the root: how long the subject waits for the message that starts it (a first send of another
        subject)."""
        run = self.run
        if self.state.kind is not StateKind.RECEIVE:
            run.waiting_until_activation.known = True
            return
        run.waiting_until_activation.known = True
        if not self.children:
            return
        absolute = run.settings.use_absolute_min_max
        run.previous_sum_of_incoming_first_send_chances = run.sum_of_incoming_first_send_chances
        run.sum_of_incoming_first_send_chances = 0.0
        for c in self.children.values():
            if c.input_receive_correspondence is None and c.is_receive_path():
                c.input_receive_correspondence = self.sim().subject(c.response_context_subject)
            if c.input_receive_correspondence is not None:
                run.sum_of_incoming_first_send_chances += self._activation_factor(c)
        if run.sum_of_incoming_first_send_chances != run.previous_sum_of_incoming_first_send_chances:
            self._invalidate_subjects_activated_by_me()
        new_set = False
        first = True
        min_min = max_max = 0.0
        for c in self.children.values():
            correspondence = c.input_receive_correspondence
            if correspondence is None:
                continue
            first_send = correspondence.first_send_object(run.name, c.response_context_message)
            if not new_set:
                run.waiting_until_activation_previous = run.waiting_until_activation
                run.waiting_until_activation = Distribution.known_zero()
                new_set = True
            if first_send is not None:
                factor = self._activation_factor(c)
                c.chance = 1.0 if run.sum_of_incoming_first_send_chances == 0 \
                    else factor / run.sum_of_incoming_first_send_chances
                d = first_send.average_duration.copy()
                transmission = self.sim().transmission_time(c.response_context_message)
                if transmission is not None:
                    d.add(transmission)
                run.waiting_until_activation.add_alternative(d, c.chance)
                if absolute:
                    if first:
                        min_min = d.min
                        max_max = d.max
                        first = False
                    else:
                        min_min = jmin(min_min, d.min)
                        max_max = jmax(max_max, d.max)
            else:
                run.waiting_until_activation.known = False
                if self.sim().error_report_run:
                    if not c.response_context_message:
                        run.finding(Severity.ERROR, self.state, f"initial receive state: {self.state.name}"
                                    " - Missing receive Message Name.")
                    else:
                        run.finding(Severity.WARNING, self.state, f"initial receive state: {self.state.name}"
                                    f" - could not get a first send time from: {c.response_context_subject} asking"
                                    f" for message: {c.response_context_message} (May not be send?)")
        if absolute:
            run.waiting_until_activation.min = min_min
            run.waiting_until_activation.max = max_max
        changed = (run.waiting_until_activation_previous is None
                   or run.waiting_until_activation.mean != run.waiting_until_activation_previous.mean)
        if changed:
            self._invalidate_subjects_activated_by_me()
        run.waiting_until_activation.known = self._activation_known_for_all_receive_paths()

    def _activation_known_for_all_receive_paths(self) -> bool:
        found = False
        for c in self.children.values():
            if not c.is_receive_path():
                continue
            found = True
            correspondence = c.input_receive_correspondence
            if correspondence is None:
                return False
            first_send = correspondence.first_send_object(self.run.name, c.response_context_message)
            if first_send is None:
                return False
            if not (correspondence.waiting_until_activation.known and first_send.average_duration.known):
                return False
        return found

    def _activation_factor(self, c: PathTree) -> float:
        correspondence = c.input_receive_correspondence
        first_send = correspondence.first_send_object(self.run.name, c.response_context_message)
        if first_send is None:
            return 0.0
        if correspondence.is_activated_by(self.run.name, None):
            if self.sim().error_report_run:
                self.run.finding(Severity.NOTE, self.state, f"Note: this subject and {correspondence.name} are"
                                 " (possibly indirectly) initializing each other. This may be okay, but could also be"
                                 " an untraceable error and it makes tracing activation chances difficult.")
            return correspondence.sum_of_incoming_first_send_chances_without_influence_from(self.run.name, None)
        return first_send.chance * correspondence.sum_of_incoming_first_send_chances

    def _invalidate_subjects_activated_by_me(self) -> None:
        for subject_name in list(self.run.first_send_paths.keys()):
            other = self.sim().subject(subject_name)
            if other is not None and other.is_activated_by(self.run.name, None):
                other.waiting_until_activation.known = False
                if other.root is not None:
                    other.root.overall.known = False

    # ------------------------------------------------------------------ the state's times

    def try_to_determine_duration(self) -> None:
        if self.overall.known:
            return
        run, state = self.run, self.state
        if not self.internal_duration.known:
            self.internal_duration = data.state_duration(state, run.settings.sigmas_for_min_max)
            self.internal_duration.known = True
            self.internal_cost = data.cost_per_execution(state)
            self.vsm_type = data.vsm_time_category(state)
            self.category_key = self.sim().category_key_of(state)
            if state.macro_behavior is not None:
                self._macro_called = True
                self._macro = run.macro(state.macro_behavior, state, self.length)
                if self._macro is not None:
                    if self._macro.root is not None:
                        self.internal_duration.add(self._macro.root.overall)
                        self.internal_duration.known = self._macro.root.overall.known
                    else:
                        self.internal_duration.known = False
            elif state.kind is StateKind.MACRO and not self._macro_called:
                run.finding(Severity.NOTE, state, "Note: No corresponding Macro Behavior could be found in this model"
                            " for call in state: " + describe_state(state)
                            + " - this is normal for simple model check.")
                self._macro_called = True
            # an optional choice segment path may be skipped: mean and max stay, the minimum is 0
            if self._is_in_optional_choice_segment_path():
                self.internal_duration.min = 0.0

        if self.is_receive_path():
            if not self.resulting_waiting_time.known:
                self._determine_waiting_for_message()
        else:
            if self._is_timeout_path_of_receive_state():
                self.resulting_waiting_time = Distribution.exactly(data.timeout(self.input))
            self.resulting_waiting_time.known = True
        self.get_duration_including_subtrees()

    def _determine_waiting_for_message(self) -> None:
        """The waiting time after a receive transition: from the sender's response, trigger or first-send paths."""
        run = self.run
        subject_name = self.response_context_subject
        received_message = self.response_context_message
        correspondence = self.sim().subject(subject_name)
        last_message_sent = self.determine_last_message_sent_to(subject_name)
        if correspondence is None:
            if self.parent.parent is not None:
                self.resulting_waiting_time.known = False
                if self.sim().error_report_run:
                    run.finding(Severity.WARNING, self.input, f"receive transition: {self.input.name}"
                                f" - could not find a corresponiding Subject: {subject_name}")
            return
        response = correspondence.response_object(run.name, last_message_sent, received_message)
        i = 1
        while response is None and i <= MAXIMUM_RESPONSE_CONTEXT_SKIPS:
            last_message_sent = self._determine_previous_to_last_message_sent_to(subject_name, i, 0)
            response = correspondence.response_object(run.name, last_message_sent, received_message)
            i += 1
        self.used_trigger_path = False
        if response is None and self._should_use_trigger_search():
            response = correspondence.find_trigger_send_object(run.name, run.name, received_message, None)
            if response is not None:
                self.used_trigger_path = True
                run.using_trigger = True
                if response.average_duration.known and response.average_duration.mean < response.average_duration.min:
                    response.average_duration.known = False
        used_first_send = False
        if response is None:
            response = correspondence.first_send_object(run.name, received_message)
            used_first_send = response is not None
        if response is not None:
            self.original_receive_chance = response.chance
            self.receive_response_object = response
            self._receive_uses_first_send = used_first_send
            self._receive_correspondence = correspondence
            if used_first_send:
                self.original_receive_chance *= correspondence.activation_chance_seen_from(run.name, None)
            inquiry = self.sim().transmission_time(last_message_sent)
            incoming = self.sim().transmission_time(received_message)
            from_send_to_reply = Distribution()
            from_send_to_reply.add(inquiry if inquiry is not None else Distribution())
            from_send_to_reply.add(response.average_duration)
            from_send_to_reply.add(incoming if incoming is not None else Distribution())
            own_time = self.parent.determine_time_to_get_here(correspondence, last_message_sent,
                                                              self.used_trigger_path, 0)
            self.resulting_waiting_time = from_send_to_reply.minus(own_time)
            self.resulting_waiting_time.known = response.average_duration.known and own_time.known
        else:
            self.resulting_waiting_time.known = False
            if self.sim().error_report_run:
                if not received_message:
                    run.finding(Severity.ERROR, self.input, f"receive transition: {self.input.name}"
                                " - Missing Message Name.")
                elif self.parent.state != run.start_state and not _is_guard_receive_state(self.parent.state):
                    if not last_message_sent:
                        last_message_sent = self.determine_last_message_sent_to(subject_name)
                    run.finding(Severity.WARNING, self.input, f"receive transition: {self.input.name}"
                                f" - could not get a response from: {subject_name} asking for message:"
                                f" {received_message} - in response to message: {last_message_sent}")

    def _should_use_trigger_search(self) -> bool:
        p: PathTree | None = self
        while p is not None:
            if p.state.kind is StateKind.SEND:
                return True
            p = p.parent
        return False

    def determine_time_to_get_here(self, correspondence: SubjectRun, last_message_sent: str,
                                   consider_trigger: bool, depth: int) -> Distribution:
        result = Distribution()
        result.add(self.internal_duration)
        result.known = self.internal_duration.known
        if consider_trigger:
            # with a trigger path only the time since the previous send counts (as in SiSi, not added up)
            if self.parent is not None and not self.is_send_path():
                self.parent.determine_time_to_get_here(correspondence, last_message_sent, True, depth + 1)
        elif not (self.inquiry_context_subject == correspondence.name
                  and self.inquiry_context_message == last_message_sent):
            if self.is_receive_path() and self.response_context_subject == correspondence.name:
                result.add(self.resulting_waiting_time)
                if result.known:
                    result.known = self.resulting_waiting_time.known
            if self.parent is not None:
                before = self.parent.determine_time_to_get_here(correspondence, last_message_sent, False, depth + 1)
                result.add(before)
                if result.known:
                    result.known = before.known
            elif depth > 0 and not last_message_sent:
                result.add(self.run.waiting_until_activation)
                if result.known:
                    result.known = self.run.waiting_until_activation.known
        return result

    def determine_last_message_sent_to(self, subject_name: str) -> str:
        if self.inquiry_context_subject == subject_name:
            return self.inquiry_context_message
        return "" if self.parent is None else self.parent.determine_last_message_sent_to(subject_name)

    def _determine_previous_to_last_message_sent_to(self, subject_name: str, to_skip: int, skipped: int) -> str:
        if self.inquiry_context_subject == subject_name:
            if skipped < to_skip:
                return "" if self.parent is None else self.parent._determine_previous_to_last_message_sent_to(
                    subject_name, to_skip, skipped + 1)
            return self.inquiry_context_message
        if skipped > 0 and self.is_receive_path() and self.response_context_subject == subject_name:
            return ""
        return "" if self.parent is None else self.parent._determine_previous_to_last_message_sent_to(
            subject_name, to_skip, skipped)

    # ------------------------------------------------------------------ contexts

    def is_in_a_direct_response_context_from(self, subject_name: str) -> bool:
        if self.response_context_subject == subject_name:
            return True
        if self.parent is not None and self.inquiry_context_subject != subject_name:
            return self.parent.is_in_a_direct_response_context_from(subject_name)
        return False

    def is_in_a_multi_response_context_for_subject(self, subject_name: str) -> bool:
        if self.response_context_subject == subject_name:
            return True
        return self.parent is not None and self.parent.is_in_a_multi_response_context_for_subject(subject_name)

    def currently_in_inquiry_context_from(self, subject_name: str) -> bool:
        if self.parent is None:
            return False
        if self.inquiry_context_subject == subject_name:
            return True
        if self.response_context_subject == subject_name:
            return False
        return self.parent.currently_in_inquiry_context_from(subject_name)

    # ------------------------------------------------------------------ registering paths

    def backtrace_and_register_response_time(self, path: ResponsePath | None, receiving_subject: str,
                                             response_message: str) -> None:
        if path is None:
            mine = ResponsePath()
            mine.path_duration = self.internal_duration.copy()
            mine.path_duration.known = self.internal_duration.known
        else:
            mine = path
            mine.path_duration.add(self.internal_duration)
            if (self.is_send_path() and receiving_subject == self.response_context_subject
                    and response_message == self.inquiry_context_message):
                return
        mine.nodes.append(self)
        mine.chance = self.chance * mine.chance
        if not self.resulting_waiting_time.known:
            mine.path_duration.known = False
        if receiving_subject == self.response_context_subject:
            mine.inquiry_message = self.response_context_message
            mine.correspondence_subject = self.response_context_subject
            mine.response_message = response_message
            self.run.add_response_path(mine)
        elif self.parent is not None:
            self.parent.backtrace_and_register_response_time(mine, receiving_subject, response_message)

    def backtrace_and_register_first_send_and_trigger_path(self, path: ResponsePath | None, receiving_subject: str,
                                                           message: str) -> None:
        if not self.internal_duration.known:
            self.internal_duration = data.state_duration(self.state, self.run.settings.sigmas_for_min_max)
            self.internal_duration.known = True
        if path is None:
            mine = ResponsePath()
            mine.path_duration = self.internal_duration.copy()
            mine.path_duration.known = self.internal_duration.known
        else:
            if self.is_send_path() and self.inquiry_context_subject == receiving_subject:
                return
            mine = path
            mine.path_duration.add(self.internal_duration)
        mine.nodes.append(self)
        mine.chance = self.chance * mine.chance
        if not self.resulting_waiting_time.known:
            mine.path_duration.known = False
        if self.parent is None:
            mine.triggered_subject = receiving_subject
            mine.response_message = message
            self.run.add_first_send_path(mine)
            return
        if (self.parent.parent is not None and self.is_receive_path()
                and receiving_subject != self.response_context_subject
                and not self.currently_in_inquiry_context_from(self.response_context_subject)
                and not mine.contains_receive_from(self.response_context_subject)
                and not mine.contains_send_to(self.response_context_subject)):
            trigger = mine.copy()
            trigger.correspondence_subject = self.response_context_subject
            trigger.inquiry_message = self.response_context_message
            trigger.triggered_subject = receiving_subject
            trigger.response_message = message
            self.run.add_trigger_path(trigger)
        self.parent.backtrace_and_register_first_send_and_trigger_path(mine, receiving_subject, message)

    def set_paths_with_trigger_used_to_unknown(self) -> bool:
        """In the first round, paths that used a trigger time are recalculated."""
        result = False
        for c in self.children.values():
            if not c.terminal and c.set_paths_with_trigger_used_to_unknown():
                result = True
                self.overall.known = False
        if self.used_trigger_path:
            result = True
            self.overall.known = False
            self.resulting_waiting_time.known = False
            self.internal_duration.known = False
        return result

    # ------------------------------------------------------------------ times including the subtrees

    def get_duration_including_subtrees(self) -> Distribution:
        if self.overall.known:
            return self.overall
        absolute = self.run.settings.use_absolute_min_max
        counts_waiting = self.parent is not None and self.parent.parent is not None
        internal = self.internal_duration

        self.overall = Distribution.known_zero()
        self.overall_waiting = Distribution.known_zero()
        self.overall_billed = Distribution.known_zero()
        self.internal_billed = Distribution.known_zero()
        self.vsm_main = Distribution.known_zero()
        self.vsm_secondary = Distribution.known_zero()
        self.vsm_waiting = Distribution.known_zero()
        self.overall.add(internal)
        if self.vsm_type == data.VSM_MAIN:
            self.vsm_main.add(internal)
        elif self.vsm_type == data.VSM_SECONDARY:
            self.vsm_secondary.add(internal)
        elif self.vsm_type == data.VSM_WAITING:
            self.vsm_waiting.add(internal)
        if self.parent is not None:
            if counts_waiting:
                self.overall.add(self.resulting_waiting_time)
                self.overall_waiting.add(self.resulting_waiting_time)
            self.overall.known = self.overall.known and self.resulting_waiting_time.known

        # element categories: the time in this state (with its waiting time, as in the overall duration)
        self.category_durations = {}
        self._own_category_duration = None
        if self.category_key:
            self._own_category_duration = Distribution.known_zero()
            self._own_category_duration.add(internal)
            if counts_waiting:
                self._own_category_duration.add(self.resulting_waiting_time)
            self.category_durations[self.category_key] = self._own_category_duration.copy()

        macro_has_root = self._macro is not None and self._macro.root is not None
        kind = self.state.kind
        if kind in (StateKind.DO, StateKind.SEND, StateKind.MACRO):
            if not macro_has_root:
                self.overall_billed.add(internal)
                self.internal_billed.add(internal)
            else:
                own = internal.copy()
                own.subtract(self._macro.root.overall)
                self.internal_billed.add(self._macro.root.overall_billed)
                self.internal_billed.add(own)
                self.overall_billed.add(self.internal_billed)
        elif kind is StateKind.RECEIVE:
            self._determine_internal_waiting_time(absolute)
            weight = data.chance(self.state, data.BILLED_WAITING_TIME)
            weight = jmax(0, jmin(1, weight if weight is not None else 0.0))
            if self.parent is not None:
                self.overall_billed.add_weighted(self.internal_waiting_time, weight)
                self.internal_billed.add_weighted(self.internal_waiting_time, weight)
                self.vsm_waiting.add_weighted(self.internal_waiting_time, weight)
            self.overall_billed.add_weighted(internal, weight)
            self.internal_billed.add_weighted(internal, weight)

        self.overall_cost = CostDistribution.of(self.internal_cost)
        if macro_has_root:
            self.overall_cost.add(self._macro.root.overall_cost)
        internal_min_cost = self.overall_cost.min
        internal_max_cost = self.overall_cost.max

        min_min = max_max = min_min_wait = max_max_wait = min_min_billed = max_max_billed = 0.0
        min_min_cost = max_max_cost = 0.0
        min_min_main = max_max_main = min_min_secondary = max_max_secondary = 0.0
        min_min_vsm_wait = max_max_vsm_wait = 0.0
        if self.children:
            first = True
            self.overall.begin_alternatives()
            self.overall_waiting.begin_alternatives()
            self.overall_billed.begin_alternatives()
            self.vsm_main.begin_alternatives()
            self.vsm_secondary.begin_alternatives()
            self.vsm_waiting.begin_alternatives()
            self.overall_cost.begin_alternatives()
            for category in self.category_durations.values():
                category.begin_alternatives()
            for c in self.children.values():
                d = c.get_duration_including_subtrees()
                self.overall.add_alternative(d, c.chance)
                self.overall_waiting.add_alternative(c.overall_waiting, c.chance)
                self.overall_billed.add_alternative(c.overall_billed, c.chance)
                self.vsm_main.add_alternative(c.vsm_main, c.chance)
                self.vsm_secondary.add_alternative(c.vsm_secondary, c.chance)
                self.vsm_waiting.add_alternative(c.vsm_waiting, c.chance)
                self.overall_cost.add_alternative(c.overall_cost, c.chance)
                self._add_category_alternatives_of(c)
                if absolute:
                    if first:
                        min_min, max_max = d.min, d.max
                        min_min_wait, max_max_wait = c.overall_waiting.min, c.overall_waiting.max
                        min_min_billed, max_max_billed = c.overall_billed.min, c.overall_billed.max
                        min_min_main, max_max_main = c.vsm_main.min, c.vsm_main.max
                        min_min_secondary, max_max_secondary = c.vsm_secondary.min, c.vsm_secondary.max
                        min_min_vsm_wait, max_max_vsm_wait = c.vsm_waiting.min, c.vsm_waiting.max
                        min_min_cost, max_max_cost = c.overall_cost.min, c.overall_cost.max
                        first = False
                    else:
                        min_min, max_max = jmin(min_min, d.min), jmax(max_max, d.max)
                        min_min_wait = jmin(min_min_wait, c.overall_waiting.min)
                        max_max_wait = jmax(max_max_wait, c.overall_waiting.max)
                        min_min_billed = jmin(min_min_billed, c.overall_billed.min)
                        max_max_billed = jmax(max_max_billed, c.overall_billed.max)
                        min_min_main = jmin(min_min_main, c.vsm_main.min)
                        max_max_main = jmax(max_max_main, c.vsm_main.max)
                        min_min_secondary = jmin(min_min_secondary, c.vsm_secondary.min)
                        max_max_secondary = jmax(max_max_secondary, c.vsm_secondary.max)
                        min_min_vsm_wait = jmin(min_min_vsm_wait, c.vsm_waiting.min)
                        max_max_vsm_wait = jmax(max_max_vsm_wait, c.vsm_waiting.max)
                        min_min_cost = jmin(min_min_cost, c.overall_cost.min)
                        max_max_cost = jmax(max_max_cost, c.overall_cost.max)
        if absolute:
            waiting = self.resulting_waiting_time
            if counts_waiting:
                self.overall.min = min_min + internal.min + waiting.min
                self.overall.max = max_max + internal.max + waiting.max
                self.overall_waiting.min = min_min_wait + waiting.min
                self.overall_waiting.max = max_max_wait + waiting.max
            else:
                self.overall.min = min_min + internal.min
                self.overall.max = max_max + internal.max
                self.overall_waiting.min = min_min_wait
                self.overall_waiting.max = max_max_wait
            self.overall_billed.min = min_min_billed + self.internal_billed.min
            self.overall_billed.max = max_max_billed + self.internal_billed.max
            # as in SiSi: only the VSM time of the state's own category gets absolute min/max
            if self.vsm_type == data.VSM_MAIN:
                self.vsm_main.min = min_min_main + internal.min
                self.vsm_main.max = max_max_main + internal.max
            elif self.vsm_type == data.VSM_SECONDARY:
                self.vsm_secondary.min = min_min_secondary + internal.min
                self.vsm_secondary.max = max_max_secondary + internal.max
            elif self.vsm_type == data.VSM_WAITING:
                self.vsm_waiting.min = min_min_vsm_wait + internal.min + waiting.min
                self.vsm_waiting.max = max_max_vsm_wait + internal.max + waiting.max
            self.overall_cost.min = min_min_cost + internal_min_cost
            self.overall_cost.max = max_max_cost + internal_max_cost
            if self.children:
                self._set_absolute_category_min_max()
        return self.overall

    def _add_category_alternatives_of(self, child: PathTree) -> None:
        for key, value in child.category_durations.items():
            mine = self.category_durations.get(key)
            if mine is None:
                mine = Distribution.known_zero()
                mine.begin_alternatives()
                self.category_durations[key] = mine
            mine.add_alternative(value, child.chance)

    def _set_absolute_category_min_max(self) -> None:
        for key, value in self.category_durations.items():
            first = True
            min_min = max_max = 0.0
            for c in self.children.values():
                d = c.category_durations.get(key)
                child_min = 0.0 if d is None else d.min
                child_max = 0.0 if d is None else d.max
                if first:
                    min_min, max_max = child_min, child_max
                    first = False
                else:
                    min_min, max_max = jmin(min_min, child_min), jmax(max_max, child_max)
            if key == self.category_key and self._own_category_duration is not None:
                value.min = min_min + self._own_category_duration.min
                value.max = max_max + self._own_category_duration.max
            else:
                value.min = min_min
                value.max = max_max

    def _determine_internal_waiting_time(self, absolute: bool) -> None:
        self.internal_waiting_time = Distribution()
        if self.parent is None or not self.children:
            return
        first = True
        min_min = max_max = 0.0
        for c in self.children.values():
            self.internal_waiting_time.add_alternative(c.resulting_waiting_time, c.chance)
            if absolute:
                if first:
                    min_min, max_max = c.resulting_waiting_time.min, c.resulting_waiting_time.max
                    first = False
                else:
                    min_min = jmin(min_min, c.resulting_waiting_time.min)
                    max_max = jmax(max_max, c.resulting_waiting_time.max)
        if absolute:
            self.internal_waiting_time.min = min_min
            self.internal_waiting_time.max = max_max

    # ------------------------------------------------------------------ end state chances

    def sum_up_chances_for_paths_to_end_state(self, chance_so_far: float, result: dict) -> None:
        if self.terminal:
            key = self.parent.state
            result[key] = result[key] + chance_so_far * self.chance if key in result else chance_so_far * self.chance
            return
        for c in self.children.values():
            c.sum_up_chances_for_paths_to_end_state(chance_so_far * self.chance, result)

    def max_depth(self) -> int:
        if self.terminal:
            return 0
        deepest = 0
        for c in self.children.values():
            deepest = max(deepest, c.max_depth())
        return 1 + deepest

    def size(self) -> int:
        return 1 + sum(c.size() for c in self.children.values())


def normal_upper_tail_chance(x: float) -> float:
    """Upper tail P(Z > x) of the standard normal distribution (Abramowitz/Stegun 26.2.17), as in SiSi."""
    abs_x = abs(x)
    result = 0.0
    if abs_x < 37:
        t = 1 / (1 + 0.2316419 * abs_x)
        polynomial = 1.330274429
        polynomial = -1.821255978 + t * polynomial
        polynomial = 1.781477937 + t * polynomial
        polynomial = -0.356563782 + t * polynomial
        polynomial = 0.31938153 + t * polynomial
        polynomial = t * polynomial
        density = math.exp(-abs_x * abs_x / 2) / math.sqrt(2 * 3.14159265358979)
        result = density * polynomial
    return 1 - result if x < 0 else result


def _choice_path_of(s: StateSnapshot) -> StateSnapshot | None:
    """The choice segment path a state is directly inside, if any."""
    c = s.containing_state
    return c if c is not None and c.kind is StateKind.CHOICE_SEGMENT_PATH else None


def _choice_paths(segment: StateSnapshot) -> list[StateSnapshot]:
    """The paths of a choice segment, in IRI order (an export does not keep Visio's list order)."""
    return [p for p in segment.inner_states if p.kind is StateKind.CHOICE_SEGMENT_PATH]


def _next_choice_path(path: StateSnapshot) -> StateSnapshot | None:
    segment = path.containing_state
    if segment is None:
        return None
    paths = _choice_paths(segment)
    i = paths.index(path) if path in paths else -1
    return paths[i + 1] if 0 <= i < len(paths) - 1 else None


def _is_guard_receive_state(s: StateSnapshot) -> bool:
    """Guard receive states are not classical waiting states."""
    return any(t.endswith("GuardReceiveState") for t in s.type_iris)


# ====================================================================== subjects

def _changed(before: float, after: float) -> bool:
    """Whether a time changed; "not a number" twice is no change, or two subjects would call each other forever."""
    return before != after and not (before != before and after != after)


class SubjectRun:
    """SiSi's view of one subject (or macro behavior): its path tree, the response, first-send and trigger paths it
    offers to the others, its waiting time until it is activated, and its results. Subjects and messages are matched
    by label, as in SiSi."""

    def __init__(self, name: str, iri: str, subject: SubjectSnapshot | None,
                 behavior: SubjectBehaviorSnapshot | None, is_interface: bool, simulation: Simulation):
        self.name = name
        self.iri = iri
        self.subject = subject
        self.behavior = behavior
        self.is_interface = is_interface
        self.settings = simulation.settings
        self.simulation = simulation
        self.root: PathTree | None = None
        self.root_valid = False
        # the paths exceeded the limits (see SiSiSettings.max_path_steps): not simulated, and reported as such
        self._too_many_paths = False
        self.start_state: StateSnapshot | None = None
        self.extending_subjects: list[SubjectRun] = []
        self._entry_state_extensions: list[StateSnapshot] = []
        self._additional_entry_paths: list[PathTree] = []
        self.response_objects: dict[str, dict[str, dict[str, ResponseObject]]] = {}
        self.first_send_paths: dict[str, dict[str, ResponseObject]] = {}
        self.trigger_paths: dict[str, dict[str, dict[str, dict[str, ResponseObject]]]] = {}
        self.waiting_until_activation = Distribution()
        self.waiting_until_activation_previous: Distribution | None = None
        self.sum_of_incoming_first_send_chances = 1.0
        self.previous_sum_of_incoming_first_send_chances = 0.0
        self.using_trigger = False
        self._activated_by_cache: dict[str, bool] = {}
        self.runtime_clear = False
        self._responses_clear = False
        self._first_sends_clear = False
        self._triggers_clear = False
        self.messages_sent_in_sbd: set[str] = set()
        self.messages_received_in_sbd: set[str] = set()
        self.states_in_tree: set[str] = set()
        self._visited_transitions: set[str] = set()
        self.end_state_chances: dict[StateSnapshot, float] = {}
        self.active_duration = Distribution()
        self.inactive_duration = Distribution()
        self.billed_duration = Distribution()
        self.cost_per_execution = CostDistribution()

    # ------------------------------------------------------------------ setting up

    def initialize_subject(self) -> None:
        if self.behavior is None:
            self.finding(Severity.WARNING, None, f"Warning! No SBD page found for subject: {self.name}")
            return
        self.start_state = self._find_start_state()
        if self.start_state is None:
            self.finding(Severity.WARNING, None, f"Warning! No Start State found in SBD of: {self.name}")
            return
        try:
            self._build_paths()
        except TooManyPathsError as e:
            self._too_many_paths = True
            self.root = None
            self.root_valid = False
            self._additional_entry_paths.clear()
            self.response_objects.clear()
            self.first_send_paths.clear()
            self.trigger_paths.clear()
            self.finding(Severity.ERROR, None, f"The behavior of {self.name} is not simulated: {e}. Fewer choices in a"
                         " row, or a smaller recursion depth, reduce the paths.")
            return
        self._compare_messages_sent_in_sid_and_sbd()
        self.try_to_calculate_all_response_paths()
        self.try_to_calculate_all_first_send_paths()
        self.try_to_calculate_all_trigger_paths(None)

    def _build_paths(self) -> None:
        self.root = PathTree.new_root(self, self.start_state)
        self.root_valid = self.root.initialize()
        if not self.root_valid:
            self.finding(Severity.ERROR, None, f"Could not find a route to an end state in SBD of: {self.name}")
            self._responses_clear = False
            self._first_sends_clear = False
            self._triggers_clear = False
            self.runtime_clear = False
        self._create_additional_entry_paths()

    def _find_start_state(self) -> StateSnapshot | None:
        initial = self.behavior.initial_state
        if initial is not None:
            return initial
        if self.subject is not None and self.subject.kind is SubjectKind.EXTENSION:
            for s in self.behavior.states:
                if s.kind is StateKind.REFERENCE and s.outgoing_transitions:
                    self._entry_state_extensions.append(s)
            if self._entry_state_extensions:
                return self._entry_state_extensions[0]
        for s in self.behavior.states:
            if s.kind is StateKind.REFERENCE and s.incoming_transitions:
                return s
        return None

    def _create_additional_entry_paths(self) -> None:
        for entry in self._entry_state_extensions:
            if entry != self.start_state:
                path = PathTree.new_root(self, entry)
                path.check_only = True
                path.initialize()
                self._additional_entry_paths.append(path)
            self.states_in_tree.add(entry.iri)

    def initialize_interface(self) -> None:
        """Interface subjects: no behavior; their answers come from the SimpleSim response definitions, if any."""
        self.runtime_clear = True
        self._responses_clear = True
        self._first_sends_clear = True
        self._triggers_clear = True
        if self.subject is None:
            return
        xml_text = self.subject.value(data.INTERFACE_RESPONSES)
        if xml_text is None or not xml_text.strip():
            return
        try:
            if "<!DOCTYPE" in xml_text.upper():
                raise ValueError("DOCTYPE is disallowed")
            root = ET.fromstring(xml_text)
        except (ET.ParseError, ValueError) as e:
            self.finding(Severity.WARNING, None, f"Warning! Interface subject: {self.name} - its response"
                         f" definition cannot be read: {e}")
            return
        if root.tag.rsplit("}", 1)[-1] != "responseObjects":
            return
        for entry in root:
            values = [trim("".join(field.itertext())) for field in entry]
            mean = _number(values[3]) if len(values) >= 8 else None
            deviation = _number(values[4]) if len(values) >= 8 else None
            chance = _number(values[7]) if len(values) >= 8 else None
            if mean is None or deviation is None or chance is None:
                self.finding(Severity.WARNING, None, f"Warning! Interface subject: {self.name} - skipped incomplete"
                             f" or non-numeric response definition: {', '.join(values)}")
                continue
            d = Distribution()
            d.mean = jmax(0, mean)
            d.standard_deviation = deviation
            min_ = _number(values[5])
            max_ = _number(values[6])
            d.min = d.mean if min_ is None else jmin(min_, d.mean)
            d.max = d.mean if max_ is None else jmax(max_, d.mean)
            d.known = True
            by_message = self.response_objects.setdefault(values[0], {}).setdefault(values[1], {})
            if values[2] in by_message:
                self.finding(Severity.WARNING, None, f"Warning! Found Double Defintion for Response to: {values[0]}"
                             f"'s message: {values[1]} with message: {values[2]}")
                continue
            r = ResponseObject(ResponseType.RESPONSE, self.simulation)
            r.chance = chance
            r.average_duration = d
            r.correspondence_subject = values[0]
            r.inquiry_message = values[1]
            r.response_message = values[2]
            by_message[values[2]] = r

    def _compare_messages_sent_in_sid_and_sbd(self) -> None:
        if self.subject is None:
            return
        sent_in_sid = list(dict.fromkeys(name_of(x.message_type) for x in self.subject.outgoing_message_exchanges
                                         if x.message_type is not None))
        received_in_sid = list(dict.fromkeys(name_of(x.message_type) for x in self.subject.incoming_message_exchanges
                                             if x.message_type is not None))
        sent_in_sbd = set(self.messages_sent_in_sbd)
        received_in_sbd = set(self.messages_received_in_sbd)
        self._collect_messages(self.behavior, sent_in_sbd, received_in_sbd, set())
        for m in sent_in_sid:
            if m not in sent_in_sbd:
                self.finding(Severity.WARNING, None, f"The message > {m} < is defined to be send in the SID but never"
                             " send in SBD")
        for m in received_in_sid:
            if m not in received_in_sbd:
                self.finding(Severity.WARNING, None, f"The message > {m} < is defined to be received in the SID but"
                             " never received in SBD")

    def _collect_messages(self, simulated: SubjectBehaviorSnapshot | None, sent: set[str], received: set[str],
                          seen: set[int]) -> None:
        """The messages sent and received in the behaviors of this subject except the simulated one (guards and macros,
        for example) and in those of the subjects extending it, read from the model: they may not be simulated yet, or
        never."""
        if id(self) in seen:
            return
        seen.add(id(self))
        for b in self.subject.behaviors:
            if b == simulated:
                continue
            sent.update(name_of(t.message_type) for t in b.transitions if t.is_send)
            received.update(name_of(t.message_type) for t in b.transitions if t.is_receive)
        for e in self.extending_subjects:
            e._collect_messages(None, sent, received, seen)

    # ------------------------------------------------------------------ registering paths

    def add_response_path(self, p: ResponsePath) -> None:
        by_message = self.response_objects.setdefault(p.correspondence_subject, {}).setdefault(p.inquiry_message, {})
        r = by_message.get(p.response_message)
        if r is None:
            r = ResponseObject(ResponseType.RESPONSE, self.simulation)
            r.correspondence_subject = p.correspondence_subject
            r.inquiry_message = p.inquiry_message
            r.response_message = p.response_message
            by_message[p.response_message] = r
        r.add_path_if_new(p)

    def add_first_send_path(self, p: ResponsePath) -> None:
        by_message = self.first_send_paths.setdefault(p.triggered_subject, {})
        r = by_message.get(p.response_message)
        if r is None:
            r = ResponseObject(ResponseType.FIRST_SEND, self.simulation)
            r.target_subject = p.triggered_subject
            r.response_message = p.response_message
            by_message[p.response_message] = r
        r.add_path_if_new(p)

    def add_trigger_path(self, p: ResponsePath) -> None:
        by_message = (self.trigger_paths.setdefault(p.correspondence_subject, {}).setdefault(p.inquiry_message, {})
                      .setdefault(p.triggered_subject, {}))
        r = by_message.get(p.response_message)
        if r is None:
            r = ResponseObject(ResponseType.TRIGGER, self.simulation)
            r.correspondence_subject = p.correspondence_subject
            r.target_subject = p.triggered_subject
            r.inquiry_message = p.inquiry_message
            r.response_message = p.response_message
            by_message[p.response_message] = r
        r.add_path_if_new(p)

    # ------------------------------------------------------------------ what this subject answers

    def response_object(self, sender: str, inquiry: str, response: str,
                        asked: set[SubjectRun] | None = None) -> ResponseObject | None:
        asked = asked or set()  # the subjects asked already, as subjects can extend each other in a circle
        asked.add(self)
        found = None
        by_subject = self.response_objects.get(sender)
        if by_subject is not None:
            if by_subject.get(inquiry) is not None:
                found = by_subject[inquiry].get(response)
        else:
            for e in self.extending_subjects:
                if e in asked:
                    continue
                found = e.response_object(sender, inquiry, response, asked)
                if found is not None:
                    break
        if found is not None:
            found.refresh_chance_from_paths()
        if found is None and self.is_interface:
            r = ResponseObject(ResponseType.RESPONSE, self.simulation)
            r.average_duration = Distribution.known_zero()  # SiSi's default response time of interfaces: 0
            r.chance = 1.0
            r.inquiry_message = inquiry
            r.response_message = response
            r.correspondence_subject = sender
            found = r
        return found

    def first_send_object(self, receiver: str, message: str,
                          asked: set[SubjectRun] | None = None) -> ResponseObject | None:
        asked = asked or set()  # the subjects asked already, as subjects can extend each other in a circle
        asked.add(self)
        result = None
        if receiver in self.first_send_paths:
            result = self.first_send_paths[receiver].get(message)
        elif self.is_interface:
            result = ResponseObject(ResponseType.FIRST_SEND, self.simulation)
            result.target_subject = receiver
            result.response_message = message
        else:
            for e in self.extending_subjects:
                if e in asked:
                    continue
                result = e.first_send_object(receiver, message, asked)
                if result is not None:
                    break
        if result is not None:
            result.refresh_chance_from_paths()
        return result

    def find_trigger_send_object(self, original_trigger: str, subject_asking_me: str, message: str,
                                 asked_in_path: list[SubjectRun] | None) -> ResponseObject | None:
        if asked_in_path is None:
            asked_in_path = []
        else:
            if original_trigger == self.name:
                return None
            if any(s.name == self.name for s in asked_in_path):
                return None
        asked_in_path.append(self)
        own = None
        incoming = None
        for by_subject_key, by_subject in self.trigger_paths.items():
            for by_inquiry_key, by_inquiry in by_subject.items():
                by_triggered = by_inquiry.get(subject_asking_me)
                if by_triggered is None or message not in by_triggered:
                    continue
                trigger = by_triggered[message]
                if by_subject_key == original_trigger:
                    if own is None:
                        own = self._summing()
                    trigger.try_to_calculate_chance_and_time()
                    own.integrate_as_alternative(trigger)
                else:
                    other = self.simulation.subject(by_subject_key)
                    if other is None:
                        continue
                    further = other.find_trigger_send_object(original_trigger, self.name, by_inquiry_key,
                                                             list(asked_in_path))
                    if further is not None:
                        further.set_all_paths_to_unknown_duration()
                        further.try_to_calculate_chance_and_time()
                        if own is None:
                            own = self._summing()
                        trigger.try_to_calculate_chance_and_time()
                        own.integrate_as_alternative(trigger)
                        if incoming is None:
                            incoming = self._summing()
                        incoming.integrate_as_alternative(further)
        result = own
        if incoming is not None:
            if result is None:
                result = incoming
            else:
                result.integrate_in_sequence(incoming)
        self._report_trigger_chance_above_100(own, subject_asking_me, message)
        self._report_trigger_chance_above_100(incoming, subject_asking_me, message)
        return result

    def _summing(self) -> ResponseObject:
        r = ResponseObject(ResponseType.TRIGGER, self.simulation)
        r.average_duration.known = True
        return r

    def _report_trigger_chance_above_100(self, summing: ResponseObject | None, receiver: str, message: str) -> None:
        if summing is None or summing.uncapped_chance_sum <= 1.000001:
            return
        self.finding(Severity.WARNING, None, f"Warning: the trigger paths in {self.name} that lead to the message >"
                     f" {message} < to {receiver} add up to {fixed(summing.uncapped_chance_sum * 100, 1)}%. They are"
                     " treated as alternatives and capped at 100% - check whether the paths really exclude each other"
                     " and whether their chances are right.")

    # ------------------------------------------------------------------ activation

    def sum_of_incoming_first_send_chances_without_influence_from(self, subject_name: str,
                                                                  checked: list[SubjectRun] | None) -> float:
        if subject_name == self.name:
            return 0.0
        if checked is None:
            checked = []
        elif any(s.name == self.name for s in checked):
            return 0.0
        checked.append(self)
        result = 0.0
        if self.root is not None and self.root.state is not None:
            if self.root.state.kind is StateKind.RECEIVE:
                for c in self.root.children.values():
                    if c.response_context_subject == subject_name:
                        continue
                    correspondence = self.simulation.subject(c.response_context_subject)
                    if correspondence is None:
                        continue
                    first_send = correspondence.first_send_object(self.name, c.response_context_message)
                    if first_send is not None:
                        result += first_send.chance * \
                            correspondence.sum_of_incoming_first_send_chances_without_influence_from(subject_name,
                                                                                                     checked)
            else:
                result = 1.0
        return result

    def activation_chance_seen_from(self, waiting_subject: str, checked: list[SubjectRun] | None) -> float:
        """The chance that this subject is activated at all, seen from a subject waiting for it."""
        if (waiting_subject == self.name or self.root is None or self.root.state is None
                or self.root.state.kind is not StateKind.RECEIVE):
            return 1.0
        if checked is None:
            checked = []
        elif any(s.name == self.name for s in checked):
            return 0.0
        checked.append(self)
        result = 0.0
        for c in self.root.children.values():
            if not c.is_receive_path():
                continue
            if c.response_context_subject == waiting_subject:
                result += 1
            else:
                sender = self.simulation.subject(c.response_context_subject)
                if sender is None:
                    continue
                first_send = sender.first_send_object(self.name, c.response_context_message)
                if first_send is not None:
                    result += first_send.chance * sender.activation_chance_seen_from(waiting_subject, list(checked))
        return jmin(1, result)

    def is_activated_by(self, subject_name: str, checked: list[SubjectRun] | None) -> bool:
        cached = self._activated_by_cache.get(subject_name)
        if cached is not None:
            return cached
        result = False
        if self.root is not None and self.root.state is not None and self.root.state.kind is StateKind.RECEIVE:
            go = True
            if checked is None:
                checked = []
            elif any(s.name == self.name for s in checked):
                go = False
            if go:
                checked.append(self)
                for c in self.root.children.values():
                    if not c.is_receive_path():
                        continue
                    if c.response_context_subject == subject_name:
                        result = True
                        self._activated_by_cache.setdefault(subject_name, True)
                        break
                    if (c.input_receive_correspondence is not None
                            and c.input_receive_correspondence.is_activated_by(subject_name, checked)):
                        result = True
                        self._activated_by_cache.setdefault(subject_name, True)
                        break
        self._activated_by_cache.setdefault(subject_name, False)
        return result

    # ------------------------------------------------------------------ calculating

    def try_to_calculate_all_paths(self) -> None:
        if self.root is not None:
            self.root.try_to_determine_tree_duration()

    def try_to_calculate_all_response_paths(self) -> None:
        for by_subject in list(self.response_objects.values()):
            for by_inquiry in list(by_subject.values()):
                for r in list(by_inquiry.values()):
                    r.try_to_calculate_chance_and_time()

    def try_to_calculate_all_first_send_paths(self) -> None:
        for by_receiver in list(self.first_send_paths.values()):
            for r in list(by_receiver.values()):
                previous = r.average_duration.mean
                r.try_to_calculate_chance_and_time()
                if _changed(previous, r.average_duration.mean):
                    target = self.simulation.subject(r.target_subject)
                    if target is not None and target is not self:
                        target.waiting_until_activation.known = False
                        target.try_to_calculate_all_first_send_paths()

    def try_to_calculate_all_trigger_paths(self, triggered_subjects: list[str] | None) -> None:
        if triggered_subjects is not None and self.name in triggered_subjects:
            return
        for by_subject in list(self.trigger_paths.values()):
            for by_inquiry in list(by_subject.values()):
                for by_triggered in list(by_inquiry.values()):
                    for r in list(by_triggered.values()):
                        previous = r.average_duration.mean
                        r.try_to_calculate_chance_and_time()
                        if _changed(previous, r.average_duration.mean):
                            target = self.simulation.subject(r.target_subject)
                            if target is not None and target.using_trigger:
                                if triggered_subjects is None:
                                    triggered_subjects = []
                                triggered_subjects.append(self.name)
                                target.try_to_calculate_all_trigger_paths(triggered_subjects)

    def active_duration_known(self) -> bool:
        if self.runtime_clear:
            return True
        if self.root is not None and self.root_valid:
            self.runtime_clear = self.root.overall.known
            return self.runtime_clear
        return False

    def all_trigger_paths_known(self) -> bool:
        if self.is_interface:
            self._triggers_clear = True
        if self._triggers_clear:
            return True
        for by_subject in self.trigger_paths.values():
            for by_inquiry in by_subject.values():
                for by_triggered in by_inquiry.values():
                    for r in by_triggered.values():
                        if not r.average_duration.known:
                            self._triggers_clear = False
                            return False
        self._triggers_clear = True
        return True

    def all_response_paths_known(self) -> bool:
        if self.is_interface:
            self._responses_clear = True
        if self._responses_clear:
            return True
        for by_subject in self.response_objects.values():
            for by_inquiry in by_subject.values():
                for r in by_inquiry.values():
                    if not r.average_duration.known:
                        return False
        self._responses_clear = True
        return True

    def all_first_send_paths_known(self) -> bool:
        if self._first_sends_clear:
            return True
        for by_receiver in self.first_send_paths.values():
            for r in by_receiver.values():
                if not r.average_duration.known:
                    return False
        return True

    # ------------------------------------------------------------------ results and the remaining checks

    def calculate_active_duration(self) -> None:
        if self.root is not None and self.root_valid:
            self.active_duration = self.root.get_duration_including_subtrees()
            self.inactive_duration = self.root.overall_waiting
            self.billed_duration = self.root.overall_billed
            self.cost_per_execution = self.root.overall_cost
            self.root.sum_up_chances_for_paths_to_end_state(1.0, self.end_state_chances)
            self._report_end_state_chances()

    def _report_end_state_chances(self) -> None:
        total = 0.0
        for state, chance in self.end_state_chances.items():
            total += chance
            if chance <= 0:
                label = state.label if state.label is not None else state.name
                self.finding(Severity.WARNING, state, f"Warning: 0% chance to reach end state: {label}(ID:"
                             f" {state.name}). -> Possible errors in process model!")
        if total < self.settings.warning_level_for_path_chances:
            self.finding(Severity.NOTE, None, f"Note: Sum of chances to reach an end states in subject {self.name}"
                         f" is: {double_to_string(total)} . -> This could be an indicator for errors if the behavior"
                         " is linear (should be close to 1,0) . However, if your behavior is cyclic, this is"
                         " relatively normal.")

    def check_all_states_and_transitions_in_a_path(self) -> None:
        """Every state and transition should lie on a valid path; group states are containers and do not count."""
        if self.behavior is None or self._too_many_paths:
            return
        in_tree = set(self._visited_transitions) | self.states_in_tree
        for p in self._additional_entry_paths:
            _collect_states(p, in_tree)
        for s in self.behavior.states:
            if s.kind is not StateKind.GROUP and s.iri not in in_tree:
                self.finding(Severity.WARNING, s, "shape: " + describe_state(s)[len("state: "):]
                             + " not in a valid path ")
        for t in self.behavior.transitions:
            if t.iri not in in_tree:
                self.finding(Severity.WARNING, t, "shape: " + describe_transition(t) + " not in a valid path ")

    def first_visit(self, transition: ElementSnapshot) -> bool:
        if transition.iri in self._visited_transitions:
            return False
        self._visited_transitions.add(transition.iri)
        return True

    def finding(self, severity: Severity, element: ElementSnapshot | None, message: str) -> None:
        self.simulation.report(severity, self.name, self.iri if element is None else element.iri, message)

    def macro(self, macro_behavior: SubjectBehaviorSnapshot, caller: StateSnapshot, path_length: int
              ) -> SubjectRun | None:
        return self.simulation.macro(macro_behavior, self, caller, path_length)

    def result(self) -> SubjectResult:
        chances: dict[str, float] = {}
        for state, chance in self.end_state_chances.items():
            chances[state.name] = chance
        category = "" if self.subject is None else category_name(self.simulation.category_key_of(self.subject))
        vsm: dict[str, str] = {}
        if self.subject is not None:
            for key, iri in (("subjectType", data.VSM_SUBJECT_TYPE), ("qualityRate", data.VSM_QUALITY_RATE),
                             ("processQuantity", data.VSM_PROCESS_QUANTITY), ("availability", data.VSM_AVAILABILITY),
                             ("inventory", data.VSM_INVENTORY)):
                value = self.subject.value(iri)
                if value is not None:
                    vsm[key] = value
        zero = TimeStats.ZERO  # type: ignore[attr-defined]
        if self.root is None or not self.root_valid:
            return SubjectResult(self.name, self.iri, False, zero, zero, zero, zero, CostStats.ZERO,  # type: ignore
                                 zero, zero, zero, category, (), vsm, self.all_response_paths_known(),
                                 self.all_first_send_paths_known(), chances, 0.0, 0, 0)
        return SubjectResult(self.name, self.iri, True, self.active_duration.to_stats(),
                             self.inactive_duration.to_stats(), self.waiting_until_activation.to_stats(),
                             self.billed_duration.to_stats(), self.cost_per_execution.to_stats(),
                             self.root.vsm_main.to_stats(), self.root.vsm_secondary.to_stats(),
                             self.root.vsm_waiting.to_stats(), category,
                             tuple(group_category_times(self.root.category_durations)), vsm,
                             self.all_response_paths_known(), self.all_first_send_paths_known(), chances,
                             stream_sum(chances.values()), self.root.size(), self.root.max_depth())


class MacroRun(SubjectRun):
    """The simulation of a macro behavior; macro states add its time to their own."""

    def __init__(self, macro: SubjectBehaviorSnapshot, simulation: Simulation):
        super().__init__(name_of(macro), macro.iri, None, macro, False, simulation)


def is_interface_kind(kind: SubjectKind) -> bool:
    return kind in (SubjectKind.INTERFACE, SubjectKind.GROUP)


def _collect_states(p: PathTree, into: set[str]) -> None:
    if p.state is not None and p.children:
        into.add(p.state.iri)
    for c in p.children.values():
        _collect_states(c, into)


def _number(text: str) -> float | None:
    return parse_double(text.replace(",", "."))


# ====================================================================== the simulation

def category_name(key: str) -> str:
    i = key.find("|")
    return "" if i < 0 else key[i + 1:]


def group_category_times(by_key: dict[str, Distribution]) -> list[CategoryTime]:
    """Category times grouped by category name: total, and do, send and receive states (as SiSi groups them)."""
    groups: dict[str, list[Distribution]] = {}
    names: dict[str, str] = {}
    for key, time in by_key.items():
        _add_category_time(groups, names, key, time)
    return [CategoryTime(names[k], g[0].to_stats(), g[1].to_stats(), g[2].to_stats(), g[3].to_stats())
            for k, g in groups.items()]


def _add_category_time(groups: dict[str, list[Distribution]], names: dict[str, str], key: str,
                       time: Distribution) -> None:
    i = key.find("|")
    if i < 0:
        return
    element_type = key[:i]
    name = trim(key[i + 1:])
    group_key = name.lower()
    g = groups.get(group_key)
    if g is None:
        g = groups[group_key] = [Distribution.known_zero() for _ in range(4)]
    names.setdefault(group_key, name)
    g[0].add(time)
    if element_type == "DoState":
        g[1].add(time)
    elif element_type == "SendState":
        g[2].add(time)
    elif element_type == "ReceiveState":
        g[3].add(time)


class TooManyPathsError(Exception):
    """Raised while building a behavior's paths when they exceed the limits."""


class Simulation:
    """One SiSi run over a process model: sets up the subjects, then recalculates them until all times are known,
    then reports."""

    def __init__(self, model: ProcessSnapshot, settings: SiSiSettings,
                 label_of: Callable[[str], str | None] | None = None):
        self.model = model
        self.settings = settings
        self.error_report_run = False
        # the findings, each once (the first time it is found decides its section)
        self._findings: dict[tuple[Severity, str, str, str], Finding] = {}
        # the section findings go to: the phase of the run
        self._section = Section.CONSTRUCTION
        # how often the subjects were worked through to determine the times (for the log)
        self._iterations = 0
        self._internal_subjects: dict[str, SubjectRun] = {}
        self._interface_subjects: dict[str, SubjectRun] = {}
        self._macro_runs: list[SubjectRun] = []
        self._macros: dict[str, MacroRun] = {}
        self._macros_in_progress: set[str] = set()
        self._transmission_times: dict[str, Distribution] = {}
        self._runs_by_behavior: dict[str, SubjectRun] = {}
        self._label_of = label_of or (lambda iri: None)
        self._message_categories: dict[str, list] = {}
        self._path_steps = 0  # the steps of all paths built so far
        self.caller_path_length = 0  # while a macro is set up: the length of the path to the state calling it

    def category_key_of(self, e: ElementSnapshot) -> str:
        """SiSi's category key of an element, "element type|category name": the ALPS exporter types a categorized
        element with a class of the model named <ElementType>_Category_<ID>, labelled with the category's name."""
        for type_iri in sorted(e.type_iris):
            local = type_iri[max(type_iri.rfind("#"), type_iri.rfind("/")) + 1:]
            i = local.find("_Category_")
            if i > 0:
                label = self._label_of(type_iri)
                name = label if label is not None else local[i + len("_Category_"):]
                return local[:i] + "|" + trim(name)
        return ""

    def run(self) -> SimulationResult:
        for m in self.model.message_specifications:
            self._read_transmission_time(m)
        # create all runs first, so subjects can find the subjects extending them
        runs: dict[SubjectSnapshot, SubjectRun] = {}
        for s in self.model.subjects:
            name = name_of(s)
            behavior = s.base_behavior if s.base_behavior is not None else (s.behaviors[0] if s.behaviors else None)
            interface = is_interface_kind(s.kind)
            runs[s] = SubjectRun(name, s.iri, s, None if interface else behavior, interface, self)
        for s, run in runs.items():
            if s.extended_subject is not None and s.extended_subject in runs:
                runs[s.extended_subject].extending_subjects.append(run)

        order: list[SubjectRun] = []
        for run in runs.values():
            if run.is_interface:
                run.initialize_interface()
                self._register(self._interface_subjects, run)
            else:
                as_macro = None if run.behavior is None else self._macros.get(run.behavior.iri)
                if as_macro is not None:
                    # the behavior already ran as a called macro: use that run for the subject too
                    self._register(self._internal_subjects, as_macro)
                    order.append(as_macro)
                    continue
                run.initialize_subject()
                self._register(self._internal_subjects, run)
                order.append(run)
                if run.behavior is not None:
                    self._runs_by_behavior[run.behavior.iri] = run
        self._section = Section.ADDITIONAL
        self._report_guard_behaviors(order)
        self._reiterate()
        results = [run.result() for run in order]
        result = SimulationResult(tuple(results), tuple(self._findings.values()),
                                  self._value_stream_summary(results), self.settings)
        if log.isEnabledFor(logging.DEBUG):
            for r in results:
                log.debug("SiSi subject %s: path tree of %s nodes, %s deep; active duration %s; end-state chances add"
                          " up to %s", r.name, r.path_tree_size, r.path_tree_depth, r.active_duration,
                          r.sum_of_end_state_chances)
            for f in result.findings:
                log.debug("SiSi finding %s %s", f.section.name, f)
        log.debug("SiSi worked through the subjects %s time(s) to determine the times", self._iterations)
        return result

    def _report_guard_behaviors(self, subjects: list[SubjectRun]) -> None:
        guard_found = False
        for s in subjects:
            if s.subject is None:
                continue
            if s.subject.kind is SubjectKind.GUARD_EXTENSION:
                guard_found = True
                s.finding(Severity.NOTE, None, f"Note: {s.name} is a guard behavior. Its runtime (once it is"
                          " triggered) is listed separately, but it is not part of the runtime of the guarded"
                          " subject.")
            elif s.subject.kind is SubjectKind.EXTENSION:
                s.finding(Severity.NOTE, None, f"Note: {s.name} is an extension behavior. It is checked from all its"
                          " entry points (state extensions with outgoing transitions), but its runtime is not"
                          " meaningful. For a simulation, change the base behavior instead.")
            if s.subject.kind is SubjectKind.GUARD_EXTENSION:
                continue
            for b in s.subject.behaviors:
                # guards of a guard extension are reported there, even if the extended subject lists them too
                if b.kind is BehaviorKind.GUARD and b.subject == s.subject:
                    guard_found = True
                    s.finding(Severity.NOTE, None, f"Note: {name_of(b)} is a guard behavior of {s.name}. Its runtime is"
                              " not part of the runtime of the subject.")
        if guard_found:
            self.report(Severity.WARNING, "", "", "Warning: the model contains guard behaviors (interrupts"
                        " at an unknown point in time). SimpleSim does not consider them in the runtimes -"
                        " with guards the calculated runtimes are debatable.")

    def _register(self, into: dict[str, SubjectRun], run: SubjectRun) -> None:
        if run.name in into:
            self.report(Severity.WARNING, run.name, run.iri, f'The subject name "{run.name}" seems to exist'
                        " multiple times within your model.  This does cause problems for model check and"
                        " simulation.")
            return
        into[run.name] = run

    def _reiterate(self) -> None:
        internal = list(self._internal_subjects.values()) + self._macro_runs
        number_of_subjects = len(self._internal_subjects) + len(self._interface_subjects)
        all_known = False
        for i in range(number_of_subjects + 4):
            self._iterations = i + 1
            all_known = True
            for s in internal:
                if not s.all_response_paths_known():
                    all_known = False
                    s.try_to_calculate_all_response_paths()
                if not s.all_first_send_paths_known():
                    all_known = False
                    s.try_to_calculate_all_first_send_paths()
                if i == 1 and s.root is not None:
                    s.root.set_paths_with_trigger_used_to_unknown()
                if not s.all_trigger_paths_known():
                    s.runtime_clear = False
                    all_known = False
                    s.try_to_calculate_all_trigger_paths(None)
                if not s.active_duration_known() or not s.waiting_until_activation.known:
                    all_known = False
                    s.try_to_calculate_all_paths()
            if all_known:
                break
        self.error_report_run = True
        for s in internal:
            s.check_all_states_and_transitions_in_a_path()
            if not all_known:
                if not s.all_response_paths_known():
                    s.try_to_calculate_all_response_paths()
                    if not s.all_first_send_paths_known():
                        all_known = False
                if not s.all_first_send_paths_known():
                    all_known = False
                    s.try_to_calculate_all_first_send_paths()
                if not s.all_trigger_paths_known():
                    all_known = False
                    s.try_to_calculate_all_trigger_paths(None)
                if not s.active_duration_known() or not s.waiting_until_activation.known:
                    all_known = False
                    s.try_to_calculate_all_paths()
                if all_known:
                    break
        self._section = Section.RUNTIME_CHANCE
        for s in internal:
            s.calculate_active_duration()
        self.error_report_run = False

    def _read_transmission_time(self, m: MessageSpecificationSnapshot) -> None:
        d = data.transmission_duration(m, self.settings.sigmas_for_min_max)
        name = name_of(m)
        existing = self._transmission_times.get(name)
        if existing is None:
            self._transmission_times[name] = d
            key = self.category_key_of(m)
            if key:
                cat = category_name(key)
                group = self._message_categories.get(cat.lower())
                if group is None:
                    group = self._message_categories[cat.lower()] = [cat, 0, Distribution.known_zero()]
                group[2].add(d)
                group[1] += 1
        elif (existing.mean != d.mean or existing.standard_deviation != d.standard_deviation
              or existing.min != d.min or existing.max != d.max):
            self.report(Severity.WARNING, "", m.iri, f"Warning: the message label > {name} < exists several"
                        " times with different transmission times. SimpleSim uses the time of the first one"
                        " found for all of them. Rename the messages to distinguish them.")

    def _value_stream_summary(self, results: list[SubjectResult]) -> ValueStreamSummary:
        mean = min_ = max_ = conv_in = conv_ex = info_in = info_ex = 0.0
        for m in self.model.message_specifications:
            d = data.transmission_duration(m, self.settings.sigmas_for_min_max)
            mean += d.mean
            min_ += d.min
            max_ += d.max
            vsm_type = trim(m.value(data.VSM_MESSAGE_TYPE) or "")
            if vsm_type == "Conveyance Time (internal)":
                conv_in += d.mean
            elif vsm_type == "Conveyance Time (external)":
                conv_ex += d.mean
            elif vsm_type == "Information Flow (internal)":
                info_in += d.mean
            elif vsm_type == "Information Flow (external)":
                info_ex += d.mean
        main, secondary, waiting = Distribution.known_zero(), Distribution.known_zero(), Distribution.known_zero()
        for r in results:
            if not r.simulated:
                continue
            _add_sums(main, r.vsm_main_processing)
            _add_sums(secondary, r.vsm_secondary_processing)
            _add_sums(waiting, r.vsm_waiting)
        process: dict[str, list[Distribution]] = {}
        names: dict[str, str] = {}
        for run in self._internal_subjects.values():
            if run.root is None or not run.root_valid:
                continue
            for key, time in run.root.category_durations.items():
                _add_category_time(process, names, key, time)
        process_categories = tuple(CategoryTime(names[k], g[0].to_stats(), g[1].to_stats(), g[2].to_stats(),
                                                g[3].to_stats()) for k, g in process.items())
        message_categories = tuple(MessageCategoryTime(g[0], g[1], g[2].to_stats())
                                   for g in self._message_categories.values())
        transmission = Distribution.known_zero()
        transmission.mean = mean
        transmission.min = min_
        transmission.max = max_
        return ValueStreamSummary(transmission.to_stats(), _nanos(conv_in), _nanos(conv_ex), _nanos(info_in),
                                  _nanos(info_ex), main.to_stats(), secondary.to_stats(), waiting.to_stats(),
                                  message_categories, process_categories)

    def count_path_step(self, length: int) -> None:
        """Counts a step of a path, ``length`` steps from its start."""
        if length > MAXIMUM_PATH_LENGTH:
            raise TooManyPathsError(f"a path has more than {MAXIMUM_PATH_LENGTH} steps")
        if self._path_steps >= self.settings.max_path_steps:
            raise TooManyPathsError(f"the paths of the model have more than {self.settings.max_path_steps} steps in"
                                    " total")
        self._path_steps += 1

    def transmission_time(self, message_name: str) -> Distribution | None:
        return self._transmission_times.get(message_name)

    def subject(self, name: str) -> SubjectRun | None:
        s = self._internal_subjects.get(name)
        return s if s is not None else self._interface_subjects.get(name)

    def report(self, severity: Severity, subject: str, element_iri: str, message: str) -> None:
        """Records a finding in the current section, unless the same finding was recorded before."""
        key = (severity, subject, element_iri, message)
        if key not in self._findings:
            self._findings[key] = Finding(self._section, severity, subject, element_iri, message)

    def macro(self, macro: SubjectBehaviorSnapshot, caller: SubjectRun, calling_state: StateSnapshot,
              path_length: int) -> SubjectRun | None:
        """The run of a macro behavior, set up once; None for a macro that (indirectly) calls itself."""
        done = self._macros.get(macro.iri)
        if done is not None:
            return done
        of_subject = self._runs_by_behavior.get(macro.iri)
        if of_subject is not None and of_subject.root is not None:
            return of_subject
        if macro.iri in self._macros_in_progress:
            caller.finding(Severity.WARNING, calling_state, describe_state(calling_state) + " - the macro "
                           + macro.name + " calls itself; its time is not counted again")
            return None
        self._macros_in_progress.add(macro.iri)
        run = MacroRun(macro, self)
        outer, self.caller_path_length = self.caller_path_length, path_length
        run.initialize_subject()
        self.caller_path_length = outer
        self._macros_in_progress.discard(macro.iri)
        self._macros[macro.iri] = run
        self._macro_runs.append(run)
        return run


def _add_sums(total: Distribution, t: TimeStats) -> None:
    """Adds mean, min and max (SiSi adds up the subjects' values without a deviation)."""
    total.mean += t.mean_nanos / _NANOS_PER_DAY
    total.min += t.min_nanos / _NANOS_PER_DAY
    total.max += t.max_nanos / _NANOS_PER_DAY


def _nanos(days: float) -> int:
    return jround(days * _NANOS_PER_DAY)
