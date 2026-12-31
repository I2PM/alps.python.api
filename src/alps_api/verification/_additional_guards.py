"""Rule B25 (the Java module's AdditionalGuards): where X says ``additionalGuardsAllowed = false`` (at a state, behavior
or subject), only the guards of X may interrupt. That counts for guards that always return too, and for the macros that
a state calls."""

from __future__ import annotations

from collections.abc import Collection, Iterable, Sequence
from typing import NamedTuple

from ..vocab import Alps, StandardPass
from ._context import Context
from ._guard import Guard, guards_of
from ._names import quoted
from ._segments import Segments
from ._views import Element, State, Subject, SubjectBehavior


class _Intruder(NamedTuple):
    """A guard of Y that X does not have in some place, or for which that is not known."""

    guard: Guard
    known: bool


class _Conflict(NamedTuple):
    intruder: _Intruder
    source: Element


class _Host(NamedTuple):
    """The guard that the checked states belong to, or none: a guard of X and the one of Y that implements it."""

    x: Guard | None
    y: Guard | None


class AdditionalGuards:
    def __init__(self, context: Context, x_subject: Subject, x_behavior: SubjectBehavior, x_guards: Sequence[Guard]):
        self._context = context
        self._x_subject = x_subject
        self._x_behavior = x_behavior
        self._x_guards = x_guards
        # IRI of a state of X to the state with the property: itself or one around it
        self._protected_states: dict[str, Element] = {}
        self._conflicts: dict[_Conflict, dict[str, None]] = {}
        self._visited: set[tuple] = set()
        self._y_guards: Sequence[Guard] = ()
        for s in context.x.elements(State):
            if not is_forbidden(s):
                continue
            self._protected_states[s.iri] = s
            for inner in s.within:
                self._protected_states.setdefault(inner.iri, s)

    def check(self, y_behavior: SubjectBehavior, y_guards: Sequence[Guard]) -> None:
        """Checks a behavior of Y that implements the one of X, with the guards of its subject."""
        self._y_guards = y_guards
        segments = Segments.of(y_behavior)
        for s in y_behavior.all_states:
            links = dict.fromkeys(_links(s))
            for p in segments.paths_around(s):
                links.update(dict.fromkeys((*_links(p.state), *_links(segments.segment_of(p)))))
            intruders = [_Intruder(g, True) for g in y_guards if g.guards(s) and not self._is_unreadable(g)
                         and not any(_covers(x, links) for x in self._in_x(g))]
            self._check(s, links, self._x_behavior if is_forbidden(self._x_behavior) else None, intruders,
                        _Host(None, None))
        for g in y_guards:
            for x in self._in_x(g):
                host = _Host(x, g)
                found = [i for o in y_guards if o.whole and (i := self._intruder(o, host, ())) is not None]
                self._check_inside(g.behavior, found, host, None)
        self._report()

    def _intruder(self, g: Guard, host: _Host, links: Collection[str]) -> _Intruder | None:
        """This guard, if it can interrupt states inside a guard or macro (B24) and X does not have it there.
        ``links``: what the interrupted state implements, if the guard is limited to certain states."""
        if g == host.y or self._is_unreadable(g):
            return None
        same = [x for x in self._in_x(g) if _covers(x, links)]
        if host.y is None or host.x is None:
            return None if same else _Intruder(g, True)
        above = g.is_above(host.y, self._context.y)
        if above is False:
            return None
        known = [x.is_above(host.x, self._context.x) for x in same]
        if True in known:
            return None
        return _Intruder(g, above is not None and None not in known)

    def _check_inside(self, provided: SubjectBehavior, intruders: Sequence[_Intruder], host: _Host,
                      around: Element | None) -> None:
        """A macro or guard: all its states are interrupted by the same guards, and by those that name them.
        ``around``: what protects the state that calls the macro, or None."""
        key = (provided, tuple(intruders), host, around)
        if key in self._visited:
            return
        self._visited.add(key)
        links = dict.fromkeys((*self._context.implemented_provided(provided), provided.iri))
        source = next((e for e in map(self._context.in_x, links) if e is not None and is_forbidden(e)), around)
        for s in provided.all_states:
            everyone = dict.fromkeys(intruders)
            for g in self._y_guards:
                if not g.whole and g.names(s) and (i := self._intruder(g, host, _links(s))) is not None:
                    everyone[i] = None
            self._check(s, _links(s), source, list(everyone), host)

    def _check(self, s: State, links: Iterable[str], behavior: Element | None, intruders: Sequence[_Intruder],
               host: _Host) -> None:
        source = next((e for e in map(self._protected_states.get, links) if e is not None), None)
        if source is None:
            source = behavior if behavior is not None else self._x_subject if is_forbidden(self._x_subject) else None
        if source is not None:
            for i in intruders:
                self._conflicts.setdefault(_Conflict(i, source), {})[quoted(s)] = None
        if s.macro_behavior is not None:
            self._check_inside(s.macro_behavior, intruders, host, source)
        # Y can also call the macro of X itself
        for m in s.related(StandardPass.referencesMacroBehavior):
            macro = self._context.in_x(m.iri)
            if isinstance(macro, SubjectBehavior):
                self._check_inside(macro, intruders, host, source)

    def _report(self) -> None:
        for (intruder, source), states in self._conflicts.items():
            guard = intruder.guard.behavior
            what = "interrupt " + ", ".join(states)
            if intruder.known:
                self._context.error("B25", source, guard, f"The guard {quoted(guard)} can {what}, but {quoted(source)}"
                                                          " allows no additional guards.")
            else:
                self._context.not_supported(False, guard, f"Whether the guard {quoted(guard)} can {what} is not known,"
                                                          " because a layer or its priority number is missing."
                                                          f" {quoted(source)} allows no additional guards.")
        self._conflicts.clear()

    def _in_x(self, y: Guard) -> list[Guard]:
        links = self._context.implemented_provided(y.behavior)
        return [x for x in self._x_guards if x.behavior.iri in links]

    def _is_unreadable(self, y: Guard) -> bool:
        """Whether it implements a guard of X that cannot be checked, which is reported elsewhere."""
        links = self._context.implemented_provided(y.behavior)
        return bool(links) and any(b.iri in links and all(g.behavior is not b for g in self._x_guards)
                                   for b in guards_of(self._x_subject, self._context.x))


def is_forbidden(e: Element) -> bool:
    return any(v in ("false", "0") for v in e.values(Alps.additionalGuardsAllowed))


def _links(s: State) -> tuple[str, ...]:
    return (*s.implemented, s.iri)


def _covers(x: Guard, links: Collection[str]) -> bool:
    return x.whole or any(t.iri in links for t in x.states)


def check_without_behavior(context: Context, x: Subject, y: Subject) -> None:
    """A subject of X without a behavior can forbid guards as well."""
    if not is_forbidden(x):
        return
    own = {b.iri for b in guards_of(x, context.x)}
    for b in guards_of(y, context.y):
        if any(iri in own for iri in context.implemented_provided(b)):
            continue
        context.error("B25", x, b, f"{quoted(y)} has the guard {quoted(b)}, but {quoted(x)} allows no additional"
                                   " guards.")


def check_places(context: Context, subjects: Collection[str], behaviors: Collection[SubjectBehavior]) -> None:
    """Reports where the property stands in X without being understood."""
    for e in context.x.all:
        if (not is_forbidden(e) or isinstance(e, State) or isinstance(e, Subject) and e.iri in subjects
                or isinstance(e, SubjectBehavior) and (e.is_provided or e in behaviors)):
            continue
        context.not_supported(True, e, f"additionalGuardsAllowed at {quoted(e)} is not supported. It can stand at a"
                                       " state, a behavior or a subject that is not an extension.")
