"""The models as the verifier reads them: the library's element views, remembering everything they have read.

A verification reads the same few properties again and again and changes nothing, so every property is read from the
graph only once. Elements of one ``Document`` are the same objects, so they are compared and hashed by identity. The
classes and properties are named like the library's (``alps_api.elements``); a few more hold what the Java module's
static helpers compute from them. Lists are tuples and have the library's order.
"""

from __future__ import annotations

from functools import cached_property
from typing import TYPE_CHECKING, TypeVar

from .. import elements as api
from ..document import PassDocument
from ..elements import (
    AlpsTransitionType,
    BehaviorKind,
    LayerKind,
    StateKind,
    SubjectKind,
    TransitionKind,
    utf16_key,
)
from ..vocab import Alps
from . import _names

if TYPE_CHECKING:
    from ._segments import Segments

E = TypeVar("E", bound="Element")


class Document:
    """A document as one verification sees it. It must not change meanwhile."""

    def __init__(self, document: PassDocument):
        self.document = document
        self._views: dict[api.PassElement, Element] = {}
        self._elements: dict[str, Element | None] = {}
        self.segments: dict[SubjectBehavior, Segments] = {}
        """What Segments.of has read."""

    @cached_property
    def process_models(self) -> tuple[ProcessModel, ...]:
        return self.views(self.document.process_models)

    @cached_property
    def message_specifications(self) -> tuple[MessageSpecification, ...]:
        """All of the document, also those in no model."""
        return self.views(self.document.elements(api.MessageSpecification))

    def element(self, iri: str) -> Element | None:
        if iri not in self._elements:
            self._elements[iri] = self.view(self.document.element(iri))
        return self._elements[iri]

    def view(self, e: api.PassElement | None):
        if e is None:
            return None
        view = self._views.get(e)
        if view is None:
            view = self._views[e] = _VIEWS.get(type(e), Element)(self, e)
        return view

    def views(self, elements) -> tuple:
        return tuple(self.view(e) for e in elements)


class Element:
    is_group = False
    """Whether it is a subject group or a system interface."""
    content: tuple[Subject, ...] = ()
    """The subjects inside a subject group."""

    def __init__(self, document: Document, element: api.PassElement):
        self.document = document
        self._e = element
        self.iri = element.iri
        self._types: dict[str, bool] = {}
        self._values: dict[str, list[str]] = {}
        self._related: dict[str, tuple[Element, ...]] = {}

    def __repr__(self) -> str:
        return repr(self._e)

    @cached_property
    def id(self) -> str | None:
        return self._e.id

    @cached_property
    def labels(self) -> dict[str, str]:
        return self._e.labels

    @cached_property
    def label(self) -> str | None:
        return self._e.label

    @cached_property
    def name(self) -> str:
        """The name for texts."""
        return _names.of(self)

    @cached_property
    def type_iris(self) -> tuple[str, ...]:
        return tuple(sorted(self._e.type_iris, key=utf16_key))

    def has_type(self, type_iri: str) -> bool:
        known = self._types.get(type_iri)
        if known is None:
            known = self._types[type_iri] = self._e.has_type(type_iri)
        return known

    def values(self, property_iri: str) -> list[str]:
        known = self._values.get(property_iri)
        if known is None:
            known = self._values[property_iri] = self._e.values(property_iri)
        return known

    def related(self, property_iri: str) -> tuple[Element, ...]:
        known = self._related.get(property_iri)
        if known is None:
            known = self._related[property_iri] = self.document.views(self._e.related(property_iri))
        return known

    @cached_property
    def implemented(self) -> tuple[str, ...]:
        """The IRIs this element implements (Java: Context.implemented). Not the library's ``implemented_subjects``:
        that leaves out targets that are not in the same document."""
        return tuple(t.iri for t in self.related(Alps.implements))


class ProcessModel(Element):
    _e: api.ProcessModel

    @cached_property
    def all(self) -> tuple[Element, ...]:
        """All elements in this model, directly or through layers and behaviors."""
        return self.document.views(self._e.elements())

    def elements(self, kind: type[E]) -> list[E]:
        return [e for e in self.all if isinstance(e, kind)]

    @cached_property
    def layers(self) -> tuple[ModelLayer, ...]:
        return self.document.views(self._e.layers)

    @cached_property
    def subjects(self) -> tuple[Subject, ...]:
        return tuple(self.elements(Subject))

    @cached_property
    def message_specifications(self) -> tuple[MessageSpecification, ...]:
        return tuple(self.elements(MessageSpecification))


class ModelLayer(Element):
    _e: api.ModelLayer

    @cached_property
    def kind(self) -> LayerKind:
        return self._e.kind

    @cached_property
    def priority(self) -> int | None:
        return self._e.priority

    @cached_property
    def subjects(self) -> tuple[Subject, ...]:
        return self.document.views(self._e.subjects)


class Subject(Element):
    _e: api.Subject

    @cached_property
    def kind(self) -> SubjectKind:
        return self._e.kind

    @cached_property
    def is_start_subject(self) -> bool:
        return self._e.is_start_subject

    @cached_property
    def is_multi_subject(self) -> bool:
        return self._e.is_multi_subject

    @cached_property
    def is_abstract(self) -> bool:
        return self._e.is_abstract

    @cached_property
    def is_finalized(self) -> bool:
        return self._e.is_finalized

    @cached_property
    def maximum_instances(self) -> int | None:
        return self._e.maximum_instances

    @cached_property
    def behaviors(self) -> tuple[SubjectBehavior, ...]:
        return self.document.views(self._e.behaviors)

    @cached_property
    def main_behavior(self) -> SubjectBehavior | None:
        """The base behavior, else the first other one (Java: SubjectCheck.mainBehavior)."""
        base = self.document.view(self._e.base_behavior)
        if base is not None:
            return base
        return next((b for b in self.behaviors if b.kind in (BehaviorKind.BASE, BehaviorKind.OTHER)), None)

    @cached_property
    def extended_subject(self) -> Subject | None:
        return self.document.view(self._e.extended_subject)

    @cached_property
    def members(self) -> tuple[Subject, ...]:
        return self.document.views(self._e.members)

    @cached_property
    def is_group(self) -> bool:  # type: ignore[override]
        """Java: Groups.isGroup."""
        return self.has_type(Alps.SubjectGroup) or self.has_type(Alps.SystemInterfaceSubject)

    @cached_property
    def content(self) -> tuple[Subject, ...]:  # type: ignore[override]
        """Everything inside a group, also in groups inside it (Java: Groups.content)."""
        result: dict[Subject, None] = {}
        todo = list(self.members) if self.is_group else []
        for s in todo:  # grows meanwhile
            if s is not self and s not in result:
                result[s] = None
                if s.is_group:
                    todo += s.members
        return tuple(result)

    @cached_property
    def is_provider(self) -> bool:
        """Whether it only provides a macro or guard. Visio writes such extensions as plain extensions (Java:
        SubjectCheck.isProvider)."""
        return (self.kind in (SubjectKind.MACRO_EXTENSION, SubjectKind.STAND_ALONE_MACRO, SubjectKind.GUARD_EXTENSION)
                or self.kind is SubjectKind.EXTENSION and bool(self.behaviors)
                and all(b.is_provided for b in self.behaviors))


class SubjectBehavior(Element):
    _e: api.SubjectBehavior

    @cached_property
    def kind(self) -> BehaviorKind:
        return self._e.kind

    @cached_property
    def subject(self) -> Subject | None:
        return self.document.view(self._e.subject)

    @cached_property
    def states(self) -> tuple[State, ...]:
        return self.document.views(self._e.states)

    @cached_property
    def all_states(self) -> tuple[State, ...]:
        """The states, including those inside groups and segments (Java: BehaviorCheck.states)."""
        return _with_inner(self.states)

    @cached_property
    def transitions(self) -> tuple[Transition, ...]:
        return self.document.views(self._e.transitions)

    @cached_property
    def initial_state(self) -> State | None:
        return self.document.view(self._e.initial_state)

    @cached_property
    def guarded_states(self) -> tuple[State, ...]:
        return self.document.views(self._e.guarded_states)

    @cached_property
    def guarded_behaviors(self) -> tuple[SubjectBehavior, ...]:
        return self.document.views(self._e.guarded_behaviors)

    @cached_property
    def is_guard(self) -> bool:
        """Java: Guard.isGuard."""
        return (self.kind is BehaviorKind.GUARD
                or self.subject is not None and self.subject.kind is SubjectKind.GUARD_EXTENSION)

    @cached_property
    def is_provided(self) -> bool:
        """Whether it is a macro or a guard, which can end by returning to where it came from (Java:
        Context.isProvided)."""
        return self.kind is BehaviorKind.MACRO or self.is_guard


class State(Element):
    _e: api.State

    @cached_property
    def kind(self) -> StateKind:
        return self._e.kind

    @cached_property
    def behavior(self) -> SubjectBehavior | None:
        return self.document.view(self._e.behavior)

    @cached_property
    def is_initial_state(self) -> bool:
        return self._e.is_initial_state

    @cached_property
    def is_end_state(self) -> bool:
        return self._e.is_end_state

    @cached_property
    def is_abstract(self) -> bool:
        return self._e.is_abstract

    @cached_property
    def is_finalized(self) -> bool:
        return self._e.is_finalized

    @cached_property
    def outgoing_transitions(self) -> tuple[Transition, ...]:
        return self.document.views(self._e.outgoing_transitions)

    @cached_property
    def exits(self) -> tuple[Transition, ...]:
        """The outgoing transitions a run can take (Java: Situations.exits)."""
        return tuple(t for t in self.outgoing_transitions if t.is_flow)

    @cached_property
    def macro_behavior(self) -> SubjectBehavior | None:
        return self.document.view(self._e.macro_behavior)

    @cached_property
    def referenced_state(self) -> State | None:
        return self.document.view(self._e.referenced_state)

    @cached_property
    def inner_states(self) -> tuple[State, ...]:
        return self.document.views(self._e.inner_states)

    @cached_property
    def within(self) -> tuple[State, ...]:
        """Everything in this state, on all levels (Java: Segments.within)."""
        return _with_inner(self.inner_states)

    @cached_property
    def member_states(self) -> tuple[State, ...]:
        """The states a group stands for; every other state stands for itself (Java: BehaviorCheck.members)."""
        if self.kind is not StateKind.GROUP:
            return (self,)
        return tuple(dict.fromkeys(m for s in self.inner_states for m in s.member_states))

    @cached_property
    def initial_inner_state(self) -> State | None:
        return self.document.view(self._e.initial_inner_state)

    @cached_property
    def is_return(self) -> bool:
        return self.kind is StateKind.RETURN_TO_ORIGIN


class Transition(Element):
    _e: api.Transition

    @cached_property
    def kind(self) -> TransitionKind:
        return self._e.kind

    @cached_property
    def alps_type(self) -> AlpsTransitionType:
        return self._e.alps_type

    @cached_property
    def is_flow(self) -> bool:
        """Whether a run can take it (Java: BehaviorCheck.isFlow)."""
        return self.alps_type not in (AlpsTransitionType.ADVICE, AlpsTransitionType.FLOW_RESTRICTOR)

    @cached_property
    def is_anytime(self) -> bool:
        """A timeout or a cancellation leaves a segment whatever its paths have done (Java: Situations.isAnytime)."""
        return self.kind in (TransitionKind.TIME, TransitionKind.USER_CANCEL)

    @cached_property
    def behavior(self) -> SubjectBehavior | None:
        return self.document.view(self._e.behavior)

    @cached_property
    def source(self) -> State | None:
        return self.document.view(self._e.source)

    @cached_property
    def target(self) -> State | None:
        return self.document.view(self._e.target)

    @cached_property
    def message_type(self) -> MessageSpecification | None:
        return self.document.view(self._e.message_type)

    @cached_property
    def partner(self) -> Subject | None:
        return self.document.view(self._e.partner)

    @cached_property
    def timeout(self) -> str | None:
        return self._e.timeout


class MessageSpecification(Element):
    pass


class MessageExchange(Element):
    _e: api.MessageExchange

    @cached_property
    def sender(self) -> Subject | None:
        return self.document.view(self._e.sender)

    @cached_property
    def receiver(self) -> Subject | None:
        return self.document.view(self._e.receiver)

    @cached_property
    def message_type(self) -> MessageSpecification | None:
        return self.document.view(self._e.message_type)


def _with_inner(states: tuple[State, ...]) -> tuple[State, ...]:
    result: dict[State, None] = {}
    todo = list(states)
    for s in todo:  # grows meanwhile
        if s not in result:
            result[s] = None
            todo += s.inner_states
    return tuple(result)


_VIEWS: dict[type[api.PassElement], type[Element]] = {
    api.ProcessModel: ProcessModel,
    api.ModelLayer: ModelLayer,
    api.Subject: Subject,
    api.SubjectBehavior: SubjectBehavior,
    api.State: State,
    api.Transition: Transition,
    api.MessageExchange: MessageExchange,
    api.MessageSpecification: MessageSpecification,
}
