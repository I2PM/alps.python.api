"""Typed views of PASS elements.

An element object is a thin view on the document's graph: every property reads the graph, so changes are visible at
once through all views. Reads go through the inferred graph, so links can be read from both ends and types respect
the class hierarchy. Lists are new lists, sorted by IRI (see by_iri); values that may be missing are ``None``.

The kinds (enums) tell variants of an element apart without a class per ontology class: a subject is fully
specified, an interface, a guard extension, ...; the same holds for behaviors, states, transitions, conditions and
layers. When an element has several of the classes, the first kind in the enum's reading order wins.
"""

from __future__ import annotations

import re
from datetime import timedelta
from enum import Enum
from typing import TYPE_CHECKING, TypeVar

from rdflib import RDF, XSD, Literal, URIRef

from ._iri_split import last_segment
from .vocab import Alps, StandardPass

if TYPE_CHECKING:
    from .document import PassDocument
    from .snapshot import ElementSnapshot

E = TypeVar("E", bound="PassElement")

_SP = StandardPass
_CONTAINMENT = (URIRef(_SP.contains), URIRef(_SP.containsBehavior), URIRef(_SP.containsBaseBehavior))
_TIME_VALUES = tuple(URIRef(p) for p in (
    _SP.hasDayTimeDurationTimeOutTime, _SP.hasYearMonthDurationTimeOutTime, _SP.hasBusinessDayDurationTimeOutTime,
    _SP.hasDurationTimeOutTime, _SP.hasCalendarBasedFrequencyOrDate, _SP.hasTimeBasedReoccuranceFrequencyOrDate,
    _SP.hasReoccuranceFrequenyOrDate, _SP.hasTimeValue))
#: A whole number, with the white space around it that JavaScript's trim removes (the same in all PASS libraries).
_SPACE = r"[\t\n\x0b\f\r \u00a0\u1680\u2000-\u200a\u2028\u2029\u202f\u205f\u3000\ufeff]*"
_INTEGER = re.compile(f"{_SPACE}([+-]?)([0-9]+){_SPACE}")
_UNLIMITED = re.compile(rf"{_SPACE}\*{_SPACE}")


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

    @id.setter
    def id(self, value: str | None) -> None:
        """Replaces the model component ID; None removes it. The IRI does not change."""
        self._set_string(_u(_SP.hasModelComponentID), value)

    @property
    def labels(self) -> dict[str, str]:
        """All labels (hasModelComponentLabel) by language tag ('' for none), sorted by tag; of several labels with
        the same tag, the smallest text. Strings compare by UTF-16 code units, as in Java, so the result never
        depends on statement order."""
        result: dict[str, str] = {}
        for o in self._graph().objects(self._node, _u(_SP.hasModelComponentLabel)):
            if isinstance(o, Literal):
                tag, text = o.language or "", str(o)
                if tag not in result or utf16_key(text) < utf16_key(result[tag]):
                    result[tag] = text
        return {tag: result[tag] for tag in sorted(result, key=utf16_key)}

    @property
    def label(self) -> str | None:
        """The label to show: the English one if present (of several, the one with the first tag: en before en-GB),
        else the untagged one, else the one with the first language tag."""
        return choose_label(self.labels)

    @property
    def comment(self) -> str | None:
        """The hasModelComponentComment value."""
        return self._string(_u(_SP.hasModelComponentComment))

    @comment.setter
    def comment(self, value: str | None) -> None:
        """Replaces the comment; None removes it."""
        self._set_string(_u(_SP.hasModelComponentComment), value)

    @property
    def type_iris(self) -> set[str]:
        """The IRIs of the types stated for this element in the document (not inferred ones; see has_type)."""
        return {str(t) for t in self._doc.raw_graph.objects(self._node, RDF.type) if isinstance(t, URIRef)}

    def has_type(self, type_iri: str) -> bool:
        """Whether the element has this type, directly or through the ontologies' class hierarchy."""
        return (self._node, RDF.type, URIRef(type_iri)) in self._graph()

    @property
    def containers(self) -> list[PassElement]:
        """The elements that contain this one directly (contains, belongsTo, containsBehavior)."""
        return self._union(*(self._subjects_with(p, PassElement) for p in _CONTAINMENT),
                           self._objects(_u(_SP.belongsTo), PassElement))

    # generic property access

    def values(self, property_iri: str) -> list[str]:
        """The lexical forms of all literal values of a property, e.g. a SimpleSim duration."""
        return sorted((str(o) for o in self._graph().objects(self._node, URIRef(property_iri))
                       if isinstance(o, Literal)), key=utf16_key)

    def value(self, property_iri: str) -> str | None:
        values = self.values(property_iri)
        return values[0] if values else None

    def literals(self) -> dict[str, list[str]]:
        """All literal values the document states for this element, by property IRI."""
        result: dict[str, list[str]] = {}
        for p, o in self._doc.raw_graph.predicate_objects(self._node):
            if isinstance(o, Literal):
                result.setdefault(str(p), []).append(str(o))
        return {p: sorted(v, key=utf16_key) for p, v in sorted(result.items())}

    def related(self, property_iri: str) -> list[PassElement]:
        """The elements this element points to with a property (in either stated direction)."""
        return self._objects(URIRef(property_iri), PassElement)

    # generic editing

    def set_value(self, property_iri: str, value: str | None, datatype_iri: str | None = None) -> None:
        """Replaces all values of a property with one literal; None removes the values."""
        prop = URIRef(property_iri)
        self._doc._remove_links(self._node, prop, None)
        if value is not None:
            # as written: rdflib would turn "007" into "7"
            literal = Literal(value, datatype=URIRef(datatype_iri), normalize=False) if datatype_iri else Literal(value)
            self._doc._add((self._node, prop, literal))

    def set_label(self, text: str | None, language: str = "") -> None:
        """Sets the label (hasModelComponentLabel) for one language ('' for untagged), replacing any previous label
        in that language; None removes it."""
        prop = _u(_SP.hasModelComponentLabel)
        for o in list(self._doc.raw_graph.objects(self._node, prop)):
            if isinstance(o, Literal) and (o.language or "").lower() == language.lower():
                self._doc._remove((self._node, prop, o))
        if text is not None:
            self._doc._add((self._node, prop, Literal(text, lang=language or None)))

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

    def delete(self) -> None:
        """Removes this element from the document, with the parts that only exist for it, and every statement that
        refers to any of them.

        What goes with an element: the elements it contains that no surviving element contains (a subject takes its
        behaviors, a behavior its states, transitions and conditions), and dependents that make no sense without it:
        the transitions of a state, the condition of a transition, the message exchanges of a subject or message, the
        payload descriptions of a message. Views of deleted elements must not be used afterwards.
        """
        self._doc._delete(self)

    # writing helpers for the views

    def _link(self, prop: URIRef, target: PassElement) -> None:
        self._doc._add((self._node, prop, self._own(target)._node))

    def _set_link(self, prop: URIRef, target: PassElement | None) -> None:
        """Replaces all links of prop with one to target; None only removes them."""
        if target is not None:
            self._own(target)
        self._doc._remove_links(self._node, prop, None)
        if target is not None:
            self._link(prop, target)

    def _remove_all(self, prop: URIRef) -> None:
        self._doc._remove_links(self._node, prop, None)

    def _remove_incoming(self, prop: URIRef) -> None:
        self._doc._remove_links(None, prop, self._node)

    def _set_string(self, prop: URIRef, value: str | None) -> None:
        self._remove_all(prop)
        if value is not None:
            self._doc._add((self._node, prop, Literal(value)))

    def _set_integer(self, prop: URIRef, value: int | None, datatype: URIRef) -> None:
        self._remove_all(prop)
        if value is not None:
            self._doc._add((self._node, prop, Literal(str(value), datatype=datatype)))

    def _dependents(self) -> list[PassElement]:
        """Elements that must be deleted together with this one, beyond the parts it contains."""
        return []

    # helpers for the views

    def _graph(self):
        return self._doc.graph

    def _is(self, type_iri: str) -> bool:
        return bool(type_iri) and self.has_type(type_iri)

    def _objects(self, prop: URIRef, kind: type[E]) -> list[E]:
        views = (self._doc._view(o) for o in self._graph().objects(self._node, prop) if isinstance(o, URIRef))
        return sorted({v for v in views if isinstance(v, kind)}, key=by_iri)

    def _object(self, prop: URIRef, kind: type[E]) -> E | None:
        found = self._objects(prop, kind)
        return found[0] if found else None

    def _subjects_with(self, prop: URIRef, kind: type[E]) -> list[E]:
        views = (self._doc._view(s) for s in self._graph().subjects(prop, self._node) if isinstance(s, URIRef))
        return sorted({v for v in views if isinstance(v, kind)}, key=by_iri)

    @staticmethod
    def _union(*lists: list[E]) -> list[E]:
        return sorted({e for lst in lists for e in lst}, key=by_iri)

    def _string(self, prop: URIRef) -> str | None:
        values = (str(o) for o in self._graph().objects(self._node, prop) if isinstance(o, Literal))
        return min(values, key=utf16_key, default=None)

    def _integer(self, prop: URIRef) -> int | None:
        # as in every PASS library: plain digits with an optional sign, in the range of a 32-bit integer
        match = _INTEGER.fullmatch(self._string(prop) or "")
        if match is None:
            return None
        sign, digits = match.groups()
        digits = digits.lstrip("0") or "0"
        if len(digits) > 10:  # out of range, and Python refuses to read very long numbers
            return None
        number = int(sign + digits)
        return number if -(2**31) <= number < 2**31 else None

    def _is_unlimited(self, prop: URIRef) -> bool:
        """Whether the value is ``*``, with white space around it as for a number."""
        return _UNLIMITED.fullmatch(self._string(prop) or "") is not None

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

    def create_subject(self, element_id: str, kind: SubjectKind = SubjectKind.FULLY_SPECIFIED) -> Subject:
        """Adds a new subject, by default a fully specified one."""
        return self._create_part(element_id, kind.value)  # type: ignore[return-value]

    def create_message_specification(self, element_id: str) -> MessageSpecification:
        """Adds a new message specification (a message type)."""
        return self._create_part(element_id, _SP.MessageSpecification)  # type: ignore[return-value]

    def create_message_exchange(self, element_id: str, sender: Subject, receiver: Subject,
                                message: MessageSpecification) -> MessageExchange:
        """Adds a new message exchange: sender may send message to receiver."""
        exchange: MessageExchange = self._create_part(element_id, _SP.MessageExchange)  # type: ignore[assignment]
        exchange.sender = sender
        exchange.receiver = receiver
        exchange.message_type = message
        return exchange

    def _create_part(self, element_id: str, type_iri: str) -> PassElement:
        part = self._doc._create_element(element_id, _u(type_iri))
        self._link(_u(_SP.contains), part)
        # PASS tools list an element created in a layer in its process model, too
        for model in self._subjects_with(_u(_SP.contains), ProcessModel):
            model._link(_u(_SP.contains), part)
        return self._doc._view(part.node)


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
        return sorted(result, key=by_iri)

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

    def snapshot(self):
        """An immutable plain-Python copy of this model for fast runtime use (see alps_api.snapshot)."""
        from .snapshot import ProcessSnapshot

        return ProcessSnapshot(self)

    def create_layer(self, element_id: str, kind: LayerKind = LayerKind.STANDARD) -> ModelLayer:
        """Adds a new layer to this model. It gets the next priority number in the model (1 for the first), as the
        PASS tools write it."""
        # The PASS tools number the layers of a model 1, 2, ... in the order they are created.
        priority = max((layer.priority or 0 for layer in self.layers), default=0) + 1
        layer = self._doc._create_element(element_id, _u(kind.value))
        self._link(_u(_SP.contains), layer)
        view: ModelLayer = self._doc._view(layer.node)  # type: ignore[assignment]
        view.priority = priority
        return view

    def _dependents(self) -> list[PassElement]:
        # everything inside the model goes with it, even elements another container shares
        return self.elements()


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
        """The layer's hasPriorityNumber. A new layer gets the next number in its process model (1 for the first),
        as the PASS tools write it."""
        return self._integer(_u(_SP.hasPriorityNumber))

    @priority.setter
    def priority(self, value: int | None) -> None:
        """Sets hasPriorityNumber (a positive number), replacing the previous one; None removes it."""
        self._set_integer(_u(_SP.hasPriorityNumber), value, XSD.positiveInteger)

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

    @is_start_subject.setter
    def is_start_subject(self, start: bool) -> None:
        if start:
            self.add_type(_SP.StartSubject)
            model = self._enclosing(ProcessModel)
            if model is not None:
                model._link(_u(_SP.hasStartSubject), self)
        else:
            self.remove_type(_SP.StartSubject)
            self._remove_incoming(_u(_SP.hasStartSubject))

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

    @maximum_instances.setter
    def maximum_instances(self, value: int | None) -> None:
        self._set_integer(_u(_SP.hasMaximumSubjectInstanceRestriction), value, XSD.nonNegativeInteger)

    @property
    def behaviors(self) -> list[SubjectBehavior]:
        return self._union(self._objects(_u(_SP.containsBaseBehavior), SubjectBehavior),
                           self._objects(_u(_SP.containsBehavior), SubjectBehavior),
                           self._subjects_with(_u(_SP.belongsTo), SubjectBehavior))

    @property
    def base_behavior(self) -> SubjectBehavior | None:
        return self._object(_u(_SP.containsBaseBehavior), SubjectBehavior)

    def create_base_behavior(self, element_id: str) -> SubjectBehavior:
        """Adds the subject's base behavior. Raises ValueError if it already has one."""
        return self.create_behavior(element_id, BehaviorKind.BASE)

    def create_behavior(self, element_id: str, kind: BehaviorKind) -> SubjectBehavior:
        """Adds a behavior of the given kind (BASE is the same as create_base_behavior). It gets priority 1, as the
        PASS tools write it."""
        if kind is BehaviorKind.BASE and self.base_behavior is not None:
            raise ValueError(f"{self!r} already has a base behavior")
        containers = [c for c in self.containers if isinstance(c, InteractionContainer)]
        behavior = self._doc._create_element(element_id, _u(kind.value))
        self._link(_u(_SP.containsBehavior), behavior)
        if kind is BehaviorKind.BASE:
            self._link(_u(_SP.containsBaseBehavior), behavior)
        # PASS tools also list behaviors in the layers and models that hold the subject
        for container in containers:
            container._link(_u(_SP.contains), behavior)
        view: SubjectBehavior = self._doc._view(behavior.node)  # type: ignore[assignment]
        view.priority = 1  # as the PASS tools write it
        return view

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

    @extended_subject.setter
    def extended_subject(self, extended: Subject | None) -> None:
        self._set_link(_u(Alps.extends), extended)

    @property
    def implemented_subjects(self) -> list[Subject]:
        return self._objects(_u(Alps.implements), Subject)

    @property
    def referenced_subject(self) -> Subject | None:
        return self._object(_u(_SP.references), Subject)

    @referenced_subject.setter
    def referenced_subject(self, referenced: Subject | None) -> None:
        self._set_link(_u(_SP.references), referenced)

    @property
    def members(self) -> list[Subject]:
        """The member subjects of a subject group."""
        return self._objects(_u(_SP.contains), Subject)

    def _dependents(self) -> list[PassElement]:
        return self._union(self.incoming_message_exchanges, self.outgoing_message_exchanges)


def _is_extension(s: Subject) -> bool:
    return (s.kind in (SubjectKind.EXTENSION, SubjectKind.GUARD_EXTENSION, SubjectKind.MACRO_EXTENSION)
            or s.extended_subject is not None)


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
        """The subject this behavior belongs to. Tools also list the behavior of an extension in the subject it extends,
        for tools that only know standard PASS: it belongs to the extension then."""
        owners = self._owners()
        if len(owners) < 2:
            return owners[0] if owners else None
        extended = [e for s in owners if (e := s.extended_subject) is not None and e != s]
        outermost = [s for s in owners if s not in extended] or owners  # or: subjects extending each other
        return next((s for s in outermost if _is_extension(s)), outermost[0])

    def _owners(self) -> list[Subject]:
        """All subjects that list this behavior: an extension and the subject it extends may both do."""
        return list(self._union(self._objects(_u(_SP.belongsTo), Subject),
                                self._subjects_with(_u(_SP.containsBehavior), Subject),
                                self._subjects_with(_u(_SP.containsBaseBehavior), Subject)))

    @property
    def priority(self) -> int | None:
        """hasPriorityNumber. New behaviors get 1, as the PASS tools write it."""
        return self._integer(_u(_SP.hasPriorityNumber))

    @priority.setter
    def priority(self, value: int | None) -> None:
        """Sets hasPriorityNumber (a positive number), replacing the previous one; None removes it."""
        self._set_integer(_u(_SP.hasPriorityNumber), value, XSD.positiveInteger)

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

    def create_state(self, element_id: str, kind: StateKind) -> State:
        """Adds a state. The first state of a behavior becomes its initial state."""
        if kind is StateKind.OTHER:
            raise ValueError("Choose a specific state kind; OTHER has no ontology class to create")
        first = self.initial_state is None
        state = self._doc._create_element(element_id, _u(kind.value))
        self._link(_u(_SP.contains), state)
        view: State = self._doc._view(state.node)  # type: ignore[assignment]
        if first:
            view.is_initial_state = True
        return view

    def create_transition(self, element_id: str, source: State, target: State,
                          kind: TransitionKind | None = None) -> Transition:
        """Adds a transition. Without a kind, it follows from the source state: send states get send transitions,
        receive states receive transitions, all others do transitions. TIME creates a day-time timer transition."""
        self._own(source)
        self._own(target)
        if kind is None:
            kind = {StateKind.SEND: TransitionKind.SEND, StateKind.RECEIVE: TransitionKind.RECEIVE}.get(
                source.kind, TransitionKind.DO)
        type_iri = _SP.DayTimeTimerTransition if kind is TransitionKind.TIME else kind.value
        transition = self._doc._create_element(element_id, _u(type_iri))
        self._link(_u(_SP.contains), transition)
        view: Transition = self._doc._view(transition.node)  # type: ignore[assignment]
        view.source = source
        view.target = target
        return view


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

    @is_initial_state.setter
    def is_initial_state(self, initial: bool) -> None:
        """Makes this state the initial state of its behavior (replacing the previous one), or removes that role."""
        if initial:
            behavior = self.behavior
            if behavior is None:
                raise ValueError(f"{self!r} belongs to no behavior")
            for s in behavior.states:
                if s != self and s.is_initial_state:
                    s.is_initial_state = False
            behavior._remove_all(_u(_SP.hasInitialState))
            self.add_type(_SP.InitialStateOfBehavior)
            behavior._link(_u(_SP.hasInitialState), self)
            self._remove_all(_u(_SP.isInitialStateOf))
            self._link(_u(_SP.isInitialStateOf), behavior)
        else:
            self.remove_type(_SP.InitialStateOfBehavior)
            self._remove_incoming(_u(_SP.hasInitialState))
            self._remove_all(_u(_SP.isInitialStateOf))

    @property
    def is_end_state(self) -> bool:
        return self._is(_SP.EndState) or bool(self._subjects_with(_u(_SP.hasEndState), SubjectBehavior))

    @is_end_state.setter
    def is_end_state(self, end: bool) -> None:
        if end:
            behavior = self.behavior
            if behavior is None:
                raise ValueError(f"{self!r} belongs to no behavior")
            self.add_type(_SP.EndState)
            behavior._link(_u(_SP.hasEndState), self)
        else:
            self.remove_type(_SP.EndState)
            self._remove_incoming(_u(_SP.hasEndState))
            self._remove_all(_u(_SP.isEndStateOf))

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

    def _dependents(self) -> list[PassElement]:
        result: list[PassElement] = self._union(self.outgoing_transitions, self.incoming_transitions)
        # an Action groups a state with its outgoing transitions; without the state it is meaningless
        result += [c for c in self.containers if c._is(_SP.Action)]
        return result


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


def _find_exchange(sender: Subject, receiver: Subject, message: MessageSpecification) -> MessageExchange | None:
    return next((e for e in sender.outgoing_message_exchanges
                 if e.receiver == receiver and e.message_type == message), None)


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
        """hasPriorityNumber."""
        return self._integer(_u(_SP.hasPriorityNumber))

    @priority.setter
    def priority(self, value: int | None) -> None:
        """Sets hasPriorityNumber (a positive number), replacing the previous one; None removes it."""
        self._set_integer(_u(_SP.hasPriorityNumber), value, XSD.positiveInteger)

    @property
    def source(self) -> State | None:
        found = self._union(self._objects(_u(_SP.hasSourceState), State),
                            self._subjects_with(_u(_SP.hasOutgoingTransition), State))
        return found[0] if found else None

    @source.setter
    def source(self, source: State | None) -> None:
        # remove both directions of the old link, then write the direction PASS tools write
        if source is not None:
            self._own(source)
        self._remove_all(_u(_SP.hasSourceState))
        self._remove_incoming(_u(_SP.hasOutgoingTransition))
        if source is not None:
            self._link(_u(_SP.hasSourceState), source)

    @property
    def target(self) -> State | None:
        found = self._union(self._objects(_u(_SP.hasTargetState), State),
                            self._subjects_with(_u(_SP.hasIncomingTransition), State))
        return found[0] if found else None

    @target.setter
    def target(self, target: State | None) -> None:
        if target is not None:
            self._own(target)
        self._remove_all(_u(_SP.hasTargetState))
        self._remove_incoming(_u(_SP.hasIncomingTransition))
        if target is not None:
            self._link(_u(_SP.hasTargetState), target)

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

    def set_message(self, partner: Subject | None, message: MessageSpecification | None) -> None:
        """Sets what a send or receive transition sends or receives, and to or from whom.

        Writes the transition condition the PASS tools write, and links it to the matching message exchange of the
        process model (created if there is none). Raises ValueError for other kinds of transition.
        """
        kind = self.kind
        if kind not in (TransitionKind.SEND, TransitionKind.RECEIVE):
            raise ValueError(f"{self!r} is a {kind.name} transition; only send and receive transitions carry"
                             " messages")
        # check both before changing anything, so a rejected call leaves the model as it was
        if partner is not None:
            self._own(partner)
        if message is not None:
            self._own(message)
        send = kind is TransitionKind.SEND
        condition = self._condition_of_type(_SP.SendTransitionCondition if send else _SP.ReceiveTransitionCondition)
        condition._set_link(_u(_SP.requiresSendingOfMessage if send else _SP.requiresReceptionOfMessage), message)
        condition._set_link(_u(_SP.requiresMessageSentTo if send else _SP.requiresMessageSentFrom), partner)
        behavior = self.behavior
        own = behavior.subject if behavior else None
        exchange = None
        if behavior is not None and own is not None and partner is not None and message is not None:
            # a message exchange of another subject listing the behavior (the extended one) serves as well
            for s in [own, *behavior._owners()]:
                exchange = exchange or _find_exchange(*((s, partner) if send else (partner, s)), message)
            if exchange is None:
                exchange = self._create_exchange(*((own, partner) if send else (partner, own)), message)
        condition._set_link(_u(_SP.requiresPerformedMessageExchange), exchange)

    def set_timeout(self, timeout: timedelta) -> None:
        """Sets the timeout of a time transition. Raises ValueError for other kinds of transition."""
        if self.kind is not TransitionKind.TIME:
            raise ValueError(f"{self!r} is a {self.kind.name} transition; only time transitions have timeouts")
        condition = self._condition_of_type(_SP.DayTimeTimerTransitionCondition)
        condition.set_value(_SP.hasDayTimeDurationTimeOutTime, iso_duration(timeout), str(XSD.dayTimeDuration))

    def _condition_of_type(self, type_iri: str) -> PassElement:
        existing = self.condition
        if existing is not None:
            return existing
        base = last_segment(self.id or self.iri) + "_condition"
        condition = self._doc._create_element(self._doc._fresh_id(base), _u(type_iri))
        self._link(_u(_SP.hasTransitionCondition), condition)
        behavior = self.behavior
        if behavior is not None:
            behavior._link(_u(_SP.contains), condition)
        return self._doc._view(condition.node)

    def _create_exchange(self, sender: Subject, receiver: Subject, message: MessageSpecification) -> MessageExchange:
        # create it where the sending subject lives, preferring its layer over the whole model
        containers = sorted(sender.containers, key=lambda c: not isinstance(c, ModelLayer))
        home = next((c for c in containers if isinstance(c, InteractionContainer)), None)
        if home is None:
            raise ValueError(f"{sender!r} is in no process model or layer")
        element_id = self._doc._fresh_id(f"{_local_id(message)}_from_{_local_id(sender)}_to_{_local_id(receiver)}")
        return home.create_message_exchange(element_id, sender, receiver, message)

    def _dependents(self) -> list[PassElement]:
        condition = self.condition
        # only take the condition along if no other transition uses it
        if condition is not None and len(condition._subjects_with(_u(_SP.hasTransitionCondition), Transition)) == 1:
            return [condition]
        return []


# ---------------------------------------------------------------- messages

class MessageSpecification(PassElement):
    __slots__ = ()

    @property
    def payloads(self) -> list[PassElement]:
        return self._objects(_u(_SP.containsPayloadDescription), PassElement)

    @property
    def exchanges(self) -> list[MessageExchange]:
        return self._subjects_with(_u(_SP.hasMessageType), MessageExchange)

    def _dependents(self) -> list[PassElement]:
        return self._union(self.exchanges, self.payloads)


class MessageExchange(PassElement):
    __slots__ = ()

    @property
    def sender(self) -> Subject | None:
        found = self._union(self._objects(_u(_SP.hasSender), Subject),
                            self._subjects_with(_u(_SP.hasOutgoingMessageExchange), Subject))
        return found[0] if found else None

    @sender.setter
    def sender(self, sender: Subject | None) -> None:
        if sender is not None:
            self._own(sender)
        self._remove_all(_u(_SP.hasSender))
        self._remove_incoming(_u(_SP.hasOutgoingMessageExchange))
        if sender is not None:
            self._link(_u(_SP.hasSender), sender)

    @property
    def receiver(self) -> Subject | None:
        found = self._union(self._objects(_u(_SP.hasReceiver), Subject),
                            self._subjects_with(_u(_SP.hasIncomingMessageExchange), Subject))
        return found[0] if found else None

    @receiver.setter
    def receiver(self, receiver: Subject | None) -> None:
        if receiver is not None:
            self._own(receiver)
        self._remove_all(_u(_SP.hasReceiver))
        self._remove_incoming(_u(_SP.hasIncomingMessageExchange))
        if receiver is not None:
            self._link(_u(_SP.hasReceiver), receiver)

    @property
    def message_type(self) -> MessageSpecification | None:
        return self._object(_u(_SP.hasMessageType), MessageSpecification)

    @message_type.setter
    def message_type(self, message: MessageSpecification | None) -> None:
        self._set_link(_u(_SP.hasMessageType), message)


def utf16_key(text: str) -> bytes:
    """A sort key that orders strings by UTF-16 code units, as Java's String.compareTo does."""
    return text.encode("utf-16-be", "surrogatepass")


def by_iri(element: PassElement | ElementSnapshot) -> bytes:
    """The sort key of every list of elements, views and snapshots alike: the IRI in UTF-16 code units, as in Java.
    Python's own string order compares code points, which differs for characters above U+FFFF."""
    return utf16_key(element.iri)


def choose_label(labels_by_tag: dict[str, str]) -> str | None:
    """From labels sorted by tag: the first English one (en or en-*), else the untagged one, else the first."""
    for tag, text in labels_by_tag.items():
        if tag == "en" or tag.startswith("en-"):
            return text
    if "" in labels_by_tag:
        return labels_by_tag[""]
    return next(iter(labels_by_tag.values()), None)


def _local_id(e: PassElement) -> str:
    return last_segment(e.id or e.iri)


def iso_duration(d: timedelta) -> str:
    """An ISO 8601 duration as Java's Duration.toString writes it (PT1H30M, PT0.5S, PT48H)."""
    total = d.total_seconds()
    sign = "-" if total < 0 else ""
    micros = abs(d.days * 86_400_000_000 + d.seconds * 1_000_000 + d.microseconds)
    hours, rest = divmod(micros, 3_600_000_000)
    minutes, rest = divmod(rest, 60_000_000)
    seconds, fraction = divmod(rest, 1_000_000)
    if micros == 0:
        return "PT0S"
    text = "PT"
    if hours:
        text += f"{sign}{hours}H"
    if minutes:
        text += f"{sign}{minutes}M"
    if seconds or fraction:
        text += f"{sign}{seconds}" + (f".{fraction:06d}".rstrip("0") if fraction else "") + "S"
    return text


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
