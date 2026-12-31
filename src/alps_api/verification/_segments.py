"""The choice segments of a behavior (rules H1 to H10; the Java module's Segments): groups of paths that run in any
sequence, their steps mixed."""

from __future__ import annotations

from collections.abc import Iterable
from typing import NamedTuple

from ..elements import StateKind
from ..vocab import StandardPass
from ._guard import Guard
from ._names import quoted
from ._views import Element, State, SubjectBehavior, Transition


class Path:
    """One path: where it starts, and the states in it, but not what lies in a choice segment among them. A transition
    to the path itself finishes it."""

    def __init__(self, state: State, first: State, inner: Iterable[State], optional_to_start: bool,
                 optional_to_end: bool):
        self.state = state
        self.first = first
        self.inner = tuple(inner)
        self.optional_to_start = optional_to_start
        self.optional_to_end = optional_to_end
        self._inner_set = frozenset(self.inner)

    def has_inside(self, s: State | None) -> bool:
        return s in self._inner_set

    def contains(self, s: State | None) -> bool:
        return s is self.state or s in self._inner_set

    def transitions(self, behavior: SubjectBehavior) -> list[Transition]:
        """The transitions inside the path, with those that finish it, but without the one to its first state."""
        return [t for t in behavior.transitions if self.has_inside(t.source) and self.contains(t.target)]


class Problem(NamedTuple):
    """Something wrong with a behavior itself, whatever it implements (H6). ``incomplete``: whether something is only
    missing, which is no mistake in a specification."""

    element: Element
    message: str
    incomplete: bool = False


class Segments:
    """Do not create it: ``Segments.of`` reads the segments of each behavior only once."""

    def __init__(self, behavior: SubjectBehavior):
        self._paths: dict[State, list[Path]] = {}
        self._path_of: dict[State, Path] = {}
        self.problems: list[Problem] = []
        for s in behavior.all_states:
            if s.kind is StateKind.CHOICE_SEGMENT:
                self._read(s, behavior)
        for s in behavior.all_states:
            if (s.kind is StateKind.CHOICE_SEGMENT_PATH
                    and all(p.state is not s for paths in self._paths.values() for p in paths)
                    and all(p.element is not s for p in self.problems)):
                self.problems.append(Problem(s, f"The path {quoted(s)} lies in no choice segment of its behavior."))
        for s in self._paths:
            if any(p in self._paths[s] for p in self.paths_around(s)):
                self.problems.append(Problem(s, f"The choice segment {quoted(s)} lies in itself."))
                return
        if not self.is_empty:
            self._check(behavior)

    @staticmethod
    def of(behavior: SubjectBehavior) -> Segments:
        known = behavior.document.segments.get(behavior)
        if known is None:
            known = behavior.document.segments[behavior] = Segments(behavior)
        return known

    def _read(self, segment: State, behavior: SubjectBehavior) -> None:
        own = []
        for p in segment.inner_states:
            if p.kind is not StateKind.CHOICE_SEGMENT_PATH:
                self.problems.append(Problem(p, f"{quoted(p)} lies in the choice segment {quoted(segment)}, but in none"
                                                " of its paths."))
                continue
            inner: dict[State, None] = {}
            deeper: set[State] = set()  # some tools list these in the outer path too
            todo = list(p.inner_states)
            for s in todo:  # grows meanwhile
                if s in inner:
                    continue
                inner[s] = None
                if s.kind is StateKind.CHOICE_SEGMENT:
                    deeper.update(s.within)
                else:
                    todo += s.inner_states
            for s in deeper:
                inner.pop(s, None)
            first = p.initial_inner_state
            if first is None:
                first = next((t.target for t in behavior.transitions if t.source is p and t.target is not None), None)
            if first is None or first not in inner:
                self.problems.append(Problem(p, f"The path {quoted(p)} has no first state."))
                continue
            path = Path(p, first, inner,
                        _is_true(p, StandardPass.isOptionalToStartChoiceSegmentPath,
                                 StandardPass.OptionalToStartChoiceSegmentPath),
                        _is_true(p, StandardPass.isOptionalToEndChoiceSegmentPath,
                                 StandardPass.OptionalToEndChoiceSegmentPath))
            own.append(path)
            self._path_of[p] = path
            for s in inner:
                other = self._path_of.get(s)
                self._path_of[s] = path
                if other is not None:
                    self.problems.append(Problem(s, f"{quoted(s)} lies in the paths {quoted(other.state)} and"
                                                    f" {quoted(p)}."))
        self._paths[segment] = own

    def _check(self, behavior: SubjectBehavior) -> None:
        for t in behavior.transitions:
            if not t.is_flow or t.source is None or t.target is None:
                continue
            origin = self._path_of.get(t.source)
            target = self._path_of.get(t.target)
            if origin is target:
                continue
            if origin is not None:
                what = f" leaves the path {quoted(origin.state)}"
            else:
                assert target is not None
                what = f" leads into the path {quoted(target.state)}"
            self.problems.append(Problem(t, f"The transition {quoted(t)}{what}. Only the whole choice segment can be"
                                            " entered and left."))
        for s, path in self._path_of.items():
            if s.is_end_state or s.is_return:
                self.problems.append(Problem(s, f"{quoted(s)} ends the behavior inside the path {quoted(path.state)}."))
        for segment in self._paths:
            if segment not in self._path_of and not segment.is_end_state and not segment.exits:
                self.problems.append(Problem(segment, f"No transition leaves the choice segment {quoted(segment)}.",
                                             True))

    @property
    def is_empty(self) -> bool:
        return not self._paths

    @property
    def segments(self) -> list[State]:
        return list(self._paths)

    def paths(self, segment: State) -> list[Path]:
        return self._paths.get(segment, [])

    def paths_around(self, s: State) -> list[Path]:
        """The paths around a state, from the inside to the outside; more than one if choice segments are nested."""
        result: list[Path] = []
        p = self._path_of.get(s)
        while p is not None and p not in result:
            result.append(p)
            p = self._path_of.get(self.segment_of(p))
        return result

    def segment_of(self, path: Path) -> State:
        return next(segment for segment, paths in self._paths.items() if path in paths)

    def path_of(self, s: State) -> Path | None:
        """The path a state lies in or is; None for all others. If segments are nested, it is the innermost one."""
        return self._path_of.get(s)

    def with_inside(self, guard: Guard, wrong: list[str]) -> Guard | None:
        """Rule H7: a guard guards a choice segment as a whole or not at all. Returns the guard with the segments and
        all states in them, or None after adding what is wrong to ``wrong``."""
        states = dict.fromkeys(guard.states)
        for segment in self._paths:
            if segment in self._path_of:
                continue  # guarded with the segment around it
            inside = segment.within
            # a path or segment that is named stands for all states in it
            named: set[State] = set()
            for s in inside:
                if not guard.names(s):
                    continue
                named.add(s)
                if s.kind is not StateKind.GROUP:
                    named.update(s.within)
            if not guard.names(segment):
                if not named:
                    continue
                if any(s not in named and s.kind not in _CONTAINERS for s in inside):
                    wrong.append(f"guards only a part of the choice segment {quoted(segment)}. It must guard all of it"
                                 " or nothing")
            states[segment] = None
            states.update(dict.fromkeys(inside))
        if wrong:
            return None
        return Guard(guard.behavior, guard.first, states, guard.whole, guard.returns, guard.jumps, guard.ends)

    def is_inside(self, t: Transition) -> bool:
        return t.source in self._path_of or t.target in self._path_of


_CONTAINERS = (StateKind.GROUP, StateKind.CHOICE_SEGMENT, StateKind.CHOICE_SEGMENT_PATH)


def _is_true(path: State, property_iri: str, type_iri: str) -> bool:
    return path.has_type(type_iri) or any(v.lower() == "true" or v == "1" for v in path.values(property_iri))
