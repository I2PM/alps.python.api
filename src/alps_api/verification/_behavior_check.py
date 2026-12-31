"""Compares one behavior of X with the behavior of the subject of Y that implements it, or a macro or guard of X with the
one of Y that implements it (rules B1 to B28 and H1 to H10; the Java module's BehaviorCheck). What a macro called by Y
does inside is a detail of the state that calls it.

In a set of numbers of states the order does not count; where it matters (which finding comes first, which run is the
example), the numbers are taken in ascending order.
"""

from __future__ import annotations

import re
from collections.abc import Callable, Collection, Iterable, Mapping, Sequence
from enum import Enum
from typing import NamedTuple

from ..elements import AlpsTransitionType, StateKind, TransitionKind
from ..vocab import Alps, StandardPass
from ._additional_guards import AdditionalGuards
from ._context import Context
from ._edge import Edge, bits_of, demanded, describe, implements_transition, names_of, origins_of
from ._exchange import Exchange, ExchangeType
from ._flow import Failure, FailureKind, Flow, Remember, Step, never, nothing
from ._guard import Guard, all_guards_of, first_state, guards_of, read, with_macros
from ._joint_check import JointCheck
from ._messages import Match
from ._names import joined, quoted, strip
from ._segments import Path, Segments
from ._situations import Place, Situation, Situations
from ._views import Element, State, Subject, SubjectBehavior, Transition
from .results import Mode, Severity

#: Groups larger than this would take too long to check.
_MAX_GROUP = 12
#: More situations in one choice segment are not checked.
_MAX_SITUATIONS = 100_000
_NO_LIMIT = 2**31 - 1
_INTEGER = re.compile(r"[+-]?[0-9]+")
_NONE = AlpsTransitionType.NONE


class _Interrupter(NamedTuple):
    """Something that can interrupt this macro or guard (B24): a guard, or a timeout or cancellation of the state that
    calls the macro. ``permitted``: whether X allows that too; ``restarts``: whether the macro is always called again
    afterwards."""

    name: str
    permitted: bool
    restarts: bool


class _Limited(NamedTuple):
    """A guard that is limited to certain states and may name some inside this macro or guard (B24). ``in_x``: the guards
    of X it implements that can interrupt here; ``permitted``: whether what X allows is not known."""

    guard: Guard
    in_x: tuple[Guard, ...]
    permitted: bool
    restarts: bool


class BehaviorCheck:
    def __init__(self, context: Context, implementers: Mapping[str, list[Subject]], x_exchanges: list[Exchange],
                 x_subject: Subject, parts: Sequence[Subject], x_behavior: SubjectBehavior,
                 y_behaviors: Sequence[SubjectBehavior]):
        """``parts`` are the subjects of Y that share the behavior of X, with their behaviors: normally only one
        (S11)."""
        self._context = context
        # IRI of a subject of X to the subjects and groups of Y that may be the partner of a message in its place
        self._implementers = implementers
        self._x_exchanges = x_exchanges
        self._x_subject = x_subject
        self._y_subject = parts[0]
        self._x_behavior = x_behavior
        self._y_behavior = y_behaviors[0]
        self.parts = list(parts)
        self._y_behaviors = list(y_behaviors)

        self._flow = Flow()
        self._y_states: list[State] = []
        self._number: dict[State, int] = {}
        # the number in ``parts`` of the subject each state of Y belongs to
        self._part_of: dict[int, int] = {}
        # IRI of a state of X to the numbers of the states of Y that implement it
        self._impl: dict[str, set[int]] = {}
        self.x_states: dict[str, State] = {}
        # states of X that mean the same as another one, which stands for all of them: returns to origin (a macro has
        # only one outcome) and references to the same state
        self._stands_for: dict[State, State] = {}
        # the names of the numbers in the flow that stand for guards
        self._guard_names: dict[int, str] = {}
        # whether the behavior of Y is itself only a specification, which leaves something open (C2)
        self._open = False
        # the transitions of groups in an abstract behavior of Y, to the gaps in the flow that stand for them
        self._gaps: dict[Transition, int] = {}
        # The choice segments of both behaviors. In Y, a state in a path has one number for every situation of the other
        # paths.
        self._x_segments = Segments.of(x_behavior)
        self._y_segments = Segments.of(self._y_behavior)
        # only when a path of X is compared with one of Y: these two (H4)
        self._x_path: Path | None = None
        self._y_path: Path | None = None
        # where a run can be right after a transition that lies in a path
        self._after_in_path: dict[Transition, set[int]] = {}
        # the flattened choice segments of Y (without those inside others), and the situation each of their numbers
        # stands for
        self._situations: dict[State, Situations] = {}
        self._situation_of: dict[int, Situation] = {}
        # numbers of states in a segment that no run has reached so far
        self._unreached: set[int] = set()
        # the guards of Y that do not always return, those of X they implement, and the numbers that stand for them
        self._y_guards: dict[Guard, tuple[Guard, ...]] = {}
        # guards that implement one of X that cannot be checked
        self._unknown_guards: set[Guard] = set()
        self._guard_of: dict[int, Guard] = {}
        self._interrupters: list[_Interrupter] = []
        self._limited: list[_Limited] = []
        # the numbers that stand for an interruption after which this macro or guard is not continued
        self._abandoned: set[int] = set()
        # when paths are compared, the check of the whole behavior
        self._top = self
        # whether something only Y has can end a segment around the compared paths
        self._interrupted_above = False
        # the states of X that stand for all with the same meaning, by their target ("" for a return)
        self._first_of_its_kind: dict[str, State] = {}
        # numbers in the flow for "a path was just finished", where the run is in no state
        self._between: set[int] = set()
        self.edges: list[Edge] = []
        # states of X that Y may leave out and does: optional ones and messages between merged subjects
        self._left_out: dict[str, None] = {}
        # states of X that may come first in Y, because nothing in X has to come before them
        self._may_come_first: set[str] = set()

    @classmethod
    def _of_path(cls, whole: BehaviorCheck, x_path: Path, y_path: Path, part: Subject) -> BehaviorCheck:
        """Compares one path of a choice segment of X with the one of Y that implements it."""
        check = cls(whole._context, whole._implementers, whole._x_exchanges, whole._x_subject, [part],
                    whole._x_behavior, [whole._y_behavior])
        check._x_path = x_path
        check._y_path = y_path
        check._top = whole._top
        return check

    def run(self) -> None:
        key = (self._x_subject.iri, self._y_subject.iri, self._x_behavior.iri, self._y_behavior.iri,
               tuple(self._interrupters),
               tuple((i.guard.behavior.iri, i.permitted, i.restarts, tuple(x.behavior.iri for x in i.in_x))
                     for i in self._limited))
        if key in self._context.compared:
            return
        self._context.compared.add(key)
        supported = self._is_supported(self._x_behavior, True)
        if not self._read_y() or not supported or not self._read_x():
            return
        if not self._x_behavior.is_provided and not self._y_behavior.is_provided and not self._read_guards():
            return
        self._read_interrupters()
        if self._open:
            self._read_gaps()
        self._check_rules()
        self._check_segments()

    def _check_rules(self) -> None:
        self._check_states()
        self._check_merged_states()
        self._contract_left_out()
        self._check_exits()
        self._check_finalized_states()
        self._check_triggers()
        self._check_precedences()
        self._check_group_origins()
        self._check_final_transitions()
        self._check_flow_restrictors()
        self._check_reachability()
        self._check_macros()

    # ---------------------------------------------------------------- several subjects of Y for one of X

    def run_together(self, y_exchanges: list[Exchange]) -> None:
        """Compares a behavior of X with what several subjects of Y do together (S11)."""
        context = self._context
        supported = self._is_supported(self._x_behavior, True)
        for part, behavior in zip(self.parts, self._y_behaviors):
            supported &= self._is_supported_part(part, behavior)
        start = f"The behavior of {quoted(self._x_subject)} is split up over {self.who()}, but "
        for b in self._y_behaviors:
            if self._is_open(b):
                context.not_supported(False, b, f"{start}{quoted(b)} leaves something open itself. This is not"
                                                " supported yet.")
                supported = False
        if supported:
            self._check_segments_together()
        for b in (self._x_behavior, *self._y_behaviors):
            if not Segments.of(b).is_empty:
                context.not_supported(b is self._x_behavior, b, f"{start}{quoted(b)} uses choice segments. This is not"
                                                                " supported yet.")
                supported = False
        if not supported or not self._read_y() or not self._read_x():
            return
        for part, behavior in zip(self.parts, self._y_behaviors):
            AdditionalGuards(context, self._x_subject, self._x_behavior, ()).check(
                behavior, self._guards(part, behavior, False))
        self._check_states()
        self._check_merged_states()
        self._contract_left_out()
        self._check_exits()
        self._check_finalized_states()
        self._check_final_transitions()
        self._check_macros()
        JointCheck(context, self, _Parts(self, y_exchanges)).run()

    def _is_supported_part(self, part: Subject, behavior: SubjectBehavior) -> bool:
        """Whether everything that the parts tell each other is visible in their behaviors."""
        context = self._context
        who = f"The behavior of {quoted(self._x_subject)} was not checked: "
        if part.related(StandardPass.hasInputPoolConstraint):
            context.not_supported(False, part, f"{who}{quoted(part)} limits its input pool.")
            return False
        for b in guards_of(part, context.y):
            if self._is_supported(b, False) and read(b).always_returns and not self._talks_to_others(b, part):
                continue
            context.not_supported(False, b, f"{who}the guard {quoted(b)} of {quoted(part)}, which is only a part of it,"
                                            " can change what the parts do together.")
            return False
        for s in behavior.all_states:
            if s.macro_behavior is not None and self._talks_to_others(s.macro_behavior, part):
                context.not_supported(False, s, f"{who}the macro that {quoted(s)} calls exchanges messages with another"
                                                " part of it.")
                return False
        return True

    def _talks_to_others(self, b: SubjectBehavior, part: Subject) -> bool:
        partners = [t.partner for t in b.transitions if t.partner is not None]
        if any(p is not part and (p is s or p in s.content) for s in partners for p in self.parts):
            return True
        macros = [s.macro_behavior for s in b.all_states if s.macro_behavior is not None and s.macro_behavior is not b]
        return any(t.partner is not None and t.partner is not part and t.partner in self.parts
                   for m in macros for t in m.transitions)

    def who(self) -> str:
        """The subjects of Y, for texts."""
        return joined(self.parts)

    def number(self, y: State) -> int:
        return self._number[y]

    def may_come_first(self, x: State) -> bool:
        return x.iri in self._may_come_first

    def state(self, node: int) -> State:
        return self._y_states[node]

    def _states(self, ys: Iterable[int]) -> dict[State, None]:
        """The states of Y with these numbers."""
        return dict.fromkeys(self._y_states[y] for y in sorted(ys))

    # ---------------------------------------------------------------- reading

    def _is_supported(self, behavior: SubjectBehavior, spec: bool) -> bool:
        context = self._context
        guard = behavior.is_guard
        kinds: set[str] = set()
        for s in behavior.all_states:
            if s.kind in (StateKind.CHOICE_SEGMENT, StateKind.CHOICE_SEGMENT_PATH):
                if guard:
                    kinds.add("choice segments in a guard")
            elif s.kind is StateKind.REFERENCE:
                if not guard:
                    kinds.add("state references")
                elif s.referenced_state is None:
                    kinds.add("references to a state that is not available")
                elif s.outgoing_transitions:
                    kinds.add("state references with exits")
            elif s.is_return:
                if not behavior.is_provided:
                    kinds.add("a return to origin outside of a macro or guard")
            elif s.kind is StateKind.PLACEHOLDER and not spec and guard:
                kinds.add("placeholders in a guard of the implementing model")
        own = frozenset(behavior.all_states)
        for s in behavior.all_states:
            if s.kind is StateKind.GROUP and s in s.within:
                context.not_supported(spec, s, f"The group {quoted(s)} contains itself.")
                return False
        transitions = dict.fromkeys(behavior.transitions)
        for s in behavior.all_states:
            for t in s.outgoing_transitions:
                if t.source is not s:
                    context.not_supported(spec, t, f"The transition {quoted(t)} has more than one origin.")
                    return False
                transitions[t] = None
        for t in transitions:
            if t.source is None or t.target is None:
                context.not_supported(spec, t, f"The transition {quoted(t)} has no origin or no target.")
                return False
            if t.source not in own or t.target not in own:
                context.not_supported(spec, t, f"The transition {quoted(t)} leaves its behavior.")
                return False
            if not spec and guard and _is_loose(t):
                kinds.add("trigger, precedence or group transitions in a guard of the implementing model")
        first = first_state(behavior) if guard else behavior.initial_state
        if first is None and (guard or not spec and not self._is_open(behavior)):
            context.not_supported(spec, behavior, f"The behavior {quoted(behavior)} has no initial state.")
            return False
        segments = Segments.of(behavior)
        is_open = not guard and (spec or self._is_open(behavior))
        if not spec and is_open and not segments.is_empty:
            unclear = any(s.kind is StateKind.PLACEHOLDER and segments.path_of(s) is not None
                          for s in behavior.all_states)
            unclear = unclear or any(s.kind is StateKind.CHOICE_SEGMENT or segments.path_of(s) is not None
                                     for t in behavior.transitions if _is_of_group(t)
                                     for s in (*_source(t).member_states, *_target(t).member_states))
            if unclear:
                kinds.add("choice segments with placeholders or transitions of groups")
        if spec:
            for t in behavior.transitions:
                if (t.alps_type is AlpsTransitionType.FLOW_RESTRICTOR and segments.is_inside(t)
                        and segments.path_of(_source(t)) is not segments.path_of(_target(t))):
                    kinds.add("flow restrictors between a path of a choice segment and other states")
        problems = [p for p in segments.problems if not is_open or not p.incomplete]
        for p in problems:
            context.add("H6", Severity.SPECIFICATION_ERROR if spec else Severity.ERROR, p.element if spec else None,
                        None if spec else p.element, p.message)
        if problems:
            return False
        if not kinds:
            return True
        context.not_supported(spec, behavior, f"The behavior {quoted(behavior)} uses {', '.join(sorted(kinds))}, which"
                                              " are not supported yet. Its behavior rules were not checked.")
        return False

    def _is_open(self, b: SubjectBehavior) -> bool:
        """Whether a behavior of Y is only a specification itself."""
        # a guard is no behavior of a part, but then the question does not come up
        return (self.parts[self._y_behaviors.index(b)].is_abstract or any(_is_loose(t) for t in b.transitions)
                or any(s.kind is StateKind.PLACEHOLDER for s in b.all_states))

    def _read_gaps(self) -> None:
        """Adds what a behavior of Y leaves open: transitions of groups, placeholders, states where it does not say how
        to go on, and a start that is not given."""
        flow = self._flow
        count = len(self._y_states)
        entered = {n for y in range(count) for n in flow.next(y)}
        for t in list(self._gaps):
            gap = self._add_gap(_source(t))
            self._gaps[t] = gap
            for s in _source(t).member_states:
                flow.add_transition(self._number[s], gap)
            for target in self._targets_of(t):
                flow.add_transition(gap, target)
                entered.add(target)
        for y in range(count):
            s = self.state(y)
            if self._is_part_of_segment(y) or y in self._guard_names:
                entered.add(y)
                continue
            if (s.kind is StateKind.PLACEHOLDER or not self.exits(y) and not s.is_end_state and not s.is_return
                    and s.kind is not StateKind.REFERENCE):
                flow.set_gap(y)
        if flow.initial < 0:
            flow.initial = self._add_gap(self.state(0))
            for y in range(count):
                if y not in entered:
                    flow.add_transition(flow.initial, y)
            # a choice segment that nothing leads to can come first too
            for segment in self._situations:
                n = self._number[segment]
                if not any(n in flow.next(y) for y in range(count)):
                    flow.add_transition(flow.initial, n)
        self._context.add("C2", Severity.NOTE, None, self._y_behavior,
                          f"The behavior {quoted(self._y_behavior)} is a specification itself. What it leaves open is no"
                          f" error; the rules of {quoted(self._context.x)} stay in force for the models that implement"
                          " it.")

    def _is_part_of_segment(self, y: int) -> bool:
        return y in self._situation_of or y in self._unreached

    def _add_gap(self, near: State) -> int:
        gap = self._flow.add_state(False)
        self._flow.set_gap(gap)
        self._y_states.append(near)
        self._guard_names[gap] = "..."
        return gap

    def _read_path(self, is_open: bool, interrupted: bool) -> bool:
        """The two paths are read like small behaviors of their own; reaching the path itself again is their end.
        ``interrupted``: whether something only Y has can end the segment before this path is finished."""
        x_path, y_path = self._x_path, self._y_path
        assert x_path is not None and y_path is not None
        self._open = is_open
        for s in (*y_path.inner, y_path.state):
            if s.kind is StateKind.GROUP:
                continue
            self._number[s] = self._flow.add_state(s is y_path.state)
            self._part_of[len(self._y_states)] = 0
            self._y_states.append(s)
        for origin in range(len(self._y_states)):
            if self.state(origin).kind is StateKind.CHOICE_SEGMENT:
                if not self._read_segment(self.state(origin), 0):
                    return False
                continue
            for t in self.exits(origin):
                self._flow.add_transition(origin, self.target_of(t))
        self._flow.initial = self._number[y_path.first]
        self._may_come_first.add(x_path.first.iri)
        return self._read_jumps(y_path, interrupted) and self._read_x()

    def _lies_in(self, s: State, path: Path) -> bool:
        return any(p.state is path.state for p in self._y_segments.paths_around(s))

    def _read_jumps(self, y_path: Path, interrupted: bool) -> bool:
        """Adds what the guards of the whole behavior do to this path."""
        top, flow = self._top, self._flow
        # jumps into this path from where none of its states was before
        before: set[int] = set()
        todo = [top._flow.initial]
        while todo:
            n = todo.pop()
            guard = n in top._guard_names
            if (n in before or top._flow.is_permitted(n)
                    or not guard and n not in top._between and self._lies_in(top.state(n), y_path)):
                continue
            before.add(n)
            todo += top._flow.next(n)
        root = -1
        for g in top._y_guards:
            jumps = [s for s in g.jumps if self._lies_in(s, y_path)]
            if not jumps:
                continue
            name = f"guard {g.behavior.name}"
            if any(top._guard_of.get(n) == g for n in before):
                if root < 0:
                    root = flow.add_state(False)
                    self._y_states.append(y_path.first)
                    self._guard_names[root] = "..."
                    flow.add_transition(root, flow.initial)
                    flow.initial = root
                if not self._add_interruption(root, name, jumps):
                    return False
            first = top._number[y_path.first]
            if not g.guards(top.state(first)) or top._is_permitted(g, first):
                continue
            if not self._for_every_place(lambda y: self._add_interruption(y, name, jumps)):
                return False
        # the segment must be entered again (H10), so the path starts again, unless it need not start
        if not interrupted or y_path.optional_to_end:
            return True
        around = self._y_segments.path_of(y_path.state)
        assert around is not None
        name = f"timeout or guard at {self._y_segments.segment_of(around).name}"

        def restart(y: int) -> bool:
            if self.state(y) is y_path.state:
                return True
            n = len(self._y_states)
            if not self._add_interruption(y, name, [y_path.first]):
                return False
            if y_path.optional_to_start:
                flow.add_transition(n, self._number[y_path.state])
            return True

        return self._for_every_place(restart)

    def _for_every_place(self, action: Callable[[int], bool]) -> bool:
        """Runs ``action`` for every number a run can be at, including those it adds, until it returns False."""
        done: set[int] = set()
        more = True
        while more:
            more = False
            y = 0
            while y < len(self._y_states):  # grows meanwhile
                if y not in self._guard_names and y not in self._unreached and y not in done:
                    done.add(y)
                    if not action(y):
                        return False
                    more = True
                y += 1
        return True

    def _add_interruption(self, y: int, name: str, jumps: Iterable[State]) -> bool:
        n = self._flow.add_guard(y, False, False)
        self._y_states.append(self.state(y))
        self._guard_names[n] = name
        return self._add_jumps(y, n, jumps)

    def _add_jumps(self, y: int, guard: int, jumps: Iterable[State]) -> bool:
        for s in jumps:
            to = self._jump(y, s)
            if to < 0:
                return False
            self._flow.add_transition(guard, to)
        return True

    def _jump(self, y: int, target: State) -> int:
        """The number where a run is after a jump from ``y`` to a state; -1 if there are too many situations."""
        segment = None
        for p in self._y_segments.paths_around(target):
            if self._y_path is not None and p.state is self._y_path.state:
                break
            segment = self._y_segments.segment_of(p)
        if segment is None:
            return self._number[target]
        s = self._situations[segment]
        now = self._situation_of.get(y)
        if now is not None and s.known.get(now, -1) != y:
            now = None
        to = self._number_of(s, s.jump(now, target))
        return to if self._read_situations(s) else -1

    def _read_segment(self, segment: State, part: int) -> bool:
        """Rule H1: adds all runs through a choice segment of Y. A number stands for the state the run entered last
        together with where all paths are."""
        s = Situations(self._y_segments, segment, part)
        self._situations[segment] = s
        # a specification need not say what comes after the segment
        if self._open and self._y_path is None and not segment.exits and not segment.is_end_state:
            s.gap = self._add_gap(segment)
        start = s.start()
        s.known[start] = self._number[segment]
        self._situation_of[self._number[segment]] = start
        s.todo.append(start)
        if not self._read_situations(s):
            return False
        for inner in segment.within:
            if inner.kind in (StateKind.GROUP, StateKind.CHOICE_SEGMENT_PATH) or inner in self._number:
                continue
            self._unreached.add(len(self._y_states))
            self._number[inner] = self._flow.add_state(False)
            self._part_of[len(self._y_states)] = part
            self._y_states.append(inner)
        return True

    def _number_of(self, s: Situations, situation: Situation) -> int:
        known = s.known.get(situation)
        if known is not None:
            return known
        entered = situation.entered
        first = None if entered is None else self._number.get(entered)
        if first is not None and first in self._unreached:
            self._unreached.remove(first)
            result = first
        else:
            result = self._flow.add_state(False)
            self._y_states.append(s.segment if entered is None else entered)
            self._part_of[result] = s.part
            if entered is None:
                self._between.add(result)
            else:
                self._number.setdefault(entered, result)
            if self.x_states:
                self._add_implementing(result)  # X was read before
        s.known[situation] = result
        self._situation_of[result] = situation
        s.todo.append(situation)
        return result

    def _read_situations(self, s: Situations) -> bool:
        flow = self._flow
        leaving = s.segment.exits
        while s.todo:
            now = s.todo.popleft()
            origin = s.known[now]
            if len(s.known) > _MAX_SITUATIONS:
                self._context.not_supported(False, s.segment, "There are too many ways through the choice segment"
                                                              f" {quoted(s.segment)} to check them all. The behavior"
                                                              f" rules of {quoted(self._y_behavior)} were not checked.")
                return False
            for step in s.steps(now):
                to = self._number_of(s, step.to)
                flow.add_transition(origin, to)
                if step.by is not None:
                    self._after_in_path.setdefault(step.by, set()).add(to)
            can_leave = s.can_leave(now)
            if can_leave and (s.segment.is_end_state or self._y_path is not None and not leaving):
                flow.set_end(origin)
            if can_leave and s.gap >= 0:
                flow.add_transition(origin, s.gap)
            for t in leaving:
                if not can_leave and not t.is_anytime:
                    continue
                target = self._number.get(_target(t))
                if target is None:
                    self._leaves_behavior(t)
                    return False
                flow.add_transition(origin, target)
        return True

    def _leaves_behavior(self, t: Transition) -> None:
        self._context.not_supported(False, t, f"The transition {quoted(t)} leaves its behavior.")

    def _read_y(self) -> bool:
        flow = self._flow
        self._open = len(self._y_behaviors) == 1 and self._is_open(self._y_behavior)
        for p, behavior in enumerate(self._y_behaviors):
            if not self._is_supported(behavior, False):
                return False
            for s in behavior.all_states:
                if s.kind is StateKind.GROUP or self._y_segments.path_of(s) is not None:
                    continue
                self._number[s] = flow.add_state(s.is_end_state and s.kind is not StateKind.CHOICE_SEGMENT
                                                 or s.is_return or s.kind is StateKind.REFERENCE)
                self._part_of[len(self._y_states)] = p
                self._y_states.append(s)
        for origin in range(len(self._y_states)):
            if self.state(origin).kind is StateKind.CHOICE_SEGMENT:
                if not self._read_segment(self.state(origin), self._part_of[origin]):
                    return False
                continue
            for t in self.exits(origin):
                if _is_of_group(t):
                    if all(s in self._number for s in (*_source(t).member_states, *_target(t).member_states)):
                        self._gaps[t] = -1
                        continue
                    self._leaves_behavior(t)
                    return False
                to = self._number.get(_target(t))
                if to is None:
                    self._leaves_behavior(t)
                    return False
                flow.add_transition(origin, to)
        first = first_state(self._y_behavior) if self._y_behavior.is_guard else self._y_behavior.initial_state
        flow.initial = -1 if first is None else self._number.get(first, -1)
        return flow.initial >= 0 or self._open and bool(self._y_states)

    def exits(self, y: int) -> list[Transition]:
        """The transitions with which a run leaves a state of Y, also those of groups it is in."""
        s = self.state(y)
        if (y in self._guard_names or y in self._between
                or self._y_path is not None and s is self._y_path.state):
            return []
        result = dict.fromkeys(s.exits)
        if self._open:
            result.update(dict.fromkeys(t for t in self._y_transitions() if t.is_flow and t.source is not None
                                        and t.source.kind is StateKind.GROUP and s in t.source.member_states))
        return list(result)

    def _targets_of(self, t: Transition) -> list[int]:
        return [self._number[s] for s in _target(t).member_states]

    def _after(self, t: Transition) -> list[int]:
        """Where a run can be right after a transition of Y: in its target, or in the gap before it."""
        if self._is_flattened(_source(t)):
            return sorted(self._after_in_path.get(t, ()))
        gap = self._gaps.get(t)
        return [gap if gap is not None else self.target_of(t)]

    def _step(self, y: int, t: Transition) -> list[int]:
        """A state and the one that its transition leads to, as an example run. The end of a path has no number."""
        target = next(iter(_target(t).member_states), None)
        if target is None:
            return [y]  # an empty group
        number = self._number.get(target)
        if number is None:
            number = min(self._numbers_of((target,)), default=None)
        return [y] if number is None else [y, number]

    def _is_flattened(self, s: State) -> bool:
        """Whether a state lies in a flattened segment, so that it has several numbers."""
        path = self._y_segments.path_of(s)
        return path is not None and (self._y_path is None or path.state is not self._y_path.state)

    def _one_per_state(self, ys: Iterable[int]) -> list[int]:
        """One number for each of the states with these numbers, the smallest one."""
        result: dict[State, int] = {}
        for y in sorted(ys):
            result.setdefault(self.state(y), y)
        return list(result.values())

    def _is_same(self, a: int, b: int) -> bool:
        return (a == b or self._is_in_state(a) and self._is_in_state(b) and self.state(a) is self.state(b))

    def _is_in_state(self, y: int) -> bool:
        """Whether a run is in a state of its own at this number."""
        return y not in self._guard_names and y not in self._between

    def target_of(self, t: Transition) -> int:
        return self._number[_target(t)]

    def _ends(self, s: State) -> list[State]:
        """The states an end of a transition of X stands for."""
        return list(dict.fromkeys(self._stands_for.get(m, m) for m in s.member_states))

    def _add_implementing(self, y: int) -> None:
        """Adds a number to the states of X that its state implements."""
        if not self._is_in_state(y):
            return
        s = self.state(y)
        if s.is_return or s.kind is StateKind.REFERENCE:
            if s.is_return:
                keys: Iterable[str] = ("",)
            else:
                assert s.referenced_state is not None
                keys = s.referenced_state.implemented
            for key in keys:
                if key in self._first_of_its_kind:
                    self._impl[self._first_of_its_kind[key].iri].add(y)
        else:
            for iri in s.implemented:
                if iri in self._impl and self.x_states[iri] not in self._first_of_its_kind.values():
                    self._impl[iri].add(y)

    def _read_x(self) -> bool:
        x_path = self._x_path
        if x_path is None:
            own = [s for s in self._x_behavior.all_states if self._x_segments.path_of(s) is None]
            transitions = [t for t in self._x_behavior.transitions if not self._x_segments.is_inside(t)]
        else:
            own = [s for s in self._x_behavior.all_states if x_path.contains(s)]
            transitions = x_path.transitions(self._x_behavior)
        for s in own:
            if s.is_return or s.kind is StateKind.REFERENCE:
                key = ""
                if not s.is_return:
                    assert s.referenced_state is not None
                    key = s.referenced_state.iri
                same = self._first_of_its_kind.setdefault(key, s)
                if same is not s:
                    self._stands_for[s] = same
                    continue
            self.x_states[s.iri] = s
            self._impl[s.iri] = set()
        for y in range(len(self._y_states)):
            self._add_implementing(y)
        for t in transitions:
            e = Edge(t, t.alps_type, self._ends(_source(t)), self._ends(_target(t)),
                     _source(t).kind is StateKind.GROUP, _target(t).kind is StateKind.GROUP)
            if len(e.origins) > _MAX_GROUP or len(e.targets) > _MAX_GROUP:
                self._context.not_supported(True, t, f"The group at {quoted(t)} has more than {_MAX_GROUP} states.")
                return False
            if e.type is AlpsTransitionType.FINALIZED and (e.from_group or e.to_group):
                self._context.add("B13", Severity.SPECIFICATION_ERROR, t, None, f"The final transition {quoted(t)}"
                                                                                " begins or ends at a group, which"
                                                                                " cannot be fulfilled.")
                continue
            self.edges.append(e)
        for x in own:
            if x.kind is StateKind.PLACEHOLDER and not self._impl[x.iri]:
                self._find_placeholder(x)
        return True

    def _find_placeholder(self, x: State) -> None:
        """A placeholder is a state like any other, only that any state can stand for it (B28). So Y need not name it:
        it is where the transitions of Y begin that implement its exits, and if none of them can be reached, the state
        that a transition to it leads to. Without any rule for the placeholder itself nothing is looked for, as every
        way to go on is fine then."""
        if not any(e.type is not AlpsTransitionType.ADVICE and x in e.origins
                   or e.type is AlpsTransitionType.FLOW_RESTRICTOR and x in e.targets for e in self.edges):
            return
        exits = {s for t in self._flows_at(x, True) for s in _source(t).member_states}
        found = set(exits)
        for t in self._flows_at(x, False):
            for target in _target(t).member_states:
                # several subjects can hand over to each other, so any exit counts there
                reached = (bool(exits) if len(self.parts) > 1
                           else any(self.state(y) in exits for y in self._flow.reachable(self._numbers_of({target}))))
                if not reached:
                    found.add(target)
        self._impl[x.iri] |= self._numbers_of(found)

    def _numbers_of(self, ys: Collection[State]) -> set[int]:
        """All numbers of these states; inside choice segments a state has several."""
        return {y for y, s in enumerate(self._y_states) if s in ys and self._is_in_state(y)}

    def _flows_at(self, x: State, origin: bool) -> list[Transition]:
        """The transitions of Y that implement those of X from (``origin``) or to a state."""
        rules = [e.transition for e in self.edges if e.transition.is_flow and e.type is not AlpsTransitionType.ADVICE
                 and x in (e.origins if origin else e.targets)]
        return [t for t in self._y_transitions() if t.is_flow and any(implements_transition(t, r) for r in rules)]

    # ---------------------------------------------------------------- guards

    def _guards(self, subject: Subject, guarded: SubjectBehavior, spec: bool) -> list[Guard]:
        """The guards of a subject that can be checked. Those of X are reported here only once, with their subject."""
        context = self._context
        result = []
        for b in guards_of(subject, context.x if spec else context.y):
            if not self._is_supported(b, spec):
                continue
            g = read(b)
            if b.guarded_behaviors and guarded not in b.guarded_behaviors and g.whole:
                context.not_supported(spec, b, f"The guard {quoted(b)} guards another behavior than {quoted(guarded)},"
                                               " which is not supported yet.")
                continue
            wrong: list[str] = []
            inside = Segments.of(guarded).with_inside(g, wrong)
            for w in wrong:
                context.add("H7", Severity.SPECIFICATION_ERROR if spec else Severity.ERROR, b if spec else None,
                            None if spec else b, f"The guard {quoted(b)} {w}.")
            if inside is None:
                continue
            outside = next((s for s in inside.jumps if s.behavior is not guarded), None)
            if outside is not None:
                context.not_supported(spec, b, f"The guard {quoted(b)} continues in {quoted(outside)}, which is not a"
                                               f" state of {quoted(guarded)}. This is not supported yet.")
                continue
            result.append(inside)
        return result

    def _read_guards(self) -> bool:
        """Rules B20 and B22: adds what guards can do to the runs, and compares guards that implement one of X."""
        context, flow = self._context, self._flow
        x_guards = self._guards(self._x_subject, self._x_behavior, True)
        everyone = self._guards(self._y_subject, self._y_behavior, False)
        readable = {g.behavior.iri for g in x_guards}
        for g in everyone:
            if g.always_returns:
                continue
            links = context.implemented_provided(g.behavior)
            # what a guard of X that cannot be checked allows is not known; that it is not checked is reported
            if any(b.iri in links and b.iri not in readable for b in guards_of(self._x_subject, context.x)):
                self._unknown_guards.add(g)
            self._y_guards[g] = tuple(x for x in x_guards if x.behavior.iri in links)
        AdditionalGuards(context, self._x_subject, self._x_behavior, x_guards).check(self._y_behavior, everyone)

        def interrupt(y: int) -> bool:
            for g in self._y_guards:
                if not g.guards(self.state(y)):
                    continue
                n = flow.add_guard(y, g.ends, self._is_permitted(g, y))
                self._y_states.append(g.first)
                self._guard_names[n] = f"guard {g.behavior.name}"
                self._guard_of[n] = g
                if not self._add_jumps(y, n, g.jumps):
                    return False
                if not g.ends and not g.jumps:
                    flow.add_transition(n, n)  # it never comes back
            return True

        # a jump into a choice segment can add new situations, which are guarded too
        if not self._for_every_place(interrupt):
            return False
        for x in x_guards:
            self._check_guard(x, everyone)
        self._check_order(x_guards, everyone)
        return True

    def _read_interrupters(self) -> None:
        """Rule B24: adds the guards that can interrupt this macro or guard."""
        if not self._interrupters and not self._limited:
            return
        flow = self._flow
        here = []
        for limited in self._limited:
            wrong: list[str] = []
            behavior = limited.guard.behavior
            g = Segments.of(self._y_behavior).with_inside(limited.guard, wrong)
            for w in wrong:
                self._context.error("H7", None, behavior, f"The guard {quoted(behavior)} {w}.")
            if g is not None:
                here.append(limited._replace(guard=g))

        def interrupt(y: int) -> bool:
            s = self.state(y)
            if s.is_return or s.kind is StateKind.REFERENCE:
                return True
            found = list(self._interrupters)
            for i in here:
                if i.guard.names(s):
                    found.append(_Interrupter(f"guard {i.guard.behavior.name}",
                                              i.permitted or any(self._is_guarded_in_x(x, y) for x in i.in_x),
                                              i.restarts))
            for interrupter in found:
                n = flow.add_guard(y, not interrupter.restarts, interrupter.permitted)
                self._y_states.append(s)
                self._guard_names[n] = interrupter.name
                if interrupter.restarts:
                    flow.add_transition(n, flow.initial)
                else:
                    self._abandoned.add(n)
            return True

        self._for_every_place(interrupt)

    def _interrupters_of_state(self, y: State) -> list[_Interrupter]:
        """What can interrupt a macro called in a state: every guard that can interrupt this state."""
        nodes: dict[str, list[int]] = {}
        for n, s in enumerate(self._y_states):
            if n in self._guard_names or n in self._unreached or s is not y:
                continue
            for following in self._flow.next(n):
                if following in self._guard_names and not self._flow.is_gap(following):
                    nodes.setdefault(self._guard_names[following], []).append(following)
        return [_Interrupter(name, all(map(self._flow.is_permitted, ns)), self._comes_back(ns, y))
                for name, ns in nodes.items()]

    def _timeouts_of(self, x: State, y: State) -> list[_Interrupter]:
        """A timeout or cancellation of the state that calls a macro ends the macro too, unless X has it as well."""
        return [_Interrupter(f"transition {t.name}",
                             any(e.is_anytime and implements_transition(t, e) for e in x.exits),
                             self._comes_back(self._after(t), y))
                for t in y.exits if t.is_anytime]

    def _comes_back(self, origins: Iterable[int], y: State) -> bool:
        """Whether a run always enters a state again after each of these numbers."""
        def again(s: Step) -> bool:
            return s.state not in self._guard_names and self.state(s.state) is y

        return all(self._flow.obligation(n, 0, nothing, lambda s: not again(s), again) is None for n in origins)

    def _limited_in_state(self, y: State) -> list[_Limited]:
        """The guards that may name states inside a macro called in this state."""
        if self._y_behavior.is_provided:
            return [i._replace(restarts=False) for i in self._limited]
        return [_Limited(g, in_x, g in self._unknown_guards, not g.ends and all(
                    t is y or t in self._number and self._comes_back([self._number[t]], y) for t in g.jumps))
                for g, in_x in self._y_guards.items() if not g.whole]

    def _limited_in_guard(self, x: Guard, y: Guard) -> list[_Limited]:
        """The guards limited to certain states that can interrupt a guard of Y in these states."""
        context = self._context
        result = []
        for other, in_x in self._y_guards.items():
            if other == y or not other.is_limited_to(y.behavior):
                continue
            above = other.is_above(y, context.y)
            if above is False:
                continue
            if above is None or any(g.is_above(x, context.x) is None for g in in_x):
                self._order_unknown(other, y)
                continue
            result.append(_Limited(other, tuple(g for g in in_x if g.is_above(x, context.x)),
                                   other in self._unknown_guards, False))
        return result

    def _order_unknown(self, other: Guard, y: Guard) -> None:
        self._context.not_supported(False, y.behavior, f"Whether the guard {quoted(other.behavior)} can interrupt the"
                                                       f" guard {quoted(y.behavior)} is not known, because a layer or"
                                                       " its priority number is missing.")

    def _check_order(self, x_guards: list[Guard], everyone: list[Guard]) -> None:
        """Rule B26: if X gives one guard a higher priority than another, Y must do that too."""
        context = self._context
        for first in x_guards:
            for second in x_guards:
                if not first.is_above(second, context.x):
                    continue
                for a in everyone:
                    if first.behavior.iri not in context.implemented_provided(a.behavior):
                        continue
                    for b in everyone:
                        if a == b or second.behavior.iri not in context.implemented_provided(b.behavior):
                            continue
                        above = a.is_above(b, context.y)
                        if above is None:
                            context.not_supported(False, a.behavior,
                                                  f"Whether the guard {quoted(a.behavior)} has a higher priority than"
                                                  f" {quoted(b.behavior)} is not known, because a layer or its priority"
                                                  " number is missing.")
                        elif not above:
                            context.error("B26", first.behavior, a.behavior,
                                          f"The guard {quoted(a.behavior)} must be on a layer with a higher priority (a"
                                          f" smaller number) than {quoted(b.behavior)}, as {quoted(first.behavior)} is"
                                          " in the specification.")

    def _add_open_inside(self, x: Guard, ys: list[Guard], everyone: list[Guard], unguarded: dict[State, None]) -> None:
        """Rule B22 for the states inside macros and other guards that a guard of X covers."""
        context = self._context
        inside = with_macros(self._y_behavior)
        inside.pop(self._y_behavior, None)
        for host in everyone:
            links = context.implemented_provided(host.behavior)
            inside.update(with_macros(host.behavior))
            above = x.whole and any(h.behavior.iri in links and x.is_above(h, context.x)
                                    for h in self._guards(self._x_subject, self._x_behavior, True))
            if above:
                unguarded.update((s, None) for s in host.behavior.all_states
                                 if not s.is_return and s.kind is not StateKind.REFERENCE
                                 and not any(g.guards(s) for g in ys))
        for b in inside:
            for s in b.all_states:
                if any(t.iri in s.implemented for t in x.states) and not any(g.guards(s) for g in ys):
                    unguarded[s] = None

    def _interrupters_of_guard(self, x: Guard, y: Guard) -> list[_Interrupter]:
        """What can interrupt a guard of Y that implements one of X: guards of the whole behavior on a layer above
        it."""
        context = self._context
        result = []
        for other, in_x in self._y_guards.items():
            if other == y or not other.whole:
                continue
            above = other.is_above(y, context.y)
            if above is False:
                continue
            same = [g.is_above(x, context.x) for g in in_x if g.whole]
            permitted = other in self._unknown_guards or True in same
            if not permitted and (above is None or None in same):
                if any(t.is_flow for t in x.behavior.transitions):
                    self._order_unknown(other, y)
                continue
            result.append(_Interrupter(f"guard {other.behavior.name}", permitted, False))
        return result

    def _is_permitted(self, g: Guard, y: int) -> bool:
        """Whether X has the same guard in this place, so that what it skips is allowed."""
        return g in self._unknown_guards or any(self._is_guarded_in_x(x, y) for x in self._y_guards[g])

    def _is_guarded_in_x(self, x: Guard, y: int) -> bool:
        """Whether a state implements what a guard of X guards; a choice segment stands for everything in it."""
        if x.whole:
            return True
        places = {y, *(self._number[self._y_segments.segment_of(p)]
                       for p in self._y_segments.paths_around(self.state(y)))}
        if y in self._between:
            places.add(self._number[self.state(y)])
        return any(not places.isdisjoint(self._impl[s.iri]) for s in x.states if s.iri in self._impl)

    def _check_guard(self, x: Guard, everyone: list[Guard]) -> None:
        context = self._context
        xb = x.behavior
        ys = [g for g in everyone if xb.iri in context.implemented_provided(g.behavior)]
        if not ys:
            if any(xb.iri in context.implemented_provided(b) for b in guards_of(self._y_subject, context.y)):
                return  # it cannot be read, which is reported
            deactivated = next((b for b in all_guards_of(self._y_subject, context.y)
                                if xb.iri in context.implemented_provided(b)), None)
            if deactivated is not None:
                context.error("B22", xb, deactivated, f"The guard {quoted(deactivated)} implements the guard"
                                                      f" {quoted(xb)}, but it is deactivated: its layer has a lower"
                                                      " priority than the normal behavior.")
            else:
                context.error("B22", xb, self._y_subject, f"No guard of {quoted(self._y_subject)} implements the guard"
                                                          f" {quoted(xb)}.")
            return
        unguarded = dict.fromkeys(s for y, s in enumerate(self._y_states)
                                  if y not in self._guard_names and not any(g.guards(s) for g in ys)
                                  and self._is_guarded_in_x(x, y))
        self._add_open_inside(x, ys, everyone, unguarded)
        if unguarded:
            what = "the whole behavior" if x.whole else "every state that implements a guarded one"
            names = ", ".join(dict.fromkeys(map(quoted, unguarded)))
            context.error("B22", xb, ys[0].behavior, f"The guard {quoted(ys[0].behavior)} must guard {what}, but it does"
                                                     f" not guard {names}.")
        for g in ys:
            check = BehaviorCheck(context, self._implementers, self._x_exchanges, self._x_subject, [self._y_subject],
                                  xb, [g.behavior])
            check._interrupters = self._interrupters_of_guard(x, g)
            check._limited = self._limited_in_guard(x, g)
            check.run()
            if x.first.iri not in g.first.implemented:
                context.error("B22", x.first, g.first, f"The guard {quoted(g.behavior)} starts with {quoted(g.first)},"
                                                       f" which does not implement {quoted(x.first)}, the first state of"
                                                       f" {quoted(xb)}.")
            self._check_guard_ends(x, g)

    def _check_guard_ends(self, x: Guard, y: Guard) -> None:
        def error(message: str) -> None:
            self._context.error("B22", x.behavior, y.behavior, f"The guard {quoted(y.behavior)} {message}")

        unlike = f", but {quoted(x.behavior)} cannot."
        if y.returns and not x.returns:
            error(f"can return to the interrupted state{unlike}")
        if y.ends and not x.ends:
            error(f"can end the process{unlike}")
        if x.ends and not y.ends:
            error(f"cannot end the process, but {quoted(x.behavior)} can.")
        for t in y.jumps:
            if not any(s.iri in t.implemented for s in x.jumps):
                error(f"can continue in {quoted(t)}, which implements no state where {quoted(x.behavior)} can"
                      " continue.")

    # ---------------------------------------------------------------- states

    def _check_states(self) -> None:
        context = self._context
        for x in self.x_states.values():
            if x.kind is StateKind.GROUP:
                continue
            numbers = self._impl[x.iri]
            ys = self._states(numbers)
            if x.is_return or x.kind is StateKind.REFERENCE:
                if not ys:
                    self._never_ends_like(x)
                continue
            for y in ys:
                self._check_state_type(x, y)
            if x.kind is StateKind.PLACEHOLDER:
                continue
            lower = _bound(x, Alps.implementationLowerBound, 1) if x.is_abstract else 1
            upper = _bound(x, Alps.implementationUpperBound, _NO_LIMIT) if x.is_abstract else 1
            if lower > upper:
                context.add("B2", Severity.SPECIFICATION_ERROR, x, None, f"The lower bound of {quoted(x)} is above its"
                                                                         " upper bound.")
                continue
            if not ys and (lower == 0 or self._is_between_merged(x)):
                self._left_out[x.iri] = None
            elif not ys:
                context.error("M2", x, self._y_subject, f"No state of {self.who()} implements {quoted(x)}.")
            elif len(ys) < lower or len(ys) > upper:
                may = f"at least {lower}" if len(ys) < lower else f"at most {upper}"
                context.error("B2", x, self._y_subject, f"{len(ys)} state(s) implement {quoted(x)}, but {may} may:"
                                                        f" [{', '.join(y.name for y in ys)}].")
            if any(v in ("false", "0") for v in x.values(Alps.cycleAllowed)):
                for y in self._one_per_state(numbers):
                    if self._flow.is_in_loop(y, lambda n: self._is_same(n, y)):
                        s = self.state(y)
                        context.error("B3", x, s, f"The process can come back to {quoted(s)}, which {quoted(x)} does not"
                                                  " allow.")

    def _never_ends_like(self, x: State) -> None:
        guard = self._x_behavior.is_guard
        if x.is_return:
            what = "returns to its origin."
        else:
            assert x.referenced_state is not None
            what = f"continues in a state that implements {quoted(x.referenced_state)}."
        self._context.error("B22" if guard else "B19", x, self._y_behavior,
                            f"The {'guard' if guard else 'macro'} {quoted(self._y_behavior)} never {what}")

    def _check_state_type(self, x: State, y: State) -> None:
        if x.kind is StateKind.DO:
            fits = y.kind in (StateKind.DO, StateKind.MACRO)
        elif x.kind in (StateKind.SEND, StateKind.RECEIVE, StateKind.CHOICE_SEGMENT, StateKind.CHOICE_SEGMENT_PATH):
            fits = x.kind is y.kind
        else:
            fits = True
        # an abstract state that does not say its type leaves it open
        if self._open and y.is_abstract and y.kind in (StateKind.OTHER, StateKind.PLACEHOLDER):
            fits = True
        if not fits:
            self._context.error("B1", x, y, f"The {_kind(y)} state {quoted(y)} cannot implement the {_kind(x)} state"
                                            f" {quoted(x)}.")

    def _is_between_merged(self, x: State) -> bool:
        """Whether a state only sends or receives abstract messages between subjects that Y merges (S3)."""
        if x.kind not in (StateKind.SEND, StateKind.RECEIVE):
            return False
        messages = [t for t in x.outgoing_transitions if t.kind in (TransitionKind.SEND, TransitionKind.RECEIVE)]
        for t in messages:
            if t.partner is None or not any(s in self.parts for s in self._implementers.get(t.partner.iri, ())):
                return False
            types = [e.type for e in self._x_exchanges if self._is_exchange_of(e, t, t.partner)]
            if not types or any(kind is not ExchangeType.ABSTRACT for kind in types):
                return False
        return bool(messages)

    def _is_exchange_of(self, e: Exchange, t: Transition, partner: Subject) -> bool:
        assert e.sender is not None and e.receiver is not None
        own, other = (e.sender, e.receiver) if t.kind is TransitionKind.SEND else (e.receiver, e.sender)
        return (own.iri == self._x_subject.iri and other.iri == partner.iri
                and (t.message_type is None or e.message is None or e.message.iri == t.message_type.iri))

    def _check_merged_states(self) -> None:
        """Rule B11: one state of Y for several of X."""
        for y in self._y_states:
            xs = [self.x_states[iri] for iri in y.implemented if iri in self.x_states]
            if len(xs) < 2:
                continue
            for x in xs:
                if not x.is_abstract and x.kind is not StateKind.PLACEHOLDER or x.is_finalized:
                    self._context.error("B11", x, y, f"{quoted(y)} implements several states, but {quoted(x)}"
                                                     f" {'is finalized' if x.is_finalized else 'is not abstract'}.")
            for e in self.edges:
                if (e.type in (AlpsTransitionType.FINALIZED, AlpsTransitionType.FLOW_RESTRICTOR)
                        and any(s in xs for s in e.origins) and any(s in xs for s in e.targets)
                        and e.origins != e.targets):
                    what = "final transition" if e.type is AlpsTransitionType.FINALIZED else "flow restrictor"
                    self._context.error("B11", e.transition, y, f"{quoted(y)} implements both ends of the {what}"
                                                                f" {describe(e)}.")

    def _contract_left_out(self) -> None:
        """Takes the states Y may leave out away from X: ``A -> D -> B`` becomes ``A -> B``. Without one clear successor
        of D there is no such rule, and the order around D cannot be checked."""
        for iri in self._left_out:
            d = self.x_states[iri]
            leaving = [e for e in self.edges if d in e.origins and e.transition.is_flow]
            entering = [e for e in self.edges if d in e.targets and e.transition.is_flow]
            result = [e for e in self.edges if d not in e.origins and d not in e.targets]
            simple = len(leaving) <= 1 and not any(e.from_group or e.to_group or e.type is AlpsTransitionType.FINALIZED
                                                   for e in (*entering, *leaving))
            if not simple:
                self._context.not_supported(True, d, f"Y leaves out {quoted(d)}, which is allowed. The order of the"
                                                     " states around it was not checked.")
                self._may_come_first.update(t.iri for e in leaving for t in e.targets)
            elif leaving:
                o = leaving[0]
                if d.is_initial_state or iri in self._may_come_first:
                    self._may_come_first.update(t.iri for t in o.targets)
                for i in entering:
                    if d in i.origins:
                        continue  # a loop on D itself
                    if i.type is o.type or o.type is _NONE:
                        result.append(Edge(i.transition, i.type, i.origins, o.targets, False, False))
                    elif i.type is _NONE:
                        result.append(Edge(i.transition, o.type, i.origins, o.targets, False, False))
            self.edges = result

    # ---------------------------------------------------------------- transitions

    def is_implemented(self, states: Iterable[State]) -> bool:
        return all(self._impl[s.iri] for s in states)

    def impl(self, states: Iterable[State]) -> set[int]:
        """The numbers of the states of Y that implement one of these states of X."""
        return {y for s in states for y in self._impl[s.iri]}

    def is_merged(self, y: int, e: Edge) -> bool:
        """Whether one state of Y stands for both ends of the rule, which fulfils it (B11)."""
        return (not e.from_group and e.origins != e.targets and all(y in self._impl[t.iri] for t in e.targets))

    def _check_exits(self) -> None:
        """Rule B4: every transition of X exists, at every state that implements its origin."""
        context = self._context
        for e in self.edges:
            if e.type is AlpsTransitionType.FLOW_RESTRICTOR:
                continue
            x = e.transition
            if e.type is AlpsTransitionType.ADVICE:
                if not any(implements_transition(t, x) for t in self._y_transitions()):
                    context.add("B15", Severity.NOTE, x, None, f"The advice {describe(e)} is not followed.")
                continue
            if not self.is_implemented(e.origins):
                continue  # a missing state is reported; a placeholder that nothing leads to demands nothing
            origins = self.impl(e.origins)
            some = False
            for y in self._one_per_state(origins):
                found = [t for t in self.exits(y) if implements_transition(t, x)]
                some = some or bool(found)
                for t in found:
                    self._check_transition(e, t)
                if not found and not e.from_group and not self.is_merged(y, e):
                    s = self.state(y)
                    context.error("B4", x, s, f"No exit of {quoted(s)} implements the transition {describe(e)}.")
            if e.from_group and not some:
                context.error("B4", x, self._y_subject, "No exit of the states that implement the group implements the"
                                                        f" transition {describe(e)}.")
            states = self._states(origins)
            for t in self._y_transitions():
                if (t.is_flow and implements_transition(t, x)
                        and not any(s in states for s in _source(t).member_states)):
                    context.error("B4", x, t, f"The transition {quoted(t)} implements {describe(e)}, but it starts at"
                                              f" {quoted(_source(t))}, which does not implement its origin.")

    def _y_transitions(self) -> list[Transition]:
        if self._y_path is not None:
            return self._y_path.transitions(self._y_behavior)
        return [t for b in self._y_behaviors for t in b.transitions]

    def _check_transition(self, e: Edge, y: Transition) -> None:
        context = self._context
        x = e.transition
        special = x.kind in (TransitionKind.TIME, TransitionKind.USER_CANCEL, TransitionKind.SENDING_FAILED)
        open_kind = not special and (x.kind is TransitionKind.OTHER or self._open and y.kind is TransitionKind.OTHER
                                     or any(s.kind in (StateKind.OTHER, StateKind.PLACEHOLDER) for s in e.origins))
        if not open_kind and x.kind is not y.kind:
            context.error("B4", x, y, f"The {_kind(y)} transition {quoted(y)} cannot implement the {_kind(x)}"
                                      f" transition {describe(e)}.")
            return
        allowed = [] if x.partner is None else self._implementers.get(x.partner.iri, [])
        # without any, it is reported with the subject
        if x.partner is not None and allowed and y.partner not in allowed and not (self._open and y.partner is None):
            who = "no subject" if y.partner is None else quoted(y.partner)
            context.error("B4", x, y, f"{quoted(y)} has {who} as its partner, which does not implement"
                                      f" {quoted(x.partner)}.")
        if x.message_type is not None and not (self._open and y.message_type is None):
            match = context.messages.match(y.message_type, x.message_type)
            if match is not Match.YES:
                unknown = match is Match.UNKNOWN and context.mode is Mode.OPEN_WORLD
                used = "no message" if y.message_type is None else quoted(y.message_type)
                context.add("N1", Severity.NOT_CHECKED if unknown else Severity.ERROR, x, y, f"{quoted(y)} uses {used}"
                            + (", whose parent is in neither model. It may be " if unknown
                               else ", which neither implements nor is a sub-class of ") + quoted(x.message_type) + ".")
        if x.timeout is not None and x.timeout != y.timeout:
            context.add("B4", Severity.WARNING, x, y, f"The timeout of {quoted(y)} is"
                                                      f" {'not set' if y.timeout is None else y.timeout}, in the"
                                                      f" specification it is {x.timeout}.")

    def _check_finalized_states(self) -> None:
        """Rule B14: a finalized state has exactly its exits."""
        for x in self.x_states.values():
            if not x.is_finalized:
                continue
            for y in self._one_per_state(self._impl[x.iri]):
                s = self.state(y)
                for t in self.exits(y):
                    if not any(e.type is not AlpsTransitionType.FLOW_RESTRICTOR and x in e.origins
                               and implements_transition(t, e.transition) for e in self.edges):
                        self._context.error("B14", x, s, f"The state {quoted(x)} is finalized, but {quoted(s)} has the"
                                                         f" additional exit {quoted(t)}.")
                for guard in self._flow.additional_guards(y):
                    self._context.error("B23", x, s, f"The state {quoted(x)} is finalized, but the"
                                                     f" {self._guard_names[guard]} can interrupt {quoted(s)} without"
                                                     " returning to it.")

    # ---------------------------------------------------------------- what must come after

    def _check_triggers(self) -> None:
        """Rules B5, B7, B8, B12 and B16, from every state that implements the origin."""
        for x in self.x_states.values():
            self._check_triggers_of(x)
        # Precedence alone demands nothing after A, but its exit must be able to lead to B.
        flow = self._flow
        for e in self.edges:
            if (e.type is not AlpsTransitionType.PRECEDENCE or not self.is_implemented(e.targets)
                    or not self.is_implemented(e.origins)):
                continue
            for y in self._one_per_state(self.impl(e.origins)):
                for t in self.exits(y):
                    if not implements_transition(t, e.transition):
                        continue
                    reachable = flow.reachable(self._after(t))
                    if any(map(flow.is_gap, reachable)) or not reachable:  # empty: the state itself is never reached
                        continue
                    for b in e.targets:
                        if reachable.isdisjoint(self._impl[b.iri]):
                            self._context.error("B16", e.transition, self.state(y),
                                                f"After {self._leaving(y, t)}, {quoted(b)} can never be reached.")

    def _check_triggers_of(self, x: State) -> None:
        flow = self._flow
        own = [e for e in self.edges if not e.from_group and x in e.origins]
        demands = [e for e in own if e.triggers and self.is_implemented(e.targets)]
        known = [e for e in own if e.transition.is_flow]
        if not demands:
            return
        # Additional exits may also lead to what a precedence transition of X leads to. Nothing can be said if an exit
        # of X leads to a placeholder.
        outcomes = [e for e in known if self.is_implemented(e.targets)]
        free = len(outcomes) < len(known)
        for y in self._one_per_state(self._impl[x.iri]):
            s = self.state(y)
            open_demands = [e for e in demands if not self.is_merged(y, e)]
            if not open_demands:
                continue
            strict = not free and len(open_demands) == len(demands)
            if strict and s.is_end_state and not x.is_end_state:
                e = open_demands[0]
                self._context.add(e.rule, Severity.ERROR, e.transition, s, f"The process can end in {quoted(s)}, but"
                                                                           f" {demanded(outcomes)} must come after it.",
                                  self._names(flow.run_to(y), [y]))
            if strict:
                self._check_abandoned(s, self._impl[x.iri], outcomes)
                for guard in flow.additional_guards(y):
                    self._check_additional_exit(y, guard, self._interrupting(y, guard), outcomes)
            for t in self.exits(y):
                labelled = [e for e in known if implements_transition(t, e.transition)]
                for e in labelled:
                    self._check_known_exit(y, t, e)
                if not labelled and strict:
                    for start in self._after(t):
                        self._check_additional_exit(y, start, self._leaving(y, t), outcomes)

    def _check_known_exit(self, y: int, t: Transition, e: Edge) -> None:
        if not e.triggers or not self.is_implemented(e.targets) or self.is_merged(y, e):
            return
        flow = self._flow
        everything = (1 << len(e.targets)) - 1

        def done(s: Step) -> bool:
            return s.memory == everything or flow.is_gap(s.state)

        remember = self._visiting(e.targets)
        for start in self._after(t):
            self._report(y, start, self._leaving(y, t), [e], True,
                         flow.obligation(start, 0, remember, lambda s: not done(s), done))

    def _check_abandoned(self, y: State, numbers: Collection[int], demands: list[Edge]) -> None:
        """A state in a path need not be left by its own exits: the path can be given up, or a timeout or a guard can end
        the whole segment while another path goes on. What must come after this state must come anyway."""
        flow = self._flow
        around = self._y_segments.paths_around(y)
        if self._y_path is not None:
            limit = next((i for i, p in enumerate(around) if p.state is self._y_path.state), len(around))
            around = around[:limit]
        if not around:
            return
        guarded = any(self.state(n) is y and flow.additional_guards(n) for n in numbers)
        given = next((p for p in around if p.optional_to_end
                      or any(t.is_anytime for t in self._y_segments.segment_of(p).exits)), None)
        if given is None and not guarded:
            return
        path = around[0] if given is None else given
        targets = _targets(demands)
        if len(targets) > 30:
            return  # reported with the exits
        enough = [bits_of(e.targets, targets) for e in demands]

        def done(s: Step) -> bool:
            return any(s.memory & m == m for m in enough)

        what = f"{'giving up' if path.optional_to_end else 'interrupting'} the path {quoted(path.state)} in {quoted(y)}"
        remember = self._visiting(targets)
        for n in sorted(numbers):
            if self.state(n) is y and n not in self._unreached:
                self._report(n, n, what, demands, False,
                             flow.obligation(n, 0, remember, lambda s: not done(s), done))

    def _check_additional_exit(self, y: int, start: int, leaving: str, demands: list[Edge]) -> None:
        """An exit only Y has must lead to what one of the exits of X demands, or back to where it started (B8)."""
        flow = self._flow
        targets = _targets(demands)
        if len(targets) > 30:
            self._context.not_supported(True, demands[0].transition, f"The origin of {describe(demands[0])} has too many"
                                                                     " targets to check additional exits.")
            return
        enough = [bits_of(e.targets, targets) for e in demands]

        def done(s: Step) -> bool:
            return (self._is_same(s.state, y) or flow.is_gap(s.state) or any(s.memory & m == m for m in enough))

        self._report(y, start, leaving, demands, False,
                     flow.obligation(start, 0, self._visiting(targets), lambda s: not done(s), done))

    def _report(self, y: int, start: int, leaving: str, demands: list[Edge], required: bool,
                failure: Failure | None) -> None:
        """Endless loops do not break the specification and only give a note, unless a transition of X (``required``)
        leads nowhere else: then it is not implemented."""
        if failure is None:
            return
        what = demanded(demands)
        e = demands[0]
        s = self.state(y)
        # in a choice segment the example must also lead to the right situation of the other paths
        known = not self._situations or not self._is_flattened(s)
        before = self._flow.run_to(y if known else start)
        if known:
            before = [*before, y]
        run = self._names(before, failure.run)
        if failure.kind is FailureKind.ENDS:
            ends = (f" {quoted(self._y_behavior)} is given up" if failure.run[-1] in self._abandoned
                    else " the process can end")
            self._context.add(e.rule, Severity.ERROR, e.transition, s, f"After {leaving}{ends} without {what}.", run)
        elif failure.kind is FailureKind.UNREACHABLE:
            self._context.add("B16", Severity.ERROR if required else Severity.NOTE, e.transition, s,
                              f"After {leaving}, {what} can never be reached.", run)
        else:
            self._context.add("B16", Severity.NOTE, e.transition, s,
                              f"After {leaving} the process can get to where {what} can no longer be reached.", run)

    def _leaving(self, y: int, t: Transition) -> str:
        return f"leaving {quoted(self.state(y))} by {quoted(t)}"

    def _interrupting(self, y: int, guard: int) -> str:
        return f"interrupting {quoted(self.state(y))} by the {self._guard_names[guard]}"

    def _visiting(self, states: Iterable[State]) -> Remember:
        """Remembers which of the given states of X the run has visited, one bit each."""
        bits: dict[int, int] = {}
        for i, s in enumerate(states):
            for y in self._impl[s.iri]:
                bits[y] = bits.get(y, 0) | 1 << i
        return lambda state, memory: memory | bits.get(state, 0)

    # ---------------------------------------------------------------- what must come before

    def _check_precedences(self) -> None:
        """Rules B6 and B7: B only after one of its origins in X; for a group after all its members (B13)."""
        before: dict[State, list[Edge]] = {}
        for e in self.edges:
            if e.precedes:
                for b in e.targets:
                    before.setdefault(b, []).append(e)
        for b, rules in before.items():
            self._check_before(b, rules)

    def _check_before(self, b: State, rules: list[Edge]) -> None:
        flow = self._flow
        targets = self._impl[b.iri]
        if not targets or b.is_initial_state or b.iri in self._may_come_first:
            return
        if not all(self.is_implemented(e.origins) for e in rules):
            return
        # Single origins need no memory of their own: one bit for all of them. Groups need one bit per member.
        single = {y for e in rules if not e.from_group for y in self.impl(e.origins)}
        members = list(dict.fromkeys(s for e in rules if e.from_group for s in e.origins))
        if len(members) > _MAX_GROUP:
            self._context.not_supported(True, b, f"The groups before {quoted(b)} have too many states.")
            return
        enough = [1, *(bits_of(e.origins, members, 2) for e in rules if e.from_group)]
        visited = self._visiting(members)
        # Two more bits: in a guard that X has too, and in the state it led to, which may come without its origins.
        guard = 1 << len(members) + 1
        excused = guard << 1

        def remember(state: int, memory: int) -> int:
            m = memory & (guard - 1)
            if flow.is_permitted(state):
                return m | guard
            # what is open about B itself comes after it
            if flow.is_gap(state) and state not in targets:
                return m | 1
            return (visited(state, m >> 1) << 1 | m & 1 | (state in single)
                    | (excused if memory & guard else 0))

        def allowed(s: Step) -> bool:
            return any(s.memory & m == m for m in enough)

        run = flow.find_all(flow.initial, 0, remember,
                            lambda s: s.state in targets and not allowed(s) and not s.memory & excused, allowed)
        if run is not None:
            e = rules[0]
            s = self.state(run[-1])
            self._context.add(e.rule, Severity.ERROR, e.transition, s, f"{quoted(s)} can come without"
                                                                       f" {origins_of(rules)} before it.",
                              self._names(run))

    # ---------------------------------------------------------------- groups as origins

    def _check_group_origins(self) -> None:
        """Rule B13: once all members were visited, C must come; and all must be able to happen in one run."""
        flow = self._flow
        for e in self.edges:
            if not e.from_group or not e.transition.is_flow or not self.is_implemented(e.origins):
                continue
            everything = (1 << len(e.origins)) - 1
            visited = self._visiting(e.origins)

            def complete(s: Step) -> bool:
                return s.memory == everything

            if flow.find_all(flow.initial, 0, visited, complete, never) is None:
                if any(map(flow.is_gap, flow.reachable([flow.initial]))):
                    continue
                self._context.error("B13", e.transition, self._y_subject, f"No run visits all of {names_of(e.origins)},"
                                                                          " but only together they lead to"
                                                                          f" {names_of(e.targets)}.")
                continue
            if not e.triggers or not self.is_implemented(e.targets):
                continue
            members = self.impl(e.origins)
            for c in e.targets:
                targets = self._impl[c.iri]
                done = everything + 1

                def remember(state: int, memory: int) -> int:
                    m = visited(state, memory & everything)
                    if state in targets or flow.is_gap(state):
                        return m | done if m == everything else m
                    return m if state in members else m | memory & done

                failure = flow.obligation(flow.initial, 0, remember, complete, never)
                if failure is not None:
                    ends = failure.kind is FailureKind.ENDS
                    self._context.add("B13", Severity.ERROR if ends else Severity.NOTE, e.transition, self._y_subject,
                                      f"After {names_of(e.origins)} the process can"
                                      f" {'end without' if ends else 'get to where it can no longer reach'}"
                                      f" {quoted(c)}.", self._names(failure.run))

    # ---------------------------------------------------------------- final transitions and flow restrictors

    def _check_final_transitions(self) -> None:
        """Rule B9: a final transition is a standard one (checked with the others) that also leads directly to its
        target."""
        for e in self.edges:
            if (e.type is not AlpsTransitionType.FINALIZED or not self.is_implemented(e.origins)
                    or not self.is_implemented(e.targets)):
                continue
            targets = self._states(self.impl(e.targets))
            for y in self._one_per_state(self.impl(e.origins)):
                for t in self.exits(y):
                    if (implements_transition(t, e.transition)
                            and not any(s in targets for s in _target(t).member_states)):
                        self._context.add("B9", Severity.ERROR, e.transition, t, f"The final transition {describe(e)}"
                                                                                 " must lead directly to"
                                                                                 f" {names_of(e.targets)}.",
                                          self._names(self._step(y, t)))

    def _check_flow_restrictors(self) -> None:
        """Rule B10."""
        for e in self.edges:
            if e.type is AlpsTransitionType.FLOW_RESTRICTOR:
                self._restrict(e, e.origins, e.targets)
                if any(v in ("true", "1") for v in e.transition.values(Alps.isBiDirectional)):
                    self._restrict(e, e.targets, e.origins)

    def _restrict(self, e: Edge, origins: Iterable[State], targets: Iterable[State]) -> None:
        flow = self._flow
        forbidden = self.impl(targets)
        for y in sorted(self.impl(origins)):
            for following in flow.next(y):
                run = flow.find(following, 0, nothing, lambda s: s.state in forbidden, never)
                if run is not None:
                    s = self.state(y)
                    self._context.add("B10", Severity.ERROR, e.transition, s, f"{quoted(self.state(run[-1]))} can come"
                                                                              f" after {quoted(s)}, which a flow"
                                                                              " restrictor forbids.",
                                      self._names(flow.run_to(y), [y], run))
                    break

    def _check_reachability(self) -> None:
        if self._open:
            return  # how a state is reached may be left open
        reachable = {self.state(y) for y in self._flow.reachable([self._flow.initial])}
        for iri, ys in self._impl.items():
            for y in self._states(ys):
                if y not in reachable:
                    x = self.x_states[iri]
                    self._context.add("M2", Severity.WARNING, x, y, f"{quoted(y)} implements {quoted(x)}, but no run"
                                                                    " ever gets there.")

    # ---------------------------------------------------------------- choice segments

    def _check_segments(self) -> None:
        """Rules H4 and H5: a choice segment of X is there in Y with the same paths, and each path is compared on its
        own."""
        for x in self._x_segments.segments:
            if x.iri not in self._impl:
                continue  # in a path, compared with that
            for y in self._states(self._impl[x.iri]):
                if y.kind is StateKind.CHOICE_SEGMENT:
                    self._check_segment(x, y)
        if not self._x_segments.is_empty and self._x_path is None:
            self._check_places()

    def _check_segments_together(self) -> None:
        """Rule H8: a choice segment is not split up; one of the parts has it as a whole."""
        for x in self._x_segments.segments:
            found = [y for b in self._y_behaviors for y in b.all_states
                     if y.kind is StateKind.CHOICE_SEGMENT and x.iri in y.implemented]
            if len(found) != 1:
                self._context.error("H8", x, self._y_subject, f"The choice segment {quoted(x)} must not be split up:"
                                                              f" exactly one of {self.who()} must have it as a whole,"
                                                              f" but {'several' if found else 'none'} of them implement"
                                                              " it.")
        if not self._x_segments.is_empty:
            self._check_places()

    def _check_places(self) -> None:
        inside: dict[str, Path] = {}
        for s in self._x_behavior.all_states:
            path = self._x_segments.path_of(s)
            if path is not None:
                inside[s.iri] = path
        for t in self._x_behavior.transitions:
            if self._x_segments.is_inside(t):
                path = self._x_segments.path_of(_source(t))
                assert path is not None
                inside[t.iri] = path
        for b in self._y_behaviors:
            segments = Segments.of(b)
            for s in b.all_states:
                self._check_place(s, segments.paths_around(s), inside)
            for t in b.transitions:
                if t.source is not None:
                    self._check_place(t, segments.paths_around(t.source), inside)

    def _check_place(self, y: Element, places: list[Path], inside: Mapping[str, Path]) -> None:
        """What implements something in a path of X must lie in the path that implements this one."""
        for iri in y.implemented:
            path = inside.get(iri)
            if path is None or any(path.state.iri in p.state.implemented for p in places):
                continue
            x = self._context.in_x(iri)
            assert x is not None
            self._context.error("H4", x, y, f"{quoted(y)} implements {quoted(x)}, but it does not lie in a path that"
                                            f" implements {quoted(path.state)}.")

    def _check_interruptions(self, x: State, y: State) -> bool:
        """Rule H10: only what X has too can end a segment of X before its paths are finished. Everything else must come
        back to the segment. Returns whether there is something that does."""
        flow = self._flow
        if all(p.optional_to_start and p.optional_to_end for p in self._x_segments.paths(x)):
            return False
        finished: dict[int, bool] = {}
        for situations in self._situations.values():
            for situation, n in situations.known.items():
                place: Place | None = situations.find(situation, y)
                if place is not None:
                    finished[n] = situations.is_finished(place)
        allowed = {n for t in y.exits if t.is_anytime and any(e.is_anytime and implements_transition(t, e)
                                                             for e in x.exits) for n in self._after(t)}

        def back(s: Step) -> bool:
            return s.state in finished or flow.is_gap(s.state)

        result = False
        for n in sorted(finished):
            if finished[n]:
                continue
            for following in flow.next(n):
                if (following in finished or following in allowed or flow.is_permitted(following)
                        or flow.is_gap(following)):
                    continue
                result = True
                failure = flow.obligation(following, 0, nothing, lambda s: not back(s), back)
                if failure is None:
                    continue
                how = (f"by the {self._guard_names[following]}" if following in self._guard_names
                       else f"to {quoted(self.state(following))}")
                self._context.add("H10", Severity.ERROR, x, y, f"The choice segment {quoted(y)} can be left before its"
                                                               f" paths are finished, {how}, without coming back to it."
                                                               f" {quoted(x)} does not allow that.",
                                  self._names(flow.run_to(n), [n], failure.run))
                return False  # said once is enough
        return result

    def _check_segment(self, x: State, y: State) -> None:
        context = self._context
        interrupted = self._check_interruptions(x, y) or self._interrupted_above
        x_paths, y_paths = self._x_segments.paths(x), self._y_segments.paths(y)
        for p in x_paths:
            found = [q for q in y_paths if p.state.iri in q.state.implemented]
            if len(found) != 1:
                context.error("H4", p.state, y, f"{'More than one' if found else 'No'} path of the choice segment"
                                                f" {quoted(y)} implements the path {quoted(p.state)}.")
                continue
            q = found[0]
            for what, in_x, in_y in (("start", p.optional_to_start, q.optional_to_start),
                                     ("end", p.optional_to_end, q.optional_to_end)):
                if in_x != in_y:
                    context.error("H4", p.state, q.state, f"The path {quoted(q.state)} is"
                                                          f" {'optional' if in_y else 'mandatory'} to {what}, but"
                                                          f" {quoted(p.state)} is not.")
            check = BehaviorCheck._of_path(self, p, q, self.parts[self._part_of[self._number[y]]])
            check._interrupted_above = interrupted
            if check._read_path(self._open, interrupted):
                check._check_rules()
                check._check_segments()
        for q in y_paths:
            count = sum(p.state.iri in q.state.implemented for p in x_paths)
            if count != 1:
                context.error("H4", x, q.state, f"The path {quoted(q.state)} implements"
                                                f" {'several paths' if count else 'no path'} of the choice segment"
                                                f" {quoted(x)}, which must stay as it is.")

    # ---------------------------------------------------------------- macros

    def _check_macros(self) -> None:
        """Rule B18: where X calls a macro, Y must call the same one, or one that implements it."""
        for x in self.x_states.values():
            for macro in x.related(StandardPass.referencesMacroBehavior):
                for y in self._states(self._impl[x.iri]):
                    self._check_call(x, macro, y)

    def _check_call(self, x: State, macro: Element, y: State) -> None:
        context, top = self._context, self._top
        called = y.related(StandardPass.referencesMacroBehavior)
        x_macro = context.in_x(macro.iri)
        if any(c.iri == macro.iri for c in called):
            if isinstance(x_macro, SubjectBehavior) and any(t.is_flow for t in x_macro.transitions):
                i = next((i for i in (*top._interrupters_of_state(y), *self._timeouts_of(x, y))
                          if not i.permitted and not i.restarts), None)
                if i is not None:
                    context.not_supported(False, y, f"The {i.name} can interrupt the macro {quoted(macro)} of the"
                                                    f" specification, which {quoted(y)} calls directly. Whether its"
                                                    " rules still hold then is not checked yet.")
            return
        start = f"{quoted(x)} calls the macro {quoted(macro)}, but {quoted(y)}"
        if not called:
            context.error("B18", x, y, f"{start} calls none.")
            return
        own = y.macro_behavior
        if own is None:
            if context.in_x(called[0].iri) is not None:
                context.error("B18", x, y, f"{start} calls the macro {quoted(called[0])}.")
            else:
                context.add("M5", Severity.ERROR if context.mode is Mode.STRICT else Severity.NOT_CHECKED, x, y,
                            f"{start} calls the macro <{called[0].iri}>, which is not available. It may or may not"
                            " implement the required one.")
        elif macro.iri not in context.implemented_provided(own):
            context.error("B18", x, y, f"{start} calls the macro {quoted(own)}, which does not implement it.")
        elif isinstance(x_macro, SubjectBehavior):
            check = BehaviorCheck(context, self._implementers, self._x_exchanges, self._x_subject,
                                  [self.parts[self._part_of[self._number[y]]]], x_macro, [own])
            check._interrupters = [*top._interrupters_of_state(y), *self._timeouts_of(x, y)]
            check._limited = top._limited_in_state(y)
            check.run()
        else:
            context.not_supported(True, x, f"The macro that {quoted(x)} calls is not available.")

    # ---------------------------------------------------------------- texts

    def _names(self, *runs: Iterable[int]) -> list[str]:
        return [self._guard_names[n] if n in self._guard_names else self.state(n).name
                for run in runs for n in run if n not in self._between]


class _Parts:
    """What the joint runs of several subjects are built from (Java: JointRuns.Parts)."""

    def __init__(self, check: BehaviorCheck, exchanges: list[Exchange]):
        self._check = check
        self.subjects = check.parts
        self.exchanges = exchanges
        """Message exchanges of Y, for every subject in a group."""
        self._matters = {y for ys in check._impl.values() for y in ys}
        self._exits: dict[int, list[Transition]] = {}

    def state(self, number: int) -> State:
        return self._check.state(number)

    def part(self, number: int) -> int:
        return self._check._part_of[number]

    def initial(self, part: int) -> int:
        first = self._check._y_behaviors[part].initial_state
        assert first is not None
        return self._check.number(first)

    def exits(self, number: int) -> list[Transition]:
        known = self._exits.get(number)
        if known is None:
            known = self._exits[number] = self._check.exits(number)
        return known

    def target(self, t: Transition) -> int:
        return self._check.target_of(t)

    def matters(self, number: int) -> bool:
        """Whether a state implements one of X."""
        return number in self._matters

    def fits(self, sent: Element | None, expected: Element | None) -> bool:
        """Whether a message can be received as another one."""
        return (sent is None or expected is None
                or self._check._context.messages.match(sent, expected) is Match.YES)

    def is_in_specification(self, receive: Transition) -> bool:
        """Whether X itself says when this message comes."""
        check = self._check
        messages = check._context.messages
        return (any(implements_transition(receive, x) for x in check._x_behavior.transitions)
                or receive.message_type is not None
                and any(e.receiver is not None and e.receiver.iri == check._x_subject.iri and e.message is not None
                        and messages.match(receive.message_type, e.message) is Match.YES for e in check._x_exchanges))


# -------------------------------------------------------------------- helpers

def _source(t: Transition) -> State:
    """The origin of a transition that is known to have one: others are not supported and reported before."""
    assert t.source is not None
    return t.source


def _target(t: Transition) -> State:
    assert t.target is not None
    return t.target


def _is_loose(t: Transition) -> bool:
    """Whether a transition only says that something comes some time later or before."""
    return _is_of_group(t) or t.alps_type in (AlpsTransitionType.TRIGGER, AlpsTransitionType.PRECEDENCE)


def _is_of_group(t: Transition) -> bool:
    """Whether a transition begins or ends at a group. It demands all members, so a way through one of them alone is not
    what Y draws. Every other transition is taken as it is drawn (C2)."""
    return t.is_flow and any(s is not None and s.kind is StateKind.GROUP for s in (t.source, t.target))


def _targets(demands: Iterable[Edge]) -> list[State]:
    return list(dict.fromkeys(s for e in demands for s in e.targets))


def _kind(e: State | Transition) -> str:
    kind: Enum = e.kind
    return kind.name.lower().replace("_", " ")


def _bound(x: State, property_iri: str, otherwise: int) -> int:
    for v in x.values(property_iri):
        text = strip(v)
        # not a number (as Java's Integer.parseInt reads it): no bound, as for "*"
        if _INTEGER.fullmatch(text) and 0 <= int(text) <= _NO_LIMIT:
            return int(text)
    return otherwise
