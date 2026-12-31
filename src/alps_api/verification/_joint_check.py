"""The rules about order for a behavior of X that several subjects of Y share (rule S11; the Java module's JointCheck):
what must come after, what must come before, and what must not come after a state, in every joint run of them. In
contrast to a single subject, others go on while one is in a state. So a state counts as done when it is left, and as
started when it is entered."""

from __future__ import annotations

from collections.abc import Iterable, Sequence
from typing import TYPE_CHECKING, NamedTuple

from ..elements import AlpsTransitionType
from ..vocab import Alps
from ._context import Context
from ._edge import Edge, bits_of, demanded, describe, implements_transition, names_of, origins_of
from ._joint_runs import JointRuns, Memory, Node, never, nothing
from ._names import joined, quoted
from ._views import Element, State, Transition
from .results import Severity

if TYPE_CHECKING:
    from ._behavior_check import BehaviorCheck, _Parts


class _Violation(NamedTuple):
    rule: str
    severity: Severity
    x: Element
    y: Element
    message: str
    run: list[str]


class _Goal:
    """What has to come: all targets of one of the demands."""

    def __init__(self, demands: Sequence[Edge]):
        self.targets = list(dict.fromkeys(s for e in demands for s in e.targets))
        self._enough = [bits_of(e.targets, self.targets) for e in demands]

    def is_reached(self, memory: int) -> bool:
        return any(memory & m == m for m in self._enough)


class JointCheck:
    _runs: JointRuns
    _found: dict[str, _Violation]

    def __init__(self, context: Context, check: BehaviorCheck, parts: _Parts):
        self._context = context
        self._check = check
        self._parts = parts

    def run(self) -> None:
        context = self._context
        # Every run found here can really happen, if messages from outside may come at any time.
        possible = self._violations(False, False)
        if possible is None:
            return
        first = self._runs
        self._check_reachability()
        waits_for_others = bool(first.informed)
        certain = self._violations(False, True) if waits_for_others else possible
        certain_incomplete = self._runs.incomplete
        # Every possible run is in here, but maybe others too.
        everything = self._violations(True, False) if first.incomplete else possible
        all_certain = self._violations(True, True) if waits_for_others and certain_incomplete else certain
        if certain is None or everything is None or all_certain is None:
            return
        undecided = any(k not in possible for k in everything)
        for key, violation in possible.items():
            v = certain.get(key, violation)
            if v.severity is Severity.NOTE or key in certain:
                context.add(v.rule, v.severity, v.x, v.y, v.message, v.run)
            elif key in all_certain:
                undecided = True
            else:
                context.add("S11", Severity.WARNING, v.x, v.y, f"{v.message} This cannot happen if"
                                                               f" {joined(first.informed, ' and ')} always pass(es)"
                                                               " things on in the right order and to the right process."
                                                               " That is not checked.", v.run)
        if undecided:
            context.not_supported(False, self._parts.subjects[0], "More and more messages can wait between"
                                                                  f" {self._check.who()}, so not every rule could be"
                                                                  " decided for all their runs.")

    def _violations(self, unbounded: bool, after_news: bool) -> dict[str, _Violation] | None:
        self._runs = JointRuns(self._parts, unbounded, after_news)
        if self._runs.too_large:
            self._context.not_supported(False, self._parts.subjects[0], "There are too many ways how"
                                                                        f" {self._check.who()} can work together. The"
                                                                        " order of their states was not checked.")
            return None
        self._found = {}
        self._check_triggers()
        self._check_precedences()
        self._check_group_origins()
        self._check_flow_restrictors()
        return self._found

    def _add(self, key: str, rule: str, severity: Severity, x: Element, y: Element, message: str,
             run: Iterable[int]) -> None:
        if key not in self._found:
            self._found[key] = _Violation(rule, severity, x, y, message, self._names(run))

    def _names(self, run: Iterable[int]) -> list[str]:
        parts = self._parts
        return [f"{parts.subjects[parts.part(s)].name}: {parts.state(s).name}"
                for n in run for s in self._runs.nodes[n].entered]

    def _numbers(self, s: State) -> set[int]:
        return self._check.impl((s,))

    # ---------------------------------------------------------------- what must come after

    def _check_triggers(self) -> None:
        check, parts = self._check, self._parts
        for x in check.x_states.values():
            own = [e for e in check.edges if not e.from_group and x in e.origins]
            demands = [e for e in own if e.triggers and check.is_implemented(e.targets)]
            known = [e for e in own if e.transition.is_flow]
            outcomes = [e for e in known if check.is_implemented(e.targets)]
            free = len(outcomes) < len(known)
            for y in sorted(self._numbers(x)):
                open_demands = [e for e in demands if not check.is_merged(y, e)]
                strict = not free and bool(open_demands) and len(open_demands) == len(demands)
                if strict and not (x.is_end_state and parts.state(y).is_end_state):
                    self._check_staying(y, outcomes)
                for t in parts.exits(y):
                    labelled = [e for e in known if implements_transition(t, e.transition)]
                    if not labelled and strict:
                        self._check_exit(y, t, outcomes, False)
                    for e in labelled:
                        if not check.is_implemented(e.targets):
                            continue
                        if e.triggers and not check.is_merged(y, e):
                            self._check_exit(y, t, [e], True)
                        if e.type is AlpsTransitionType.PRECEDENCE:
                            self._check_possible(y, t, e)

    def _bits(self, states: Iterable[State]) -> dict[int, int]:
        """For the numbers that implement these states of X, one bit for each of them."""
        result: dict[int, int] = {}
        for i, s in enumerate(states):
            for y in self._numbers(s):
                result[y] = result.get(y, 0) | 1 << i
        return result

    def _entering(self, states: Iterable[State]) -> Memory:
        bits = self._bits(states)

        def memory(node: Node, m: int) -> int:
            for s in node.entered:
                m |= bits.get(s, 0)
            return m

        return memory

    def _check_staying(self, y: int, outcomes: list[Edge]) -> None:
        """That everything ends while one part is still in ``y``."""
        runs = self._runs
        goal = _Goal(outcomes)
        if len(goal.targets) > 30:
            return  # reported with its exits

        def stop(node: int, memory: int) -> bool:
            return goal.is_reached(memory) or runs.nodes[node].left == y

        steps = runs.explore(runs.entering(y), self._entering(goal.targets), stop)
        for s in steps:
            if stop(*s) or not runs.can_end(s[0]):
                continue
            e = outcomes[0]
            state = self._parts.state(y)
            self._add(f"stay {e.transition.iri} {y}", e.rule, Severity.ERROR, e.transition, state,
                      f"The process can end in {quoted(state)}, but {demanded(outcomes)} must come after it."
                      f"{self._waiting(s[0])}", runs.run(steps, s))
            return

    def _check_exit(self, y: int, t: Transition, demands: list[Edge], known: bool) -> None:
        runs = self._runs
        start = runs.leaving(y, t)
        if not start:
            return
        e = demands[0]
        goal = _Goal(demands)
        if len(goal.targets) > 30:
            self._context.not_supported(True, e.transition, f"The origin of {describe(e)} has too many targets to check"
                                                            " additional exits.")
            return
        memory = self._entering(goal.targets)

        def done(node: int, m: int) -> bool:
            return goal.is_reached(m) or not known and y in runs.nodes[node].entered

        steps = runs.explore(start, memory, done)
        key = f"{t.iri} {e.transition.iri}"
        state = self._parts.state(y)
        after = f"After leaving {quoted(state)} by {quoted(t)}"
        what = demanded(demands)
        for s in steps:
            if done(*s) or not runs.can_end(s[0]):
                continue
            self._add(f"end {key}", e.rule, Severity.ERROR, e.transition, state,
                      f"{after} the process can end without {what}.{self._waiting(s[0])}", runs.run(steps, s))
            return
        if runs.incomplete:
            return  # the way there may be among the runs left out
        good = runs.hopeful(steps, memory, lambda node, m: not done(node, m), done)
        bad = next((s for s in steps if s not in good), None)
        if bad is None:
            return
        if not good:
            self._add(f"never {key}", "B16", Severity.ERROR if known else Severity.NOTE, e.transition, state,
                      f"{after}, {what} can never be reached.", runs.run(steps, bad))
        else:
            self._add(f"trapped {key}", "B16", Severity.NOTE, e.transition, state,
                      f"{after} the process can get to where {what} can no longer be reached.", runs.run(steps, bad))

    def _check_possible(self, y: int, t: Transition, e: Edge) -> None:
        """Precedence alone demands nothing after A, but its exit must be able to lead to B."""
        runs = self._runs
        start = runs.leaving(y, t)
        if not start or runs.incomplete:
            return
        reached = {s for node, _ in runs.explore(start, nothing, never) for s in runs.nodes[node].entered}
        state = self._parts.state(y)
        for b in e.targets:
            if reached.isdisjoint(self._numbers(b)):
                self._add(f"possible {t.iri} {b.iri}", "B16", Severity.ERROR, e.transition, state,
                          f"After leaving {quoted(state)} by {quoted(t)}, {quoted(b)} can never be reached.", ())

    def _waiting(self, node: int) -> str:
        """Who waits for a message that never comes."""
        parts = self._parts
        everyone = [f"{quoted(parts.subjects[parts.part(self._check.number(s))])} stays in {quoted(s)}"
                    for s in self._runs.unfinished(node)]
        return f" {' and '.join(everyone)} forever." if everyone else ""

    # ---------------------------------------------------------------- what must come before

    def _check_precedences(self) -> None:
        before: dict[State, list[Edge]] = {}
        for e in self._check.edges:
            if e.precedes:
                for b in e.targets:
                    before.setdefault(b, []).append(e)
        for b, rules in before.items():
            self._check_before(b, rules)

    def _check_before(self, b: State, rules: list[Edge]) -> None:
        check, runs = self._check, self._runs
        targets = self._numbers(b)
        if not targets or b.is_initial_state or check.may_come_first(b):
            return
        if not all(check.is_implemented(e.origins) for e in rules):
            return
        # one bit for all single origins, and one for each member of a group
        members = list(dict.fromkeys(s for e in rules if e.from_group for s in e.origins))
        if len(members) > 30:
            self._context.not_supported(True, b, f"The groups before {quoted(b)} have too many states.")
            return
        bits = {y: m << 1 for y, m in self._bits(members).items()}
        for e in rules:
            if not e.from_group:
                for y in check.impl(e.origins):
                    bits[y] = bits.get(y, 0) | 1
        enough = [1, *(bits_of(e.origins, members, 2) for e in rules if e.from_group)]

        def allowed(m: int) -> bool:
            return any(m & n == n for n in enough)

        steps = runs.explore([0], lambda node, m: m | bits.get(node.left, 0), lambda _, m: allowed(m))
        for s in steps:
            for y in runs.nodes[s[0]].entered:
                # One state for both, B and what must come before it, is fine (B11).
                if y not in targets or allowed(s[1] | bits.get(y, 0)):
                    continue
                e = rules[0]
                state = self._parts.state(y)
                self._add(f"before {b.iri}", e.rule, Severity.ERROR, e.transition, state,
                          f"{quoted(state)} can come before {origins_of(rules)} is done.", runs.run(steps, s))
                return

    # ---------------------------------------------------------------- groups of states, flow restrictors

    def _check_group_origins(self) -> None:
        check, parts, runs = self._check, self._parts, self._runs
        for e in check.edges:
            if not e.from_group or not e.transition.is_flow or not check.is_implemented(e.origins):
                continue
            bits = self._bits(e.origins)
            everything = (1 << len(e.origins)) - 1

            def visited(node: Node, m: int, bits: dict[int, int] = bits) -> int:
                m |= bits.get(node.left, 0)
                for s in node.entered:
                    if s in bits and not parts.exits(s):  # a state without exits is never left
                        m |= bits[s]
                return m

            origins = names_of(e.origins)
            first = parts.subjects[0]
            if all(m != everything for _, m in runs.explore([0], visited, never)):
                if not runs.incomplete:
                    self._add(f"all {e.transition.iri}", "B13", Severity.ERROR, e.transition, first,
                              f"No run visits all of {origins}, but only together they lead to {names_of(e.targets)}.",
                              ())
                continue
            if not e.triggers or not check.is_implemented(e.targets):
                continue
            for c in e.targets:
                self._check_after_group(e, c, visited, everything)

    def _check_after_group(self, e: Edge, c: State, visited: Memory, everything: int) -> None:
        runs = self._runs
        members = self._check.impl(e.origins)
        targets = self._numbers(c)
        done = everything + 1

        def memory(node: Node, m: int) -> int:
            now = visited(node, m & everything)
            if now == everything and any(s in targets for s in node.entered):
                return now | done
            return now if node.left in members else now | m & done

        def owing(_node: int, m: int) -> bool:
            return m == everything

        after = runs.explore([0], memory, never)
        first = self._parts.subjects[0]
        key = f"{e.transition.iri} {c.iri}"
        end = next((s for s in after if owing(*s) and runs.can_end(s[0])), None)
        if end is not None:
            self._add(f"group {key}", "B13", Severity.ERROR, e.transition, first,
                      f"After {names_of(e.origins)} the process can end without {quoted(c)}.{self._waiting(end[0])}",
                      runs.run(after, end))
        elif not runs.incomplete:
            good = runs.hopeful(after, memory, owing, never)
            bad = next((s for s in after if s not in good), None)
            if bad is not None:
                self._add(f"trapped {key}", "B13", Severity.NOTE, e.transition, first,
                          f"After {names_of(e.origins)} the process can get to where it can no longer reach"
                          f" {quoted(c)}.", runs.run(after, bad))

    def _check_flow_restrictors(self) -> None:
        for e in self._check.edges:
            if e.type is AlpsTransitionType.FLOW_RESTRICTOR:
                self._restrict(e, e.origins, e.targets)
                if any(v in ("true", "1") for v in e.transition.values(Alps.isBiDirectional)):
                    self._restrict(e, e.targets, e.origins)

    def _restrict(self, e: Edge, origins: Iterable[State], targets: Iterable[State]) -> None:
        runs, parts = self._runs, self._parts
        forbidden = self._check.impl(targets)
        for y in sorted(self._check.impl(origins)):
            state = parts.state(y)
            # At the start all parts begin at once, so any of them may be the later one.
            at_once = runs.nodes[0].entered
            other = next((s for s in at_once if s != y and s in forbidden), None) if y in at_once else None
            if other is not None:
                self._add_restricted(e, y, state, other, [0])
                continue
            start = runs.entering(y)
            steps = runs.explore(sorted({m for n in start for m in runs.next(n)}), nothing, never)
            for s in steps:
                b = runs.nodes[s[0]].entered[0]
                if b not in forbidden:
                    continue
                everything = runs.explore(start, lambda _node, _m: 1, never)
                last = (s[0], 1)
                self._add_restricted(e, y, state, b, runs.run(steps, s) if everything.get(last) is None
                                     else runs.run(everything, last))
                break

    def _add_restricted(self, e: Edge, y: int, state: State, later: int, run: list[int]) -> None:
        self._add(f"restrict {e.transition.iri} {y}", "B10", Severity.ERROR, e.transition, state,
                  f"{quoted(self._parts.state(later))} can come after {quoted(state)}, which a flow restrictor forbids.",
                  run)

    def _check_reachability(self) -> None:
        if self._runs.incomplete:
            return
        for x in self._check.x_states.values():
            for y in sorted(self._numbers(x)):
                if not self._runs.entering(y):
                    state = self._parts.state(y)
                    self._context.add("M2", Severity.WARNING, x, state, f"{quoted(state)} implements {quoted(x)}, but"
                                                                        " no run ever gets there.")
