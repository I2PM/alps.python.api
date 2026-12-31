"""Flattens a choice segment (rule H1; the Java module's Situations): every combination of where its paths are becomes a
situation of its own, with steps between them. Segments in a path are flattened in the same way, as a part of the place
where that path is."""

from __future__ import annotations

from collections import deque
from typing import NamedTuple

from ._segments import Segments
from ._views import State, Transition


class Place(NamedTuple):
    """Where a path is: the state in it, or the path itself when it is finished. Before it starts there is None instead.
    ``inner``: where the paths of the state are if it is a choice segment itself, else empty."""

    state: State
    inner: tuple[Place | None, ...]


class Situation(NamedTuple):
    """The state the run entered last (None if it only finished a path) together with where all paths are."""

    entered: State | None
    at: tuple[Place | None, ...]


class SituationStep(NamedTuple):
    """A step to another situation. ``by`` is None for the start of a path."""

    by: Transition | None
    to: Situation


class Situations:
    def __init__(self, segments: Segments, segment: State, part: int):
        self._segments = segments
        self.segment = segment
        self.part = part
        # the number of each situation, and those whose steps are not known yet
        self.known: dict[Situation, int] = {}
        self.todo: deque[Situation] = deque()
        # what stands for the time after the segment if an abstract model leaves that open, or -1
        self.gap = -1

    def start(self) -> Situation:
        return Situation(self.segment, self._enter(self.segment).inner)

    def _enter(self, s: State) -> Place:
        return Place(s, (None,) * len(self._segments.paths(s)))

    def steps(self, now: Situation) -> list[SituationStep]:
        return self._steps(self.segment, now.at)

    def _steps(self, of: State, at: tuple[Place | None, ...]) -> list[SituationStep]:
        result = []
        for p, path in enumerate(self._segments.paths(of)):
            place = at[p]
            if place is None:
                result.append(SituationStep(None, Situation(path.first, _with(at, p, self._enter(path.first)))))
                continue
            if place.state is path.state:
                continue
            finished = self._can_leave(place)
            for t in place.state.exits:
                if not finished and not t.is_anytime:
                    continue
                target = t.target
                assert target is not None
                result.append(SituationStep(t, Situation(None if target is path.state else target,
                                                         _with(at, p, self._enter(target)))))
            for s in self._steps(place.state, place.inner):
                result.append(SituationStep(s.by, Situation(s.to.entered, _with(at, p, Place(place.state, s.to.at)))))
        return result

    def can_leave(self, now: Situation) -> bool:
        return self._can_leave(Place(self.segment, now.at))

    def _can_leave(self, place: Place) -> bool:
        """Whether every path of a segment is finished or need not be (H2). Every other state can be left."""
        if not place.inner:
            return True
        for path, at in zip(self._segments.paths(place.state), place.inner):
            if at is None:
                if not path.optional_to_start:
                    return False
            # a state without an exit finishes its path
            elif (at.state is not path.state and not path.optional_to_end
                    and not (not at.state.exits and self._can_leave(at))):
                return False
        return True

    def jump(self, now: Situation | None, target: State) -> Situation:
        """Rule H7: where a guard continues that jumps to a state in a path. The other paths stay where they are; if
        the segment was not active (``now`` is None), they have not started."""
        place = self._enter(self.segment) if now is None else Place(self.segment, now.at)
        return Situation(target, self._jump(place, target).inner)

    def _jump(self, origin: Place, target: State) -> Place:
        for p, path in enumerate(self._segments.paths(origin.state)):
            for s in path.inner:
                if s is target:
                    return Place(origin.state, _with(origin.inner, p, self._enter(target)))
                if all(q not in self._segments.paths(s) for q in self._segments.paths_around(target)):
                    continue
                now = origin.inner[p]
                inside = self._jump(now if now is not None and now.state is s else self._enter(s), target)
                return Place(origin.state, _with(origin.inner, p, inside))
        raise ValueError(target.iri)

    def find(self, now: Situation, wanted: State) -> Place | None:
        """Where the paths of a segment are while it is active in a situation, or None."""
        return _find(Place(self.segment, now.at), wanted)

    def is_finished(self, place: Place) -> bool:
        return self._can_leave(place)


def _with(at: tuple[Place | None, ...], p: int, place: Place) -> tuple[Place | None, ...]:
    return at[:p] + (place,) + at[p + 1:]


def _find(place: Place | None, wanted: State) -> Place | None:
    if place is None:
        return None
    if place.state is wanted:
        return place
    return next((found for p in place.inner if (found := _find(p, wanted)) is not None), None)
