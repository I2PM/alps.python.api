"""The runs through a behavior, as a graph of numbered states (the Java module's Flow). The questions the behavior rules
ask are answered by searching pairs of a state and a memory (which of the interesting states the run has visited)."""

from __future__ import annotations

from bisect import insort
from collections.abc import Callable, Iterable
from enum import Enum, auto
from typing import NamedTuple


class Step(NamedTuple):
    """A state of the behavior together with what the run remembers."""

    state: int
    memory: int


class FailureKind(Enum):
    ENDS = auto()
    """The run can end without it."""
    UNREACHABLE = auto()
    """It can never happen, whatever the run does."""
    TRAPPED = auto()
    """The run can get to where it can never happen any more."""


class Failure(NamedTuple):
    """Why an obligation can fail, with an example run."""

    kind: FailureKind
    run: list[int]


#: The memory after entering a state, from the state and the memory before
Remember = Callable[[int, int], int]
Test = Callable[[Step], bool]


def nothing(_state: int, _memory: int) -> int:
    """Remembers nothing."""
    return 0


def never(_step: Step) -> bool:
    return False


class Flow:
    def __init__(self) -> None:
        self._next: list[list[int]] = []  # sorted
        self._ends: set[int] = set()
        # states that stand for a guard interrupting the state before
        self._guards: set[int] = set()
        # those of them that the specification has too, so that what they skip is allowed
        self._permitted: set[int] = set()
        # places where a more detailed model can still add something, so that nothing is certain about them (C2)
        self._gaps: set[int] = set()
        self.initial = -1

    def add_state(self, end: bool) -> int:
        number = len(self._next)
        self._next.append([])
        if end:
            self._ends.add(number)
        return number

    def add_guard(self, interrupted: int, end: bool, allowed: bool) -> int:
        """Adds the interruption of ``interrupted`` by a guard."""
        guard = self.add_state(end)
        self._guards.add(guard)
        if allowed:
            self._permitted.add(guard)
        self.add_transition(interrupted, guard)
        return guard

    def set_end(self, state: int) -> None:
        self._ends.add(state)

    def set_gap(self, state: int) -> None:
        self._gaps.add(state)

    def is_gap(self, state: int) -> bool:
        return state in self._gaps

    def is_permitted(self, state: int) -> bool:
        return state in self._permitted

    def additional_guards(self, state: int) -> list[int]:
        """The guards that can interrupt a state without the specification having them."""
        return [n for n in self._next[state] if n in self._guards and n not in self._permitted]

    def next(self, state: int) -> list[int]:
        """The numbers after this one, in ascending order. Not to be changed."""
        return self._next[state]

    def add_transition(self, source: int, target: int) -> None:
        if target not in self._next[source]:
            insort(self._next[source], target)

    def can_end(self, state: int) -> bool:
        # waiting for a guard is no way on
        return state in self._ends or state not in self._guards and all(n in self._guards for n in self._next[state])

    def reachable(self, start: Iterable[int]) -> set[int]:
        """All states a run can be in after ``start``, including the start states themselves."""
        seen = set(start)
        todo = list(seen)
        while todo:
            for n in self._next[todo.pop()]:
                if n not in seen:
                    seen.add(n)
                    todo.append(n)
        return seen

    def is_in_loop(self, state: int, same: Callable[[int], bool]) -> bool:
        """Whether a run can come back to ``state`` (all numbers of it are the ``same``), other than by a permitted
        guard."""
        return any(self.find(n, 0, nothing, lambda s: same(s.state), never) is not None for n in self._next[state])

    def run_to(self, state: int) -> list[int]:
        """The shortest run from the initial state to ``state``, without ``state`` itself; empty if there is none."""
        if self.initial < 0:
            return []
        run = self.find_all(self.initial, 0, nothing, lambda s: s.state == state, never)
        return [] if run is None else run[:-1]

    def find(self, start: int, memory: int, remember: Remember, wanted: Test, stop: Test) -> list[int] | None:
        """The shortest run from ``start`` to a step that ``wanted`` accepts, or None. The memory of a step follows
        from the state entered and the memory before; runs are not followed beyond steps that ``stop`` accepts, nor
        into permitted guards."""
        permitted = self._permitted
        return _first(self._explore(start, memory, remember, wanted, lambda s: stop(s) or s.state in permitted),
                      lambda s: wanted(s) and s.state not in permitted)

    def find_all(self, start: int, memory: int, remember: Remember, wanted: Test, stop: Test) -> list[int] | None:
        """The same, but also through permitted guards."""
        return _first(self._explore(start, memory, remember, wanted, stop), wanted)

    def obligation(self, start: int, memory: int, remember: Remember, owing: Test, settling: Test) -> Failure | None:
        """Whether every run from ``start`` fulfils an obligation. A step owes something as long as ``owing`` accepts
        it; ``settling`` accepts the steps after which a run need not be followed. A permitted guard settles
        everything. Returns None if every run does, else why not."""
        permitted = self._permitted

        def is_open(s: Step) -> bool:
            return s.state not in permitted and owing(s)

        def settled(s: Step) -> bool:
            return s.state in permitted or settling(s)

        origin = self._explore(start, memory, remember, never, settled)
        good: set[Step] = set()
        back: dict[Step, list[Step]] = {}
        for s in origin:
            if not is_open(s):
                good.add(s)
            if settled(s):
                continue
            for n in self._next[s.state]:
                back.setdefault(Step(n, remember(n, s.memory)), []).append(s)
        # everything from which a step that owes nothing can be reached
        todo = list(good)
        while todo:
            for s in back.get(todo.pop(), ()):
                if s not in good:
                    good.add(s)
                    todo.append(s)
        for s in origin:
            if self.can_end(s.state) and is_open(s):
                return Failure(FailureKind.ENDS, _run(origin, s))
        if next(iter(origin)) not in good:
            return Failure(FailureKind.UNREACHABLE, [start])
        for s in origin:
            if s not in good:
                return Failure(FailureKind.TRAPPED, _run(origin, s))
        return None

    def _explore(self, start: int, memory: int, remember: Remember, wanted: Test, stop: Test) -> dict[Step, Step | None]:
        """All steps in the order of a breadth-first search, each with the step it was first reached from."""
        first = Step(start, remember(start, memory))
        origin: dict[Step, Step | None] = {first: None}
        todo = [first]
        for s in todo:  # grows meanwhile
            if wanted(s):
                return origin
            if stop(s):
                continue
            for n in self._next[s.state]:
                t = Step(n, remember(n, s.memory))
                if t not in origin:
                    origin[t] = s
                    todo.append(t)
        return origin


def _first(origin: dict[Step, Step | None], wanted: Test) -> list[int] | None:
    return next((_run(origin, s) for s in origin if wanted(s)), None)


def _run(origin: dict[Step, Step | None], end: Step) -> list[int]:
    run = []
    s: Step | None = end
    while s is not None:
        run.append(s.state)
        s = origin[s]
    run.reverse()
    return run
