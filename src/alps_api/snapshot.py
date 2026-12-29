"""Snapshots: immutable plain-Python copies of a process model for fast runtime use (port of alps.java.api's
snapshot layer).

A snapshot holds objects that point to each other directly (``state.outgoing_transitions``, ``transition.target``,
``transition.partner``, ...): no RDF, no inference and no lookups in a graph. That is meant for programs that read a
model many times, such as a workflow engine or a simulator.

Create one with ``model.snapshot()``. It copies subjects, behaviors, states, transitions (with what their
conditions say), message specifications and message exchanges, each with its ID, labels, comment, stated types and
literal values. It does not change when the document changes afterwards: take a new snapshot then. Lists are
tuples sorted by IRI, so the same model always gives the same order. Layers are flattened: the snapshot holds the
elements of all layers of the model. Links to elements outside the model are left empty (None).
"""

from __future__ import annotations

import re
from datetime import timedelta
from typing import TYPE_CHECKING, TypeVar

from .elements import (
    by_iri,
    choose_label,
    AlpsTransitionType,
    BehaviorKind,
    MessageExchange,
    MessageSpecification,
    PassElement,
    State,
    StateKind,
    Subject,
    SubjectBehavior,
    SubjectKind,
    Transition,
    TransitionKind,
)

if TYPE_CHECKING:
    from .elements import ProcessModel

S = TypeVar("S", bound="ElementSnapshot")


class ElementSnapshot:
    """What every element of a snapshot has. Snapshots of the same kind and IRI are equal."""

    __slots__ = ("_iri", "_id", "_labels", "_comment", "_type_iris", "_literals")

    def __init__(self, source: PassElement):
        self._iri = source.iri
        self._id = source.id
        self._labels = dict(source.labels)
        self._comment = source.comment
        self._type_iris = frozenset(source.type_iris)
        self._literals = {p: tuple(v) for p, v in source.literals().items()}

    @property
    def iri(self) -> str:
        """The element's IRI, its identity in the model."""
        return self._iri

    @property
    def id(self) -> str | None:
        """The model component ID (hasModelComponentID)."""
        return self._id

    @property
    def label(self) -> str | None:
        """The label to show: the same rule as PassElement.label (English, else untagged, else the first tag)."""
        return choose_label(self._labels)

    @property
    def labels(self) -> dict[str, str]:
        """All labels by language tag ('' for none), sorted by tag; a copy."""
        return dict(self._labels)

    @property
    def comment(self) -> str | None:
        return self._comment

    @property
    def type_iris(self) -> frozenset[str]:
        """The types stated in the model (not inferred ones)."""
        return self._type_iris

    @property
    def literals(self) -> dict[str, tuple[str, ...]]:
        """All literal values stated for the element, by property IRI, such as SimpleSim values; a copy."""
        return dict(self._literals)

    def value(self, property_iri: str) -> str | None:
        """The first literal value of a property."""
        values = self._literals.get(property_iri)
        return values[0] if values else None

    @property
    def name(self) -> str:
        """The ID if there is one, else the last part of the IRI: a short name for messages and logs."""
        if self._id is not None:
            return self._id
        cut = max(self._iri.rfind("#"), self._iri.rfind("/"))
        return self._iri[cut + 1:] if 0 <= cut < len(self._iri) - 1 else self._iri

    def __eq__(self, other: object) -> bool:
        return type(other) is type(self) and other._iri == self._iri  # type: ignore[attr-defined]

    def __hash__(self) -> int:
        return hash(self._iri)

    def __repr__(self) -> str:
        return f"{type(self).__name__.removesuffix('Snapshot')} {self.name}"

    def __setattr__(self, name: str, value: object) -> None:
        if not name.startswith("_"):
            raise AttributeError(f"{type(self).__name__} is immutable")
        object.__setattr__(self, name, value)


class SubjectSnapshot(ElementSnapshot):
    __slots__ = ("_kind", "_start", "_multi", "_abstract", "_max", "_behaviors", "_base", "_incoming", "_outgoing",
                 "_referenced", "_extended")

    def __init__(self, source: Subject):
        super().__init__(source)
        self._kind = source.kind
        self._start = source.is_start_subject
        self._multi = source.is_multi_subject
        self._abstract = source.is_abstract
        self._max = source.maximum_instances
        self._behaviors: tuple[SubjectBehaviorSnapshot, ...] = ()
        self._base: SubjectBehaviorSnapshot | None = None
        self._incoming: tuple[MessageExchangeSnapshot, ...] = ()
        self._outgoing: tuple[MessageExchangeSnapshot, ...] = ()
        self._referenced: SubjectSnapshot | None = None
        self._extended: SubjectSnapshot | None = None

    @property
    def kind(self) -> SubjectKind:
        return self._kind

    @property
    def is_start_subject(self) -> bool:
        return self._start

    @property
    def is_multi_subject(self) -> bool:
        return self._multi

    @property
    def is_abstract(self) -> bool:
        return self._abstract

    @property
    def maximum_instances(self) -> int | None:
        """The maximum number of instances, if the model states one."""
        return self._max

    @property
    def behaviors(self) -> tuple[SubjectBehaviorSnapshot, ...]:
        """All behaviors of the subject: base, guard, macro and extension behaviors."""
        return self._behaviors

    @property
    def base_behavior(self) -> SubjectBehaviorSnapshot | None:
        """The behavior the subject starts in."""
        return self._base

    @property
    def incoming_message_exchanges(self) -> tuple[MessageExchangeSnapshot, ...]:
        """Message exchanges in which this subject is the receiver."""
        return self._incoming

    @property
    def outgoing_message_exchanges(self) -> tuple[MessageExchangeSnapshot, ...]:
        """Message exchanges in which this subject is the sender."""
        return self._outgoing

    @property
    def extended_subject(self) -> SubjectSnapshot | None:
        """For a subject extension (ALPS): the subject it extends, if it is in the same snapshot."""
        return self._extended

    @property
    def referenced_subject(self) -> SubjectSnapshot | None:
        """For an interface subject: the fully specified subject it stands for, if it is in the same snapshot."""
        return self._referenced


class SubjectBehaviorSnapshot(ElementSnapshot):
    __slots__ = ("_kind", "_priority", "_subject", "_owners", "_states", "_transitions", "_initial", "_ends")

    def __init__(self, source: SubjectBehavior):
        super().__init__(source)
        self._kind = source.kind
        self._priority = source.priority
        self._subject: SubjectSnapshot | None = None
        # all subjects that list the behavior: an extension and the subject it extends may both do
        self._owners: tuple[SubjectSnapshot, ...] = ()
        self._states: tuple[StateSnapshot, ...] = ()
        self._transitions: tuple[TransitionSnapshot, ...] = ()
        self._initial: StateSnapshot | None = None
        self._ends: tuple[StateSnapshot, ...] = ()

    @property
    def kind(self) -> BehaviorKind:
        return self._kind

    @property
    def subject(self) -> SubjectSnapshot | None:
        """The subject the behavior belongs to (the extension, if the subject it extends lists the behavior too)."""
        return self._subject

    @property
    def priority(self) -> int | None:
        return self._priority

    @property
    def states(self) -> tuple[StateSnapshot, ...]:
        return self._states

    @property
    def transitions(self) -> tuple[TransitionSnapshot, ...]:
        return self._transitions

    @property
    def initial_state(self) -> StateSnapshot | None:
        """Where an instance of the behavior starts."""
        return self._initial

    @property
    def end_states(self) -> tuple[StateSnapshot, ...]:
        return self._ends

    def state(self, element_id: str) -> StateSnapshot | None:
        """The state with the given ID."""
        return next((s for s in self._states if s.id == element_id), None)


class StateSnapshot(ElementSnapshot):
    __slots__ = ("_kind", "_initial", "_end", "_function", "_behavior", "_outgoing", "_incoming", "_macro",
                 "_inner", "_initial_inner", "_containing")

    def __init__(self, source: State):
        super().__init__(source)
        self._kind = source.kind
        self._initial = source.is_initial_state
        self._end = source.is_end_state
        function = source.function_specification
        self._function = function.iri if function is not None else None
        self._behavior: SubjectBehaviorSnapshot | None = None
        self._outgoing: tuple[TransitionSnapshot, ...] = ()
        self._incoming: tuple[TransitionSnapshot, ...] = ()
        self._macro: SubjectBehaviorSnapshot | None = None
        self._inner: tuple[StateSnapshot, ...] = ()
        self._initial_inner: StateSnapshot | None = None
        self._containing: StateSnapshot | None = None

    @property
    def kind(self) -> StateKind:
        return self._kind

    @property
    def is_initial_state(self) -> bool:
        return self._initial

    @property
    def is_end_state(self) -> bool:
        return self._end

    @property
    def is_send(self) -> bool:
        return self._kind is StateKind.SEND

    @property
    def is_receive(self) -> bool:
        return self._kind is StateKind.RECEIVE

    @property
    def is_do(self) -> bool:
        return self._kind is StateKind.DO

    @property
    def behavior(self) -> SubjectBehaviorSnapshot | None:
        return self._behavior

    @property
    def outgoing_transitions(self) -> tuple[TransitionSnapshot, ...]:
        """Transitions leaving this state: the choices an instance in this state has."""
        return self._outgoing

    @property
    def incoming_transitions(self) -> tuple[TransitionSnapshot, ...]:
        return self._incoming

    @property
    def function_specification_iri(self) -> str | None:
        """The IRI of the state's function specification (what a do state does), if any."""
        return self._function

    @property
    def inner_states(self) -> tuple[StateSnapshot, ...]:
        """States inside this one (the paths of a choice segment, the states of a path or group state)."""
        return self._inner

    @property
    def initial_inner_state(self) -> StateSnapshot | None:
        """For a choice segment path: the state its inner flow starts in."""
        return self._initial_inner

    @property
    def containing_state(self) -> StateSnapshot | None:
        """The state this one is inside (a choice segment path, choice segment or group state), if any."""
        return self._containing

    @property
    def macro_behavior(self) -> SubjectBehaviorSnapshot | None:
        """For a macro state: the macro behavior it runs, if it is in the same snapshot."""
        return self._macro


# java.time.Duration.parse's pattern, so both libraries read the same timeouts
_JAVA_DURATION = re.compile(
    r"([-+]?)P(?:([-+]?[0-9]+)D)?(T(?:([-+]?[0-9]+)H)?(?:([-+]?[0-9]+)M)?(?:([-+]?[0-9]+)(?:[.,]([0-9]{0,9}))?S)?)?",
    re.IGNORECASE)


def parse_day_time_duration(text: str) -> timedelta | None:
    """A day-time duration (PT5M, P1DT2H) as a timedelta, read like Java's Duration.parse; None if it cannot be
    read that way (year-month durations such as P1M, invalid values, values beyond Java's range of a long of
    seconds), and None too for the values Java reads but a timedelta cannot hold (beyond 999,999,999 days)."""
    parsed = java_duration(text)
    if parsed is None:
        return None
    seconds, nanos = parsed
    try:
        return timedelta(seconds=seconds, microseconds=nanos / 1000)
    except OverflowError:
        return None


_LONG_MIN, _LONG_MAX = -(2 ** 63), 2 ** 63 - 1
_NANOS = 1_000_000_000


def _long(value: int) -> int:
    if not _LONG_MIN <= value <= _LONG_MAX:
        raise OverflowError
    return value


def java_duration(text: str) -> tuple[int, int] | None:
    """Java's Duration.parse: (seconds, nanoseconds 0-999,999,999), or None where it throws, also where a number or
    a step of its arithmetic leaves the range of a long (FORMAT.md in alps.conformance)."""
    m = _JAVA_DURATION.fullmatch(text)
    if m is None or not (m.group(2) or m.group(4) or m.group(5) or m.group(6)):
        return None
    if m.group(3) is not None and not (m.group(4) or m.group(5) or m.group(6)):
        return None  # "P1DT": a T must be followed by a part
    try:
        days, hours, minutes, secs = (_long(_long(int(g)) * unit) if g else 0
                                      for g, unit in ((m.group(2), 86_400), (m.group(4), 3_600), (m.group(5), 60),
                                                      (m.group(6), 1)))
        fraction = m.group(7) or ""
        nanos = int((fraction + "000000000")[:9]) if fraction else 0
        if (m.group(6) or "").startswith("-"):
            nanos = -nanos
        seconds = _long(days + _long(hours + _long(minutes + secs)))
        seconds, nanos = _long(seconds + nanos // _NANOS), nanos % _NANOS  # ofSeconds(seconds, nanos)
        if m.group(1) == "-":  # negated(): exact, the whole seconds truncated must fit a long, then ofSeconds
            total = -(seconds * _NANOS + nanos)
            whole = _long(-(-total // _NANOS) if total < 0 else total // _NANOS)
            rest = total - whole * _NANOS
            seconds, nanos = _long(whole + rest // _NANOS), rest % _NANOS
    except OverflowError:
        return None
    return seconds, nanos


class TransitionSnapshot(ElementSnapshot):
    __slots__ = ("_kind", "_alps", "_priority", "_timeout", "_behavior", "_source", "_target", "_message",
                 "_partner", "_exchange")

    def __init__(self, source: Transition):
        super().__init__(source)
        self._kind = source.kind
        self._alps = source.alps_type
        self._priority = source.priority
        self._timeout = source.timeout
        self._behavior: SubjectBehaviorSnapshot | None = None
        self._source: StateSnapshot | None = None
        self._target: StateSnapshot | None = None
        self._message: MessageSpecificationSnapshot | None = None
        self._partner: SubjectSnapshot | None = None
        self._exchange: MessageExchangeSnapshot | None = None

    @property
    def kind(self) -> TransitionKind:
        return self._kind

    @property
    def alps_type(self) -> AlpsTransitionType:
        return self._alps

    @property
    def is_send(self) -> bool:
        return self._kind is TransitionKind.SEND

    @property
    def is_receive(self) -> bool:
        return self._kind is TransitionKind.RECEIVE

    @property
    def behavior(self) -> SubjectBehaviorSnapshot | None:
        return self._behavior

    @property
    def priority(self) -> int | None:
        return self._priority

    @property
    def source(self) -> StateSnapshot | None:
        return self._source

    @property
    def target(self) -> StateSnapshot | None:
        return self._target

    @property
    def message_type(self) -> MessageSpecificationSnapshot | None:
        """For a send or receive transition: the message sent or received."""
        return self._message

    @property
    def partner(self) -> SubjectSnapshot | None:
        """For a send transition the receiver, for a receive transition the sender."""
        return self._partner

    @property
    def message_exchange(self) -> MessageExchangeSnapshot | None:
        """The message exchange the condition refers to, if it states one."""
        return self._exchange

    @property
    def timeout(self) -> str | None:
        """For a time transition: the timeout as written in the model (an ISO 8601 duration or a date)."""
        return self._timeout

    @property
    def timeout_duration(self) -> timedelta | None:
        """The timeout as a timedelta, if it is a day-time duration (PT5M, P1DT2H); None for year-month durations
        (P1M), values that are no duration, and durations a timedelta cannot hold (beyond 999,999,999 days; Java's
        Duration still holds some of them)."""
        return parse_day_time_duration(self._timeout) if self._timeout is not None else None


class MessageSpecificationSnapshot(ElementSnapshot):
    __slots__ = ("_payloads",)

    def __init__(self, source: MessageSpecification):
        super().__init__(source)
        self._payloads = tuple(p.iri for p in source.payloads)

    @property
    def payload_iris(self) -> tuple[str, ...]:
        """The IRIs of the message's payload descriptions."""
        return self._payloads


class MessageExchangeSnapshot(ElementSnapshot):
    __slots__ = ("_sender", "_receiver", "_message")

    def __init__(self, source: MessageExchange):
        super().__init__(source)
        self._sender: SubjectSnapshot | None = None
        self._receiver: SubjectSnapshot | None = None
        self._message: MessageSpecificationSnapshot | None = None

    @property
    def sender(self) -> SubjectSnapshot | None:
        return self._sender

    @property
    def receiver(self) -> SubjectSnapshot | None:
        return self._receiver

    @property
    def message_type(self) -> MessageSpecificationSnapshot | None:
        return self._message


class ProcessSnapshot:
    """An immutable copy of one process model. Create one with ``model.snapshot()``."""

    __slots__ = ("_iri", "_id", "_subjects", "_start", "_messages", "_exchanges", "_by_iri")

    def __init__(self, model: ProcessModel):
        builder = _Builder(model)
        object.__setattr__(self, "_iri", model.iri)
        object.__setattr__(self, "_id", model.id)
        object.__setattr__(self, "_subjects", _sorted(builder.subjects))
        object.__setattr__(self, "_start", builder.all(model.start_subjects, builder.subjects))
        object.__setattr__(self, "_messages", _sorted(builder.messages))
        object.__setattr__(self, "_exchanges", _sorted(builder.exchanges))
        object.__setattr__(self, "_by_iri", dict(builder.by_iri))

    def __setattr__(self, name: str, value: object) -> None:
        raise AttributeError("ProcessSnapshot is immutable")

    @property
    def iri(self) -> str:
        """The process model's IRI."""
        return self._iri

    @property
    def id(self) -> str | None:
        return self._id

    @property
    def subjects(self) -> tuple[SubjectSnapshot, ...]:
        return self._subjects

    @property
    def start_subjects(self) -> tuple[SubjectSnapshot, ...]:
        """The subjects an instance of the process starts with."""
        return self._start

    @property
    def message_specifications(self) -> tuple[MessageSpecificationSnapshot, ...]:
        return self._messages

    @property
    def message_exchanges(self) -> tuple[MessageExchangeSnapshot, ...]:
        return self._exchanges

    def element(self, iri: str, kind: type[S] = ElementSnapshot) -> S | None:  # type: ignore[assignment]
        """Any element of the snapshot by IRI, optionally only of one kind, e.g. element(iri, StateSnapshot)."""
        found = self._by_iri.get(iri)
        return found if isinstance(found, kind) else None

    def subject(self, element_id: str) -> SubjectSnapshot | None:
        """The subject with the given ID."""
        return next((s for s in self._subjects if s.id == element_id), None)

    def message_specification(self, element_id: str) -> MessageSpecificationSnapshot | None:
        """The message specification with the given ID."""
        return next((m for m in self._messages if m.id == element_id), None)

    def __len__(self) -> int:
        """How many elements the snapshot holds."""
        return len(self._by_iri)

    def matching_receives(self, send: TransitionSnapshot) -> tuple[TransitionSnapshot, ...]:
        """The receive transitions that can take the message a send transition sends: in the behaviors of its
        receiver, receiving the same message from the sending subject (or from any sender, if they name none)."""
        return self._counterparts(send, lambda t: t.is_receive)

    def matching_sends(self, receive: TransitionSnapshot) -> tuple[TransitionSnapshot, ...]:
        """The send transitions whose message a receive transition can take (see matching_receives)."""
        return self._counterparts(receive, lambda t: t.is_send)

    def _counterparts(self, t: TransitionSnapshot, kind) -> tuple[TransitionSnapshot, ...]:
        own = t.behavior._owners if t.behavior is not None else ()
        if t.partner is None or t.message_type is None or not own:
            return ()
        return tuple(other for b in t.partner.behaviors for other in b.transitions
                     if kind(other) and other.message_type == t.message_type
                     and (other.partner is None or any(_same(other.partner, s) for s in own)))

    def __repr__(self) -> str:
        return f"ProcessSnapshot {self._id or self._iri} ({len(self._subjects)} subjects, {len(self)} elements)"


def _same(a: SubjectSnapshot, b: SubjectSnapshot) -> bool:
    return a == b or a.referenced_subject == b or b.referenced_subject == a


def _sorted(snaps: dict[str, S]) -> tuple[S, ...]:
    return tuple(sorted(snaps.values(), key=by_iri))


class _Builder:
    """Copies the model in two passes: first every element, then the links between them."""

    def __init__(self, model: ProcessModel):
        self.by_iri: dict[str, ElementSnapshot] = {}
        subject_views = model.elements(Subject)
        behavior_views = model.elements(SubjectBehavior)
        state_views = model.elements(State)
        transition_views = model.elements(Transition)
        message_views = model.elements(MessageSpecification)
        exchange_views = model.elements(MessageExchange)
        self.subjects = self.copy(subject_views, SubjectSnapshot)
        self.behaviors = self.copy(behavior_views, SubjectBehaviorSnapshot)
        self.states = self.copy(state_views, StateSnapshot)
        self.transitions = self.copy(transition_views, TransitionSnapshot)
        self.messages = self.copy(message_views, MessageSpecificationSnapshot)
        self.exchanges = self.copy(exchange_views, MessageExchangeSnapshot)

        for s in subject_views:
            snap = self.subjects.get(s.iri)
            if snap is None:
                continue
            snap._behaviors = self.all(s.behaviors, self.behaviors)
            for b in snap._behaviors:
                b._owners += (snap,)
            snap._base = self.one(s.base_behavior, self.behaviors)
            snap._incoming = self.all(s.incoming_message_exchanges, self.exchanges)
            snap._outgoing = self.all(s.outgoing_message_exchanges, self.exchanges)
            snap._referenced = self.one(s.referenced_subject, self.subjects)
            snap._extended = self.one(s.extended_subject, self.subjects)
        for b in behavior_views:
            snap = self.behaviors.get(b.iri)
            if snap is None:
                continue
            snap._subject = self.one(b.subject, self.subjects)
            snap._states = self.all(b.states, self.states)
            snap._transitions = self.all(b.transitions, self.transitions)
            snap._initial = self.one(b.initial_state, self.states)
            snap._ends = self.all(b.end_states, self.states)
        for st in state_views:
            snap = self.states.get(st.iri)
            if snap is None:
                continue
            snap._behavior = self.one(st.behavior, self.behaviors)
            snap._outgoing = self.all(st.outgoing_transitions, self.transitions)
            snap._incoming = self.all(st.incoming_transitions, self.transitions)
            snap._macro = self.one(st.macro_behavior, self.behaviors)
            snap._inner = self.all(st.inner_states, self.states)
            snap._initial_inner = self.one(st.initial_inner_state, self.states)
            snap._containing = self.one(next((c for c in st.containers if isinstance(c, State)), None), self.states)
        for t in transition_views:
            snap = self.transitions.get(t.iri)
            if snap is None:
                continue
            snap._behavior = self.one(t.behavior, self.behaviors)
            snap._source = self.one(t.source, self.states)
            snap._target = self.one(t.target, self.states)
            snap._message = self.one(t.message_type, self.messages)
            snap._partner = self.one(t.partner, self.subjects)
            condition = t.condition
            snap._exchange = self.one(condition.message_exchange if condition else None, self.exchanges)
        for x in exchange_views:
            snap = self.exchanges.get(x.iri)
            if snap is None:
                continue
            snap._sender = self.one(x.sender, self.subjects)
            snap._receiver = self.one(x.receiver, self.subjects)
            snap._message = self.one(x.message_type, self.messages)

    def copy(self, views: list, factory: type[S]) -> dict[str, S]:
        result: dict[str, S] = {}
        for v in views:
            if v.iri in self.by_iri:
                continue  # an element with two kinds keeps the first
            snap = factory(v)
            result[v.iri] = snap
            self.by_iri[v.iri] = snap
        return result

    @staticmethod
    def all(views: list[PassElement], snaps: dict[str, S]) -> tuple[S, ...]:
        found = {snaps[v.iri] for v in views if v.iri in snaps}
        return tuple(sorted(found, key=by_iri))

    @staticmethod
    def one(view: PassElement | None, snaps: dict[str, S]) -> S | None:
        return snaps.get(view.iri) if view is not None else None


__all__ = ["ProcessSnapshot", "ElementSnapshot", "SubjectSnapshot", "SubjectBehaviorSnapshot", "StateSnapshot",
           "TransitionSnapshot", "MessageSpecificationSnapshot", "MessageExchangeSnapshot",
           "parse_day_time_duration"]
