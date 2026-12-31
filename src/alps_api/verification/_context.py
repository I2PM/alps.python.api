"""The two models, the links between them and the findings so far (the Java module's Context). X is the specification, Y
the implementing model."""

from __future__ import annotations

from collections.abc import Iterable
from enum import Enum, auto
from typing import NamedTuple

from ..elements import utf16_key
from ..vocab import Alps, StandardPass
from ._exchange import legacy_type
from ._messages import Messages
from ._names import local, namespace, quoted
from ._views import (
    Element,
    MessageSpecification,
    ModelLayer,
    ProcessModel,
    State,
    Subject,
    SubjectBehavior,
    Transition,
)
from .results import Finding, FindingElement, Mode, Severity

_KNOWN_TYPES = frozenset(value for vocabulary in (StandardPass, Alps) for name, value in vars(vocabulary).items()
                         if isinstance(value, str) and not name.startswith("_"))


class RemarkKind(Enum):
    ERROR = auto()
    NOT_CHECKED = auto()
    NOTE = auto()


class Remark(NamedTuple):
    """What combining a model with its extensions found (Java: Extensions.Remark)."""

    rule: str
    kind: RemarkKind
    element: Element
    message: str


class Context:
    def __init__(self, x: ProcessModel, y: ProcessModel, mode: Mode, others: Iterable[ProcessModel]):
        self.x = x
        self.y = y
        self.mode = mode
        # further specifications that are checked too, each on its own (C1)
        self.others = list(others)
        self._x_elements: dict[str, Element] = {x.iri: x}
        self._x_elements.update((e.iri, e) for e in x.all)
        self.findings: list[Finding] = []
        self._reported: set[tuple] = set()
        # pairs of behaviors already compared, so that a macro called twice is compared once
        self.compared: set[tuple] = set()
        # what implemented_provided has found
        self._provided: dict[SubjectBehavior, dict[str, None]] = {}
        self.messages = Messages(self)

    # ---------------------------------------------------------------- findings

    def add(self, rule: str, severity: Severity, in_x: Element | None, in_y: Element | None, message: str,
            path: Iterable[str] = ()) -> None:
        # comparing a macro for several callers shows the same problem again
        key = (rule, severity, "" if in_x is None else in_x.iri, "" if in_y is None else in_y.iri, message)
        if key in self._reported:
            return
        self._reported.add(key)
        self.findings.append(Finding(rule, severity, _finding_element(in_x), _finding_element(in_y), message,
                                     tuple(path)))

    def error(self, rule: str, in_x: Element | None, in_y: Element | None, message: str) -> None:
        self.add(rule, Severity.ERROR, in_x, in_y, message)

    def add_remark(self, r: Remark, spec: bool) -> None:
        in_x, in_y = (r.element, None) if spec else (None, r.element)
        if r.kind is RemarkKind.ERROR:
            self.add(r.rule, Severity.SPECIFICATION_ERROR if spec else Severity.ERROR, in_x, in_y, r.message)
        elif r.kind is RemarkKind.NOT_CHECKED:
            self.not_supported(spec, r.element, r.message)
        else:
            self.add(r.rule, Severity.NOTE, in_x, in_y, r.message)

    # ---------------------------------------------------------------- links

    def in_x(self, iri: str) -> Element | None:
        return self._x_elements.get(iri)

    def check_links(self) -> None:
        """Rule M5 for all links of Y."""
        own = namespace(self.x.iri)
        foreign: dict[str, list[Element]] = {}
        for e in (*self.y.all, self.y):
            for iri in e.implemented:
                target = self._x_elements.get(iri)
                if target is not None:
                    if _sort(e) != _sort(target):
                        self.error("M5", target, e, f"{quoted(e)} ({_sort(e)}) cannot implement {quoted(target)}"
                                                    f" ({_sort(target)}).")
                elif namespace(iri) == own:
                    self._unknown("M5", e, f"{quoted(e)} implements <{iri}>, which does not exist in the specification.")
                else:
                    foreign.setdefault(namespace(iri), []).append(e)
        for o in self.others:
            foreign.pop(namespace(o.iri), None)
        for ns in sorted(foreign, key=utf16_key):
            elements = foreign[ns]
            self._unknown("M5", elements[0], f"{len(elements)} link(s) point to elements of <{ns}>, which is not"
                                             f" available, for example from {quoted(elements[0])}. They cannot be"
                                             " checked.")

    def check_own_specifications(self) -> None:
        """Rule C1: what X itself implements must be checked as well."""
        missing = {namespace(iri) for e in (*self.x.all, self.x) for iri in e.implemented}
        missing -= {namespace(m.iri) for m in (self.x, self.y, *self.others)}
        for ns in sorted(missing, key=utf16_key):
            self.add("C1", Severity.NOT_CHECKED if self.mode is Mode.STRICT else Severity.WARNING, self.x, None,
                     f"{quoted(self.x)} implements a specification itself, <{ns}>. Its rules stay in force, but it was"
                     " not given, so they were not checked.")

    def _unknown(self, rule: str, in_y: Element, message: str) -> None:
        self.add(rule, Severity.ERROR if self.mode is Mode.STRICT else Severity.WARNING, None, in_y, message)

    # ---------------------------------------------------------------- what is not supported

    def check_support(self, model: ProcessModel) -> None:
        """Reports types the ontology does not know."""
        for e in model.all:
            if legacy_type(e) is not None:
                continue
            types = [t for t in e.type_iris if t.startswith((StandardPass.NS, Alps.NS))]
            if types and not any(t in _KNOWN_TYPES for t in types):
                self.not_supported(model is self.x, e, f"{quoted(e)} has the type {local(types[0])}, which the ontology"
                                                       " does not know.")

    def not_supported(self, in_specification: bool, e: Element, message: str) -> None:
        self.add("-", Severity.NOT_CHECKED, e if in_specification else None, None if in_specification else e,
                 ("Specification: " if in_specification else "Implementing model: ") + message)

    def implemented_provided(self, behavior: SubjectBehavior) -> dict[str, None]:
        """The macros or guards of X that a macro or guard of Y implements. The link usually stands at the subject that
        only holds it (an extension or a stand-alone macro subject), but may also stand at the behavior itself."""
        known = self._provided.get(behavior)
        if known is None:
            known = self._provided[behavior] = self._find_provided(behavior)
        return known

    def _find_provided(self, behavior: SubjectBehavior) -> dict[str, None]:
        result = dict.fromkeys(behavior.implemented)
        for holder in self.y.subjects:
            if not holder.is_provider or _own(holder, self.y) != [behavior]:
                continue
            for iri in holder.implemented:
                s = self.in_x(iri)
                if isinstance(s, Subject) and s.is_provider:
                    result.update((b.iri, None) for b in _own(s, self.x) if b.is_guard == behavior.is_guard)
        return result

    def check_calls(self) -> None:
        """Rule M5 for macro calls of Y: the macro may be in Y or in X."""
        for s in self.y.elements(State):
            for macro in s.related(StandardPass.referencesMacroBehavior):
                if s.macro_behavior is None and self.in_x(macro.iri) is None:
                    self._unknown("M5", s, f"{quoted(s)} calls the macro <{macro.iri}>, which is not available.")

    def check_provided_links(self) -> None:
        """Rules B17 and B21: only a macro or guard that implements one of X may contain something that implements its
        states and transitions. Reported once for each behavior."""
        for behavior in self.y.elements(SubjectBehavior):
            self._check_provided_links(behavior)

    def _check_provided_links(self, behavior: SubjectBehavior) -> None:
        inside = behavior.is_provided
        allowed = self.implemented_provided(behavior) if inside else {}
        for e in (*behavior.all_states, *behavior.transitions):
            for target in map(self._x_elements.get, e.implemented):
                home = target.behavior if isinstance(target, (State, Transition)) else None
                if home is None or home.iri in allowed or not inside and not home.is_provided:
                    continue
                assert target is not None
                what = "guard" if (behavior if inside else home).is_guard else "macro"
                self.error("B21" if what == "guard" else "B17", target, e,
                           f"{quoted(e)} is inside the {what} {quoted(behavior)}, so it cannot implement"
                           f" {quoted(target)}. Only a {what} that implements a {what} of the specification may do so,"
                           f" for the elements of that {what}." if inside else
                           f"{quoted(e)} implements {quoted(target)}, which is inside a {what} of the specification."
                           f" Only a {what} that implements that {what} may contain it.")
                return


def _finding_element(e: Element | None) -> FindingElement | None:
    return None if e is None else FindingElement(e.name, e.iri)


def _own(holder: Subject, model: ProcessModel) -> list[SubjectBehavior]:
    """The behaviors of a subject, without those of its extensions, which Visio lists at the extended subject too."""
    extensions = {b for s in model.subjects if s.extended_subject is holder for b in s.behaviors}
    return [b for b in holder.behaviors if b not in extensions]


def _sort(e: Element) -> str:
    if isinstance(e, Subject):
        return "subject"
    if isinstance(e, State):
        return "state"
    if isinstance(e, Transition):
        return "transition"
    if isinstance(e, SubjectBehavior):
        return "behavior"
    if isinstance(e, MessageSpecification):
        return "message"
    if isinstance(e, (ModelLayer, ProcessModel)):
        return "model or layer"
    return "other element"
