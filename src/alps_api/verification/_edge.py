"""The rules drawn in X as transitions (Java: BehaviorCheck.Edge), and how to name them."""

from __future__ import annotations

from collections.abc import Iterable

from ..elements import AlpsTransitionType
from ._names import joined, quoted
from ._views import State, Transition

_TRIGGERS = (AlpsTransitionType.NONE, AlpsTransitionType.TRIGGER, AlpsTransitionType.FINALIZED)
_PRECEDES = (AlpsTransitionType.NONE, AlpsTransitionType.PRECEDENCE, AlpsTransitionType.FINALIZED)
_RULES = {AlpsTransitionType.TRIGGER: "B5", AlpsTransitionType.PRECEDENCE: "B6", AlpsTransitionType.FINALIZED: "B9",
          AlpsTransitionType.FLOW_RESTRICTOR: "B10", AlpsTransitionType.ADVICE: "B15", AlpsTransitionType.NONE: "B7"}


class Edge:
    """A rule drawn in X as a transition. Origins or targets are several states if they are a group."""

    def __init__(self, transition: Transition, type: AlpsTransitionType, origins: Iterable[State],
                 targets: Iterable[State], from_group: bool, to_group: bool):
        self.transition = transition
        self.type = type
        self.origins = tuple(origins)
        self.targets = tuple(targets)
        self.from_group = from_group
        self.to_group = to_group

    @property
    def triggers(self) -> bool:
        """Whether B must come after A."""
        return self.type in _TRIGGERS

    @property
    def precedes(self) -> bool:
        """Whether B may only come after A."""
        return self.type in _PRECEDES

    @property
    def rule(self) -> str:
        return "B13" if self.from_group else "B12" if self.to_group else _RULES[self.type]


def implements_transition(y: Transition, x: Transition) -> bool:
    return x.iri in y.implemented


def describe(e: Edge) -> str:
    return f"{quoted(e.transition)} ({names_of(e.origins)} to {names_of(e.targets)})"


def names_of(states: Iterable[State]) -> str:
    return joined(states, " and ")


def demanded(demands: Iterable[Edge]) -> str:
    return " or ".join(dict.fromkeys(names_of(e.targets) for e in demands))


def origins_of(rules: Iterable[Edge]) -> str:
    return " or ".join(dict.fromkeys(names_of(e.origins) for e in rules))


def bits_of(states: Iterable[State], positions: list[State], first: int = 1) -> int:
    """One bit for each of these states, by its position; ``first`` is the bit of the first position."""
    result = 0
    for s in states:
        result |= first << positions.index(s)
    return result
