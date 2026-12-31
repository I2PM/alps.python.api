"""Guards of a subject, seen from the behavior they guard (rules B20 to B23; the Java module's Guard)."""

from __future__ import annotations

from collections.abc import Iterable
from enum import Enum, auto
from functools import cached_property

from ..elements import StateKind
from ..vocab import StandardPass
from ._views import ProcessModel, State, Subject, SubjectBehavior


class GuardStatus(Enum):
    """Whether a guard can interrupt the normal behavior of its subject at all (B27)."""

    ACTIVE = auto()
    DEACTIVATED = auto()
    UNCLEAR = auto()


class Guard:
    """A guard. Two with the same content are equal.

    behavior: what the guard does; first: the state it starts in; states: the states it guards, empty if it guards the
    whole behavior; whole: whether it guards the whole behavior; returns: whether it can return to the interrupted
    state; jumps: the states of the guarded behavior where it can continue instead; ends: whether the process can end
    inside the guard.
    """

    def __init__(self, behavior: SubjectBehavior, first: State, states: Iterable[State], whole: bool, returns: bool,
                 jumps: Iterable[State], ends: bool):
        self.behavior = behavior
        self.first = first
        self.states = tuple(states)
        self.whole = whole
        self.returns = returns
        self.jumps = tuple(jumps)
        self.ends = ends

    def __eq__(self, other: object) -> bool:
        return self is other or isinstance(other, Guard) and self._content == other._content

    def __hash__(self) -> int:
        return hash(self.behavior)

    @cached_property
    def _content(self) -> tuple:
        return (self.behavior, self.first, self.states, self.whole, self.returns, frozenset(self.jumps), self.ends)

    @cached_property
    def _state_set(self) -> frozenset[State]:
        return frozenset(self.states)

    def names(self, s: State) -> bool:
        """Whether it is limited to certain states and this is one of them."""
        return s in self._state_set

    def guards(self, s: State) -> bool:
        return self.whole or s in self._state_set

    def is_limited_to(self, behavior: SubjectBehavior) -> bool:
        """Whether it is limited to certain states and one of them is in this behavior or a macro it calls."""
        return not self.whole and any(self.names(s) for b in with_macros(behavior) for s in b.all_states)

    def is_above(self, other: Guard, model: ProcessModel) -> bool | None:
        """Rule B24: whether this guard is on a layer with a higher priority (a smaller number) than the other one, so
        that it can interrupt it. None if the model does not say."""
        own, theirs = self._layer(model), other._layer(model)
        return None if own is None or theirs is None else own < theirs

    def _layer(self, model: ProcessModel) -> int | None:
        subject = self.behavior.subject
        return min((layer.priority for layer in model.layers
                    if subject is not None and subject in layer.subjects and layer.priority is not None), default=None)

    @property
    def always_returns(self) -> bool:
        """Whether the interrupted state is always resumed, so that the guard changes nothing."""
        return self.returns and not self.ends and not self.jumps


def status(guard: SubjectBehavior, subject: Subject, model: ProcessModel) -> GuardStatus:
    """Rule B27: a guard on a layer with a lower priority (a greater number) than the normal behavior is deactivated.
    With extension layers the normal behavior can lie on several layers. If a priority is missing, the guard is
    active."""
    normal = [layer for layer in model.layers if subject in layer.subjects]
    holder = guard.subject
    own = [layer for layer in model.layers
           if holder is not None and holder is not subject and holder in layer.subjects]
    if any(layer in normal for layer in own):
        return GuardStatus.ACTIVE
    priority = min((layer.priority for layer in own if layer.priority is not None), default=None)
    others = [layer.priority for layer in normal if layer.priority is not None]
    if priority is None or all(priority < p for p in others):
        return GuardStatus.ACTIVE
    return GuardStatus.DEACTIVATED if all(priority > p for p in others) else GuardStatus.UNCLEAR


def guards_of(subject: Subject, model: ProcessModel) -> list[SubjectBehavior]:
    """The guard behaviors of a subject that can become active: its own and those of its guard extensions."""
    return [b for b in all_guards_of(subject, model) if status(b, subject, model) is not GuardStatus.DEACTIVATED]


def all_guards_of(subject: Subject, model: ProcessModel) -> list[SubjectBehavior]:
    """The guard behaviors of a subject, including deactivated ones."""
    result = dict.fromkeys(subject.behaviors)
    for s in model.subjects:
        if s.extended_subject is subject:
            result.update(dict.fromkeys(s.behaviors))
    return [b for b in result if b.is_guard and b.states]


def with_macros(behavior: SubjectBehavior) -> dict[SubjectBehavior, None]:
    """A behavior and all macros it calls, directly or through other macros."""
    result: dict[SubjectBehavior, None] = {}
    todo = [behavior]
    for b in todo:  # grows meanwhile
        if b not in result:
            result[b] = None
            todo += (s.macro_behavior for s in b.all_states if s.macro_behavior is not None)
    return result


def first_state(guard: SubjectBehavior) -> State | None:
    """The first state of a guard: its initial state, or its only guard receive state."""
    if guard.initial_state is not None:
        return guard.initial_state
    receives = [s for s in guard.states if any(t.endswith("#GuardReceiveState") for t in s.type_iris)]
    return receives[0] if len(receives) == 1 else None


def read(guard: SubjectBehavior) -> Guard:
    """Reads a guard whose elements are all supported."""
    returns = ends = False
    jumps: dict[State, None] = {}
    first = first_state(guard)
    assert first is not None
    seen = {first}
    todo = [first]
    for s in todo:  # grows meanwhile
        following = [t.target for t in s.exits if t.target is not None]
        if s.is_return:
            returns = True
        elif s.kind is StateKind.REFERENCE:
            if s.referenced_state is not None:
                jumps[s.referenced_state] = None
        elif s.is_end_state or not following:
            ends = True
        for n in following:
            if n not in seen:
                seen.add(n)
                todo.append(n)
    return Guard(guard, first, guard.guarded_states, not guard.related(StandardPass.guardsState), returns, jumps, ends)
