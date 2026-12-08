"""Typed views of PASS elements.

An element object is a thin view on the document's graph: every property reads the graph, so changes are visible at
once through all views. Reads go through the inferred graph, so links can be read from both ends and types respect
the class hierarchy. Lists are new lists, sorted by IRI; values that may be missing are ``None``.

The kinds (enums) tell variants of an element apart without a class per ontology class: a subject is fully
specified, an interface, a guard extension, ...; the same holds for behaviors, states, transitions, conditions and
layers. When an element has several of the classes, the first kind in the enum's reading order wins.
"""

from __future__ import annotations

from enum import Enum
from typing import TYPE_CHECKING, TypeVar

from rdflib import RDF, RDFS, Literal, URIRef

from .vocab import Alps, StandardPass

if TYPE_CHECKING:
    from .document import PassDocument

E = TypeVar("E", bound="PassElement")

_SP = StandardPass
_CONTAINMENT = (URIRef(_SP.contains), URIRef(_SP.containsBehavior), URIRef(_SP.containsBaseBehavior))
_TIME_VALUES = tuple(URIRef(p) for p in (
    _SP.hasDayTimeDurationTimeOutTime, _SP.hasYearMonthDurationTimeOutTime, _SP.hasBusinessDayDurationTimeOutTime,
    _SP.hasDurationTimeOutTime, _SP.hasCalendarBasedFrequencyOrDate, _SP.hasTimeBasedReoccuranceFrequencyOrDate,
    _SP.hasReoccuranceFrequenyOrDate, _SP.hasTimeValue))


def _u(iri: str) -> URIRef:
    return URIRef(iri)


# ---------------------------------------------------------------- kinds (in reading order: most specific first)

class SubjectKind(Enum):
    GUARD_EXTENSION = Alps.GuardExtension
    MACRO_EXTENSION = Alps.MacroExtension
    EXTENSION = Alps.SubjectExtension
    INTERFACE = _SP.InterfaceSubject
    GROUP = Alps.SubjectGroup
    STAND_ALONE_MACRO = Alps.StandAloneMacroSubject
    FULLY_SPECIFIED = _SP.FullySpecifiedSubject
    OTHER = _SP.Subject


class BehaviorKind(Enum):
    GUARD = _SP.GuardBehavior
    MACRO = _SP.MacroBehavior
    EXTENSION = Alps.ExtensionBehavior
    BASE = _SP.SubjectBaseBehavior
    OTHER = _SP.SubjectBehavior


class StateKind(Enum):
    DO = _SP.DoState
    SEND = _SP.SendState
    RECEIVE = _SP.ReceiveState
    MACRO = _SP.MacroState
    CHOICE_SEGMENT_PATH = _SP.ChoiceSegmentPath
    CHOICE_SEGMENT = _SP.ChoiceSegment
    RETURN_TO_ORIGIN = _SP.GenericReturnToOriginReference
    REFERENCE = _SP.StateReference
    GROUP = Alps.GroupState
    PLACEHOLDER = Alps.StatePlaceHolder
    OTHER = _SP.State


class TransitionKind(Enum):
    SEND = _SP.SendTransition
    RECEIVE = _SP.ReceiveTransition
    DO = _SP.DoTransition
    TIME = _SP.TimeTransition
    SENDING_FAILED = _SP.SendingFailedTransition
    USER_CANCEL = _SP.UserCancelTransition
    OTHER = _SP.Transition


class AlpsTransitionType(Enum):
    ADVICE = Alps.AdviceTransitionType
    FINALIZED = Alps.FinalizedTransitionType
    PRECEDENCE = Alps.PrecedenceTransitionType
    TRIGGER = Alps.TriggerTransitionType
    FLOW_RESTRICTOR = Alps.FlowRestrictor
    NONE = ""


class ConditionKind(Enum):
    SEND = _SP.SendTransitionCondition
    RECEIVE = _SP.ReceiveTransitionCondition
    DO = _SP.DoTransitionCondition
    SENDING_FAILED = _SP.SendingFailedCondition
    TIME = _SP.TimeTransitionCondition
    OTHER = _SP.TransitionCondition


class LayerKind(Enum):
    GUARD = Alps.GuardLayer
    MACRO = Alps.MacroLayer
    EXTENSION = Alps.ExtensionLayer
    ABSTRACT = Alps.AbstractLayer
    BASE = Alps.BaseLayer
    STANDARD = Alps.ModelLayer


# ---------------------------------------------------------------- the generic element

class PassElement:
    """Any element of a PASS document. The more specific views below add typed properties."""

    __slots__ = ("_doc", "_node")

    def __init__(self, document: PassDocument, node: URIRef):
        self._doc = document
        self._node = node

    # identity

    @property
    def iri(self) -> str:
        return str(self._node)

    @property
    def document(self) -> PassDocument:
        return self._doc

    @property
    def node(self) -> URIRef:
        """The rdflib node of this element, for direct work with the graph."""
        return self._node

    def __eq__(self, other: object) -> bool:
        return isinstance(other, PassElement) and other._doc is self._doc and other._node == self._node

    def __hash__(self) -> int:
        return hash(self._node)

    def __repr__(self) -> str:
        return f"{type(self).__name__}({self.iri})"

    # basic data

    @property
    def id(self) -> str | None:
        """The model component ID (hasModelComponentID)."""
        return self._string(_u(_SP.hasModelComponentID))

    @property
    def labels(self) -> dict[str, str]:
        """All labels by language tag ('' for none), from rdfs:label and hasModelComponentLabel."""
        result: dict[str, str] = {}
        for prop in (RDFS.label, _u(_SP.hasModelComponentLabel)):
            for o in sorted(self._graph().objects(self._node, prop), key=str):
                if isinstance(o, Literal):
                    result.setdefault(o.language or "", str(o))
        return result

    @property
    def label(self) -> str | None:
        """The label to show: English if present, else untagged, else any."""
        labels = self.labels
        for lang, text in sorted(labels.items()):
            if lang == "en" or lang.startswith("en-"):
                return text
        if "" in labels:
            return labels[""]
        return next(iter(sorted(labels.items())), (None, None))[1]

    @property
    def comment(self) -> str | None:
        return self._string(_u(_SP.hasModelComponentComment)) or self._string(RDFS.comment)

    @property
    def type_iris(self) -> set[str]:
        """All types, stated and inferred."""
        return {str(t) for t in self._graph().objects(self._node, RDF.type) if isinstance(t, URIRef)}

    def has_type(self, type_iri: str) -> bool:
        return (self._node, RDF.type, URIRef(type_iri)) in self._graph()

    @property
    def containers(self) -> list[PassElement]:
        """The elements that contain this one directly (contains, belongsTo, containsBehavior)."""
        return self._union(*(self._subjects_with(p, PassElement) for p in _CONTAINMENT),
                           self._objects(_u(_SP.belongsTo), PassElement))

    # generic property access

    def values(self, property_iri: str) -> list[str]:
        """The lexical forms of all literal values of a property, e.g. a SimpleSim duration."""
        return sorted(str(o) for o in self._graph().objects(self._node, URIRef(property_iri))
                      if isinstance(o, Literal))

    def value(self, property_iri: str) -> str | None:
        values = self.values(property_iri)
        return values[0] if values else None

    def literals(self) -> dict[str, list[str]]:
        """All literal values the document states for this element, by property IRI."""
        result: dict[str, list[str]] = {}
        for p, o in self._doc.raw_graph.predicate_objects(self._node):
            if isinstance(o, Literal):
                result.setdefault(str(p), []).append(str(o))
        return {p: sorted(v) for p, v in sorted(result.items())}

    def related(self, property_iri: str) -> list[PassElement]:
        """The elements this element points to with a property (in either stated direction)."""
        return self._objects(URIRef(property_iri), PassElement)

    # generic editing

    def set_value(self, property_iri: str, value: str | None, datatype_iri: str | None = None) -> None:
        """Replaces all values of a property with one literal; None removes the values."""
        prop = URIRef(property_iri)
        self._doc._remove_links(self._node, prop, None)
        if value is not None:
            literal = Literal(value, datatype=URIRef(datatype_iri)) if datatype_iri else Literal(value)
            self._doc._add((self._node, prop, literal))

    def set_label(self, text: str | None, language: str = "") -> None:
        """Replaces the label in one language (rdfs:label); None removes it."""
        for o in list(self._doc.raw_graph.objects(self._node, RDFS.label)):
            if isinstance(o, Literal) and (o.language or "") == language:
                self._doc._remove((self._node, RDFS.label, o))
        if text is not None:
            self._doc._add((self._node, RDFS.label, Literal(text, lang=language or None)))

    def add_related(self, property_iri: str, target: PassElement) -> None:
        """Adds a link to another element of the same document; the reverse of an inverse property is automatic."""
        self._doc._add((self._node, URIRef(property_iri), self._own(target)._node))

    def remove_related(self, property_iri: str, target: PassElement) -> None:
        """Removes the link to target, in whichever direction or sub-property the document states it."""
        self._doc._remove_links(self._node, URIRef(property_iri), self._own(target)._node)

    def add_type(self, type_iri: str) -> None:
        self._doc._add((self._node, RDF.type, URIRef(type_iri)))

    def remove_type(self, type_iri: str) -> None:
        """Removes a type the document states; inferred types cannot be removed."""
        self._doc._remove((self._node, RDF.type, URIRef(type_iri)))

    # helpers for the views

    def _graph(self):
        return self._doc.graph

    def _is(self, type_iri: str) -> bool:
        return bool(type_iri) and self.has_type(type_iri)

    def _objects(self, prop: URIRef, kind: type[E]) -> list[E]:
        views = (self._doc._view(o) for o in self._graph().objects(self._node, prop) if isinstance(o, URIRef))
        return sorted({v for v in views if isinstance(v, kind)}, key=lambda v: v.iri)

    def _object(self, prop: URIRef, kind: type[E]) -> E | None:
        found = self._objects(prop, kind)
        return found[0] if found else None

    def _subjects_with(self, prop: URIRef, kind: type[E]) -> list[E]:
        views = (self._doc._view(s) for s in self._graph().subjects(prop, self._node) if isinstance(s, URIRef))
        return sorted({v for v in views if isinstance(v, kind)}, key=lambda v: v.iri)

    @staticmethod
    def _union(*lists: list[E]) -> list[E]:
        return sorted({e for lst in lists for e in lst}, key=lambda v: v.iri)

    def _string(self, prop: URIRef) -> str | None:
        values = sorted(str(o) for o in self._graph().objects(self._node, prop) if isinstance(o, Literal))
        return values[0] if values else None

    def _integer(self, prop: URIRef) -> int | None:
        text = self._string(prop)
        try:
            return int(text.strip()) if text is not None else None
        except ValueError:
            return None

    def _kind(self, kinds: type[Enum], fallback: Enum) -> Enum:
        for kind in kinds:
            if self._is(kind.value):
                return kind
        return fallback

    def _ancestors(self) -> list[PassElement]:
        """All elements that contain this one, directly or indirectly, nearest first."""
        seen: dict[PassElement, None] = {}
        todo = list(self.containers)
        while todo:
            e = todo.pop(0)
            if e == self or e in seen:
                continue
            seen[e] = None
            todo += e.containers
        return list(seen)

    def _enclosing(self, kind: type[E]) -> E | None:
        return next((e for e in self._ancestors() if isinstance(e, kind)), None)

    def _parts(self) -> list[PassElement]:
        return self._union(*(self._objects(p, PassElement) for p in _CONTAINMENT),
                           self._subjects_with(_u(_SP.belongsTo), PassElement))

    def _own(self, other: PassElement) -> PassElement:
        if other._doc is not self._doc:
            raise ValueError(f"{other!r} belongs to another document")
        return other


# ---------------------------------------------------------------- containers

class InteractionContainer(PassElement):
    """A process model or a layer: holds subjects, message specifications and message exchanges."""

    __slots__ = ()

    @property
    def contents(self) -> list[PassElement]:
        return self._objects(_u(_SP.contains), PassElement)

    @property
    def subjects(self) -> list[Subject]:
        return self._objects(_u(_SP.contains), Subject)

    @property
    def message_specifications(self) -> list[MessageSpecification]:
        return self._objects(_u(_SP.contains), MessageSpecification)

    @property
    def message_exchanges(self) -> list[MessageExchange]:
        return self._objects(_u(_SP.contains), MessageExchange)


class ProcessModel(InteractionContainer):
    """A PASS process model (PASSProcessModel)."""

    __slots__ = ()

    def elements(self, kind: type[E] = PassElement) -> list[E]:  # type: ignore[assignment]
        """All elements of a kind in this model, directly or through layers and behaviors, sorted by IRI."""
        seen: set[PassElement] = {self}
        todo: list[PassElement] = [self]
        result: list[E] = []
        while todo:
            for part in todo.pop()._parts():
                if part not in seen:
                    seen.add(part)
                    todo.append(part)
                    if isinstance(part, kind):
                        result.append(part)
        return sorted(result, key=lambda v: v.iri)

    @property
    def layers(self) -> list[ModelLayer]:
        return self._objects(_u(_SP.contains), ModelLayer)

    @property
    def subjects(self) -> list[Subject]:
        return self.elements(Subject)

    @property
    def message_specifications(self) -> list[MessageSpecification]:
        return self.elements(MessageSpecification)

    @property
    def message_exchanges(self) -> list[MessageExchange]:
        return self.elements(MessageExchange)

    @property
    def start_subjects(self) -> list[Subject]:
        return self._union(self._objects(_u(_SP.hasStartSubject), Subject),
                           [s for s in self.subjects if s.is_start_subject])


class ModelLayer(InteractionContainer):
    """An ALPS model layer."""

    __slots__ = ()

    @property
    def kind(self) -> LayerKind:
        return self._kind(LayerKind, LayerKind.STANDARD)  # type: ignore[return-value]

    @property
    def process_model(self) -> ProcessModel | None:
        return self._enclosing(ProcessModel)

    @property
    def priority(self) -> int | None:
        return self._integer(_u(_SP.hasPriorityNumber))

    @property
    def extended_layers(self) -> list[ModelLayer]:
        return self._objects(_u(Alps.extends), ModelLayer)

    @property
    def guarded_layers(self) -> list[ModelLayer]:
        return self._objects(_u(Alps.guardsLayer), ModelLayer)


# ---------------------------------------------------------------- subjects and behaviors

class Subject(PassElement):
    __slots__ = ()

    @property
    def kind(self) -> SubjectKind:
        return self._kind(SubjectKind, SubjectKind.OTHER)  # type: ignore[return-value]

    @property
    def is_fully_specified(self) -> bool:
        return self._is(_SP.FullySpecifiedSubject)

    @property
    def is_start_subject(self) -> bool:
        return self._is(_SP.StartSubject) or bool(self._subjects_with(_u(_SP.hasStartSubject), ProcessModel))

    @property
    def is_multi_subject(self) -> bool:
        return self._is(_SP.MultiSubject)

    @property
    def is_abstract(self) -> bool:
        return self._is(Alps.AbstractSubject)

    @property
    def is_finalized(self) -> bool:
        return self._is(Alps.FinalizedSubject)

    @property
    def maximum_instances(self) -> int | None:
        return self._integer(_u(_SP.hasMaximumSubjectInstanceRestriction))

    @property
    def behaviors(self) -> list[SubjectBehavior]:
        return self._union(self._objects(_u(_SP.containsBaseBehavior), SubjectBehavior),
                           self._objects(_u(_SP.containsBehavior), SubjectBehavior),
                           self._subjects_with(_u(_SP.belongsTo), SubjectBehavior))

    @property
    def base_behavior(self) -> SubjectBehavior | None:
        return self._object(_u(_SP.containsBaseBehavior), SubjectBehavior)

    @property
    def incoming_message_exchanges(self) -> list[MessageExchange]:
        return self._union(self._objects(_u(_SP.hasIncomingMessageExchange), MessageExchange),
                           self._subjects_with(_u(_SP.hasReceiver), MessageExchange))

    @property
    def outgoing_message_exchanges(self) -> list[MessageExchange]:
        return self._union(self._objects(_u(_SP.hasOutgoingMessageExchange), MessageExchange),
                           self._subjects_with(_u(_SP.hasSender), MessageExchange))

    @property
    def extended_subject(self) -> Subject | None:
        return self._object(_u(Alps.extends), Subject)

    @property
    def implemented_subjects(self) -> list[Subject]:
        return self._objects(_u(Alps.implements), Subject)

    @property
    def referenced_subject(self) -> Subject | None:
        return self._object(_u(_SP.references), Subject)

    @property
    def members(self) -> list[Subject]:
        """The member subjects of a subject group."""
        return self._objects(_u(_SP.contains), Subject)


class SubjectBehavior(PassElement):
    __slots__ = ()

    @property
    def kind(self) -> BehaviorKind:
        kind = self._kind(BehaviorKind, BehaviorKind.OTHER)
        if kind is BehaviorKind.OTHER and self._subjects_with(_u(_SP.containsBaseBehavior), Subject):
            return BehaviorKind.BASE
        return kind  # type: ignore[return-value]

    @property
    def subject(self) -> Subject | None:
        found = self._union(self._objects(_u(_SP.belongsTo), Subject),
                            self._subjects_with(_u(_SP.containsBehavior), Subject),
                            self._subjects_with(_u(_SP.containsBaseBehavior), Subject))
        return found[0] if found else None

    @property
    def priority(self) -> int | None:
        return self._integer(_u(_SP.hasPriorityNumber))

    @property
    def states(self) -> list[State]:
        return self._union(self._objects(_u(_SP.contains), State), self._subjects_with(_u(_SP.belongsTo), State))

    @property
    def transitions(self) -> list[Transition]:
        return self._union(self._objects(_u(_SP.contains), Transition),
                           self._subjects_with(_u(_SP.belongsTo), Transition))

    @property
    def initial_state(self) -> State | None:
        declared = self._object(_u(_SP.hasInitialState), State)
        if declared is not None:
            return declared
        return next((s for s in self.states if s.is_initial_state), None)

    @property
    def end_states(self) -> list[State]:
        return self._union(self._objects(_u(_SP.hasEndState), State), [s for s in self.states if s.is_end_state])

    @property
    def guarded_states(self) -> list[State]:
        return self._objects(_u(_SP.guardsState), State)

    @property
    def guarded_behaviors(self) -> list[SubjectBehavior]:
        return self._objects(_u(_SP.guardsBehavior), SubjectBehavior)


# ---------------------------------------------------------------- states, transitions, conditions

class State(PassElement):
    __slots__ = ()

    @property
    def kind(self) -> StateKind:
        return self._kind(StateKind, StateKind.OTHER)  # type: ignore[return-value]

    @property
    def behavior(self) -> SubjectBehavior | None:
        return self._enclosing(SubjectBehavior)

    @property
    def is_initial_state(self) -> bool:
        return self._is(_SP.InitialStateOfBehavior) or bool(
            self._subjects_with(_u(_SP.hasInitialState), SubjectBehavior))

    @property
    def is_end_state(self) -> bool:
        return self._is(_SP.EndState) or bool(self._subjects_with(_u(_SP.hasEndState), SubjectBehavior))

    @property
    def is_abstract(self) -> bool:
        return self._is(Alps.AbstractState)

    @property
    def is_finalized(self) -> bool:
        return self._is(Alps.FinalizedState)

    @property
    def outgoing_transitions(self) -> list[Transition]:
        return self._union(self._objects(_u(_SP.hasOutgoingTransition), Transition),
                           self._subjects_with(_u(_SP.hasSourceState), Transition))

    @property
    def incoming_transitions(self) -> list[Transition]:
        return self._union(self._objects(_u(_SP.hasIncomingTransition), Transition),
                           self._subjects_with(_u(_SP.hasTargetState), Transition))

    @property
    def function_specification(self) -> PassElement | None:
        return self._object(_u(_SP.hasFunctionSpecification), PassElement)

    @property
    def macro_behavior(self) -> SubjectBehavior | None:
        return self._object(_u(_SP.referencesMacroBehavior), SubjectBehavior)

    @property
    def referenced_state(self) -> State | None:
        return self._object(_u(_SP.references), State)

    @property
    def inner_states(self) -> list[State]:
        """The states inside a choice segment (path) or group state."""
        return self._union(self._objects(_u(_SP.contains), State), self._subjects_with(_u(_SP.belongsTo), State))

    @property
    def initial_inner_state(self) -> State | None:
        return self._object(_u(_SP.hasInitialState), State)


class TransitionCondition(PassElement):
    __slots__ = ()

    @property
    def kind(self) -> ConditionKind:
        return self._kind(ConditionKind, ConditionKind.OTHER)  # type: ignore[return-value]

    @property
    def transition(self) -> Transition | None:
        found = self._subjects_with(_u(_SP.hasTransitionCondition), Transition)
        return found[0] if found else None

    @property
    def message_type(self) -> MessageSpecification | None:
        found = self._union(self._objects(_u(_SP.requiresSendingOfMessage), MessageSpecification),
                            self._objects(_u(_SP.requiresReceptionOfMessage), MessageSpecification))
        return found[0] if found else None

    @property
    def partner(self) -> Subject | None:
        found = self._union(self._objects(_u(_SP.requiresMessageSentTo), Subject),
                            self._objects(_u(_SP.requiresMessageSentFrom), Subject))
        return found[0] if found else None

    @property
    def message_exchange(self) -> MessageExchange | None:
        return self._object(_u(_SP.requiresPerformedMessageExchange), MessageExchange)

    @property
    def timeout(self) -> str | None:
        for prop in _TIME_VALUES:
            value = self._string(prop)
            if value is not None:
                return value
        return None

    @property
    def multi_lower_bound(self) -> int | None:
        send = self._integer(_u(_SP.hasMultiSendLowerBound))
        return send if send is not None else self._integer(_u(_SP.hasMultiReceiveLowerBound))

    @property
    def multi_upper_bound(self) -> int | None:
        send = self._integer(_u(_SP.hasMultiSendUpperBound))
        return send if send is not None else self._integer(_u(_SP.hasMultiReceiveUpperBound))


class Transition(PassElement):
    __slots__ = ()

    @property
    def kind(self) -> TransitionKind:
        return self._kind(TransitionKind, TransitionKind.OTHER)  # type: ignore[return-value]

    @property
    def alps_type(self) -> AlpsTransitionType:
        return self._kind(AlpsTransitionType, AlpsTransitionType.NONE)  # type: ignore[return-value]

    @property
    def behavior(self) -> SubjectBehavior | None:
        return self._enclosing(SubjectBehavior)

    @property
    def priority(self) -> int | None:
        return self._integer(_u(_SP.hasPriorityNumber))

    @property
    def source(self) -> State | None:
        found = self._union(self._objects(_u(_SP.hasSourceState), State),
                            self._subjects_with(_u(_SP.hasOutgoingTransition), State))
        return found[0] if found else None

    @property
    def target(self) -> State | None:
        found = self._union(self._objects(_u(_SP.hasTargetState), State),
                            self._subjects_with(_u(_SP.hasIncomingTransition), State))
        return found[0] if found else None

    @property
    def condition(self) -> TransitionCondition | None:
        return self._object(_u(_SP.hasTransitionCondition), TransitionCondition)

    @property
    def message_type(self) -> MessageSpecification | None:
        condition = self.condition
        return condition.message_type if condition else None

    @property
    def partner(self) -> Subject | None:
        condition = self.condition
        return condition.partner if condition else None

    @property
    def timeout(self) -> str | None:
        condition = self.condition
        return condition.timeout if condition else None


# ---------------------------------------------------------------- messages

class MessageSpecification(PassElement):
    __slots__ = ()

    @property
    def payloads(self) -> list[PassElement]:
        return self._objects(_u(_SP.containsPayloadDescription), PassElement)

    @property
    def exchanges(self) -> list[MessageExchange]:
        return self._subjects_with(_u(_SP.hasMessageType), MessageExchange)


class MessageExchange(PassElement):
    __slots__ = ()

    @property
    def sender(self) -> Subject | None:
        found = self._union(self._objects(_u(_SP.hasSender), Subject),
                            self._subjects_with(_u(_SP.hasOutgoingMessageExchange), Subject))
        return found[0] if found else None

    @property
    def receiver(self) -> Subject | None:
        found = self._union(self._objects(_u(_SP.hasReceiver), Subject),
                            self._subjects_with(_u(_SP.hasIncomingMessageExchange), Subject))
        return found[0] if found else None

    @property
    def message_type(self) -> MessageSpecification | None:
        return self._object(_u(_SP.hasMessageType), MessageSpecification)


#: Which view class an element gets: the one registered for its most specific type.
VIEW_TYPES: list[tuple[str, type[PassElement]]] = [
    (_SP.PASSProcessModel, ProcessModel),
    (Alps.ModelLayer, ModelLayer),
    (_SP.Subject, Subject),
    (_SP.SubjectBehavior, SubjectBehavior),
    (_SP.State, State),
    (_SP.Transition, Transition),
    (_SP.TransitionCondition, TransitionCondition),
    (_SP.MessageExchange, MessageExchange),
    (_SP.MessageSpecification, MessageSpecification),
]

__all__ = [
    "PassElement", "InteractionContainer", "ProcessModel", "ModelLayer", "Subject", "SubjectBehavior", "State",
    "Transition", "TransitionCondition", "MessageSpecification", "MessageExchange",
    "SubjectKind", "BehaviorKind", "StateKind", "TransitionKind", "AlpsTransitionType", "ConditionKind", "LayerKind",
]
