"""Validation of a document (port of the Java library's Validator; see validation.Check for the groups).

Works on the graph with inferences, so links count in whichever direction they are stated. Never changes the
document.
"""

from __future__ import annotations

from functools import lru_cache
from importlib import resources
from typing import TYPE_CHECKING, NamedTuple

from rdflib import OWL, RDF, RDFS, Graph, Namespace, URIRef

from . import _inference, _iri_split
from ._iri_split import last_segment
from .elements import (
    BehaviorKind,
    ConditionKind,
    MessageExchange,
    MessageSpecification,
    ModelLayer,
    PassElement,
    ProcessModel,
    State,
    StateKind,
    Subject,
    SubjectBehavior,
    SubjectKind,
    Transition,
    TransitionCondition,
    TransitionKind,
)
from .validation import Check, Severity, ValidationIssue, ValidationOptions, ValidationReport
from .vocab import Alps, StandardPass

if TYPE_CHECKING:
    from .document import PassDocument

SH = Namespace("http://www.w3.org/ns/shacl#")
_PASS_NAMESPACES = (StandardPass.NS, Alps.NS)

#: The broad kinds of element. A link whose property's range falls under one of them must point to an element of
#: that kind; within it, any type is accepted (a subject typed only FullySpecifiedSubject may well be the
#: StartSubject a range asks for).
_KINDS = ("PASSProcessModel", "ModelLayer", "Subject", "SubjectBehavior", "State", "Transition",
          "TransitionCondition", "MessageSpecification", "MessageExchange", "PayloadDescription",
          "FunctionSpecification", "DataMappingFunction", "DataTypeDefinition", "InputPoolConstraint",
          "CommunicationChannel", "CommunicationRestriction", "SubjectExecutionMapping", "PassiveObjectLifecycle",
          "POLState", "POLTransition", "POLStateConstraint", "AdditionalAttribute",
          "Simple2DVisualizationPathPoint")

#: Kinds whose elements a model cannot do without; dangling links to them are warnings.
_CORE_KINDS = {URIRef(StandardPass.NS + k) for k in ("State", "Transition", "Subject", "SubjectBehavior",
                                                   "MessageSpecification", "MessageExchange", "TransitionCondition")}

_SEND_STATE_TRANSITIONS = {TransitionKind.SEND, TransitionKind.SENDING_FAILED, TransitionKind.TIME,
                           TransitionKind.USER_CANCEL}
_RECEIVE_STATE_TRANSITIONS = {TransitionKind.RECEIVE, TransitionKind.TIME, TransitionKind.USER_CANCEL}


#: The last part of an IRI, for element names and SHACL rule names (GraphDocument.localName in Java)
local_name = last_segment

#: Namespace and local name of types and properties, as Jena splits them (Resource.getNameSpace/getLocalName)
_jena_local_name = _iri_split.local_name
_namespace = _iri_split.namespace


@lru_cache(maxsize=1)
def _shapes() -> Graph:
    graph = Graph()
    graph.parse(data=(resources.files("alps_api") / "resources" / "pass-shapes.ttl").read_bytes(), format="turtle")
    return graph


@lru_cache(maxsize=1)
def _disjoint_pairs() -> list[tuple[URIRef, URIRef]]:
    return sorted((s, o) for s, o in _inference.schema().subject_objects(OWL.disjointWith)
                  if isinstance(s, URIRef) and isinstance(o, URIRef))


@lru_cache(maxsize=1)
def _defined_classes() -> frozenset[URIRef]:
    return frozenset(s for s in _inference.schema().subjects(RDF.type, OWL.Class) if isinstance(s, URIRef))


@lru_cache(maxsize=1)
def _object_properties() -> frozenset[URIRef]:
    return frozenset(s for s in _inference.schema().subjects(RDF.type, OWL.ObjectProperty) if isinstance(s, URIRef))


def _in_pass_namespace(node) -> bool:
    return isinstance(node, URIRef) and _namespace(str(node)) in _PASS_NAMESPACES


def _utf16(text: str) -> bytes:
    """A sort key that orders strings by UTF-16 code units (Python compares code points, which differ above U+FFFF)."""
    return text.encode("utf-16-be", "surrogatepass")


class _Communication(NamedTuple):
    subject: Subject
    partner: Subject
    message: MessageSpecification


class Validator:

    def __init__(self, doc: PassDocument, options: ValidationOptions):
        self.doc = doc
        self.options = options
        self.graph = doc.graph
        self.raw = doc.raw_graph
        self.hierarchy = doc._current_hierarchy()
        self.issues: list[ValidationIssue] = []

    @staticmethod
    def validate(doc: PassDocument, options: ValidationOptions) -> ValidationReport:
        v = Validator(doc, options)
        if options.enabled:
            if Check.STRUCTURE in options.checks:
                v.structure()
                v.unknown_classes()
                v.ignored_numbers()
            if Check.CONTRADICTIONS in options.checks:
                v.contradictions()
            if Check.LINK_TYPES in options.checks:
                v.link_types()
            if Check.BEHAVIOR in options.checks:
                v.behavior()
            if Check.INTERACTION in options.checks:
                v.interaction()
        unique = list(dict.fromkeys(v.issues))
        # ties (one element, several findings of a rule) by message; strings compare by UTF-16 code units, as Java's
        # String.compareTo does (FORMAT.md in alps.conformance)
        unique.sort(key=lambda i: (-i.severity.value, _utf16(i.rule), _utf16(i.element_iri), _utf16(i.message)))
        return ValidationReport(unique)

    # ---------------------------------------------------------------- reporting

    def report(self, check: Check, rule: str, severity: Severity, element: PassElement | str, message: str) -> None:
        if isinstance(element, PassElement):
            iri, message = element.iri, f"{self.describe(element)}: {message}"
        else:
            iri = element
        if (check not in self.options.checks or rule in self.options.disabled_rules
                or not severity.at_least(self.options.minimum_severity)):
            return
        self.issues.append(ValidationIssue(severity, rule, check, iri, message))

    @staticmethod
    def describe(e: PassElement) -> str:
        kind = "Element" if type(e) is PassElement else type(e).__name__
        return f"{kind} '{e.id if e.id is not None else local_name(e.iri)}'"

    def describe_iri(self, iri: str) -> str:
        element = self.doc.element(iri)
        return self.describe(element) if element is not None else f"<{iri}>"

    def has_type(self, node, type_node: URIRef) -> bool:
        return (node, RDF.type, type_node) in self.graph

    # ---------------------------------------------------------------- STRUCTURE

    def structure(self) -> None:
        import pyshacl  # imported here: loading it takes a moment, and only this check needs it

        _conforms, results, _text = pyshacl.validate(
            self.graph, shacl_graph=_shapes(), inference="none", abort_on_first=False, allow_infos=True,
            allow_warnings=True, meta_shacl=False, advanced=False, js=False, inplace=True)
        for result in results.subjects(RDF.type, SH.ValidationResult):
            focus = results.value(result, SH.focusNode)
            # Only elements of this document, not individuals of the ontologies: the node appears in any position
            # of the document's own statements (raw.containsResource in Java; FORMAT.md in alps.conformance)
            if not isinstance(focus, URIRef) or not ((focus, None, None) in self.raw or (None, focus, None) in self.raw
                                                     or (None, None, focus) in self.raw):
                continue
            source = results.value(result, SH.sourceShape)
            rule = local_name(str(source)) if isinstance(source, URIRef) else "shape"
            message = f"{self.describe_iri(str(focus))}: {results.value(result, SH.resultMessage) or ''}"
            value = results.value(result, SH.value)
            if value is not None:
                message += f" (found {self.describe_iri(str(value)) if isinstance(value, URIRef) else value})"
            level = str(results.value(result, SH.resultSeverity) or "")
            severity = Severity.INFO if level.endswith("#Info") else (
                Severity.WARNING if level.endswith("#Warning") else Severity.ERROR)
            self.report(Check.STRUCTURE, rule, severity, str(focus), message)

    def unknown_classes(self) -> None:
        """Types in the Standard PASS or ALPS namespace that the ontologies do not define (a typo, another version)."""
        for s, t in sorted(self.raw.subject_objects(RDF.type)):
            if not isinstance(s, URIRef) or not _in_pass_namespace(t) or t in _defined_classes():
                continue
            self.report(Check.STRUCTURE, "unknown-class", Severity.WARNING, str(s),
                        f"{self.describe_iri(str(s))}: is typed {_jena_local_name(str(t))}, which Standard PASS 1.1.0 and"
                        f" ALPS 0.9.1 do not define (in the namespace <{_namespace(str(t))}>)")

    def ignored_numbers(self) -> None:
        """Values that should be a number but are read as none, so that nobody loses a priority without noticing. The
        Visio stencils write ``*`` for "unlimited", which is fine as a maximum or an upper bound."""
        for e in self.doc.elements():
            if isinstance(e, (ModelLayer, SubjectBehavior, Transition)):
                self._check_number(e, StandardPass.hasPriorityNumber, unlimited_allowed=False)
            elif isinstance(e, Subject):
                self._check_number(e, StandardPass.hasMaximumSubjectInstanceRestriction, unlimited_allowed=True)
            elif isinstance(e, TransitionCondition):
                self._check_number(e, StandardPass.hasMultiSendLowerBound, unlimited_allowed=False)
                self._check_number(e, StandardPass.hasMultiSendUpperBound, unlimited_allowed=True)
                self._check_number(e, StandardPass.hasMultiReceiveLowerBound, unlimited_allowed=False)
                self._check_number(e, StandardPass.hasMultiReceiveUpperBound, unlimited_allowed=True)

    def _check_number(self, e: PassElement, property_iri: str, unlimited_allowed: bool) -> None:
        prop = URIRef(property_iri)
        if e._integer(prop) is not None or (unlimited_allowed and e._is_unlimited(prop)):
            return
        text = e._string(prop)
        if text is not None:
            value = f'"{text}"'
        else:  # no literal: a link, or nothing at all
            links = list(self.graph.objects(e.node, prop))
            if not links:
                return
            iri = min((str(o) for o in links if isinstance(o, URIRef)), key=_utf16, default=None)
            value = f"<{iri}>" if iri is not None else "a blank node"
        self.report(Check.STRUCTURE, "ignored-number", Severity.WARNING, e,
                    f"{_jena_local_name(property_iri)} is ignored: {value} is not a whole number in the digits 0-9 that"
                    " fits into 32 bits")

    # ---------------------------------------------------------------- CONTRADICTIONS

    def contradictions(self) -> None:
        for e in self.doc.elements():
            for a, b in _disjoint_pairs():
                if self.has_type(e.node, a) and self.has_type(e.node, b):
                    self.report(Check.CONTRADICTIONS, "disjoint-types", Severity.ERROR, e,
                                f"is both {_jena_local_name(str(a))} and {_jena_local_name(str(b))}, which the ontology"
                                " declares disjoint")

    # ---------------------------------------------------------------- LINK_TYPES

    def link_types(self) -> None:
        schema = _inference.schema()
        for s, p, target in sorted(self.raw):
            if not isinstance(target, URIRef) or p == RDF.type or _namespace(str(p)) not in _PASS_NAMESPACES:
                continue
            if p not in _object_properties():
                continue
            subject = self.doc.element(str(s)) if isinstance(s, URIRef) else None
            if subject is None:
                continue
            ranges = sorted(r for r in schema.objects(p, RDFS.range) if isinstance(r, URIRef))
            if (target, None, None) not in self.raw:
                # Ontology individuals (such as send types) are described in the ontology, not the model
                if (target, None, None) in schema:
                    continue
                # A dangling link to a core element is a broken model; to anything else (Visio's function
                # definitions, for example) it is usually a reference that was never filled in.
                core = any(self.kind_of(r) in _CORE_KINDS for r in ranges)
                self.report(Check.LINK_TYPES, "link-target-missing", Severity.WARNING if core else Severity.INFO,
                            subject, f"{_jena_local_name(str(p))} points to <{target}>, which is not described in this"
                                     " document")
                continue
            types = list(self.graph.objects(target, RDF.type))
            has_pass_type = any(_in_pass_namespace(t) for t in types)
            if has_pass_type and not any(_in_pass_namespace(t) and t in _defined_classes() for t in types):
                continue  # reported by unknown-class
            if not has_pass_type:
                self.report(Check.LINK_TYPES, "link-target-unknown-type", Severity.INFO, subject,
                            f"{_jena_local_name(str(p))} points to <{target}>, which has no Standard PASS or ALPS type")
                continue
            for r in ranges:
                expected = self.kind_of(r)
                if not self.has_type(target, expected):
                    self.report(Check.LINK_TYPES, "link-target-kind", Severity.WARNING, subject,
                                f"{_jena_local_name(str(p))} should point to a {_jena_local_name(str(expected))}, but points to"
                                f" {self.describe_iri(str(target))}")

    def kind_of(self, range_node: URIRef) -> URIRef:
        """The broad kind a range belongs to (see _KINDS), or the range itself."""
        for name in _KINDS:
            for ns in _PASS_NAMESPACES:
                kind = URIRef(ns + name)
                if kind in _defined_classes() and self.hierarchy.is_subclass_of(range_node, kind):
                    return kind
        return range_node

    # ---------------------------------------------------------------- BEHAVIOR

    def behavior(self) -> None:
        for s in self.doc.elements(State):
            if s.behavior is None:
                self.report(Check.BEHAVIOR, "state-without-behavior", Severity.ERROR, s,
                            "belongs to no subject behavior")
        for t in self.doc.elements(Transition):
            if t.behavior is None:
                self.report(Check.BEHAVIOR, "transition-without-behavior", Severity.ERROR, t,
                            "belongs to no subject behavior")
            source, target = t.source, t.target
            start = source.behavior if source else None
            end = target.behavior if target else None
            if start is not None and end is not None and start != end:
                self.report(Check.BEHAVIOR, "transition-crosses-behaviors", Severity.ERROR, t,
                            "connects states of two different behaviors")
        for b in self.doc.elements(SubjectBehavior):
            self.check_states(b)
        for s in self.doc.elements(Subject):
            behaviors = s.behaviors
            if s.kind is SubjectKind.FULLY_SPECIFIED and not behaviors:
                self.report(Check.BEHAVIOR, "subject-without-behavior", Severity.WARNING, s,
                            "is fully specified but has no behavior")
            base = sum(1 for b in behaviors if b.kind is BehaviorKind.BASE)
            if base > 1:
                self.report(Check.BEHAVIOR, "subject-base-behaviors", Severity.ERROR, s,
                            f"has {base} base behaviors; a subject has at most one")

    def check_states(self, b: SubjectBehavior) -> None:
        states = [s for s in b.states if not any(isinstance(c, State) for c in s.containers)]
        if states and not b.end_states and b.kind is not BehaviorKind.GUARD:
            self.report(Check.BEHAVIOR, "behavior-without-end-state", Severity.INFO, b, "has no end state")
        initial = b.initial_state
        if initial is None and states:
            self.report(Check.BEHAVIOR, "behavior-without-initial-state", Severity.ERROR, b,
                        "has states but no initial state")
        if initial is not None:
            reached = _reachable(initial)
            for s in states:
                if s not in reached:
                    self.report(Check.BEHAVIOR, "state-unreachable", Severity.WARNING, s,
                                "cannot be reached from the initial state of its behavior")
        for s in states:
            out = s.outgoing_transitions
            kind = s.kind
            if not out and not s.is_end_state and kind is not StateKind.RETURN_TO_ORIGIN:
                self.report(Check.BEHAVIOR, "state-dead-end", Severity.WARNING, s,
                            "has no outgoing transition and is not an end state")
            for t in out:
                k = t.kind
                if kind is StateKind.SEND and k not in _SEND_STATE_TRANSITIONS:
                    self.report(Check.BEHAVIOR, "send-state-transition", Severity.WARNING, t,
                                f"leaves a send state but is a {k.name} transition")
                if kind is StateKind.RECEIVE and k not in _RECEIVE_STATE_TRANSITIONS:
                    self.report(Check.BEHAVIOR, "receive-state-transition", Severity.WARNING, t,
                                f"leaves a receive state but is a {k.name} transition")

    # ---------------------------------------------------------------- INTERACTION

    def interaction(self) -> None:
        for m in self.doc.elements(ProcessModel):
            if not m.start_subjects and m.elements(Subject):
                # Info only: the PASS tools do not export start subjects so far
                self.report(Check.INTERACTION, "model-without-start-subject", Severity.INFO, m,
                            "has no start subject")
        transitions = self.doc.elements(Transition)
        sends = [t for t in transitions if t.kind is TransitionKind.SEND]
        receives = [t for t in transitions if t.kind is TransitionKind.RECEIVE]
        sent = {c for t in sends for c in _communications(t)}
        received = {c for t in receives for c in _communications(t)}

        for t in sends:
            c = _communication(t)
            if c and c.partner.behaviors and not _matched(t, received):
                self.report(Check.INTERACTION, "send-without-receive", Severity.WARNING, t,
                            f"sends {self.describe(c.message)} to {self.describe(c.partner)}, whose behaviors never"
                            f" receive it from {self.describe(c.subject)}")
        for t in receives:
            c = _communication(t)
            if c and c.partner.behaviors and not _matched(t, sent):
                self.report(Check.INTERACTION, "receive-without-send", Severity.WARNING, t,
                            f"receives {self.describe(c.message)} from {self.describe(c.partner)}, whose behaviors"
                            f" never send it to {self.describe(c.subject)}")
        for x in self.doc.elements(MessageExchange):
            sender, receiver, message = x.sender, x.receiver, x.message_type
            if sender is None or receiver is None or message is None:
                continue
            used = _Communication(sender, receiver, message) in sent \
                or _Communication(receiver, sender, message) in received
            if not used and (sender.behaviors or receiver.behaviors):
                self.report(Check.INTERACTION, "exchange-unused", Severity.INFO, x,
                            "no send or receive transition exchanges this message")
        for condition in self.doc.elements(TransitionCondition):
            self.check_condition_exchange(condition)

    def check_condition_exchange(self, condition: TransitionCondition) -> None:
        x = condition.message_exchange
        if x is None:
            return
        problems = []
        message, x_message = condition.message_type, x.message_type
        if message is not None and x_message is not None and message != x_message:
            problems.append(f"its message is {self.describe(message)}, the exchange's {self.describe(x_message)}")
        kind = condition.kind
        partner_in_exchange = x.receiver if kind is ConditionKind.SEND else (
            x.sender if kind is ConditionKind.RECEIVE else None)
        partner = condition.partner
        if partner is not None and partner_in_exchange is not None and not _same(partner, partner_in_exchange):
            problems.append(f"its partner is {self.describe(partner)}, the exchange's"
                            f" {self.describe(partner_in_exchange)}")
        if problems:
            self.report(Check.INTERACTION, "condition-exchange-mismatch", Severity.ERROR, condition,
                        f"disagrees with its message exchange {self.describe(x)}: {'; '.join(problems)}")


def _reachable(start: State) -> set[State]:
    seen: set[State] = set()
    todo = [start]
    while todo:
        s = todo.pop()
        if s in seen:
            continue
        seen.add(s)
        for t in s.outgoing_transitions:
            if t.target is not None:
                todo.append(t.target)
        todo += s.inner_states  # entering a state enters the states nested in it
    return seen


def _communication(t: Transition) -> _Communication | None:
    """Who communicates with whom about which message, seen from the transition's subject."""
    behavior = t.behavior
    subject = behavior.subject if behavior else None
    partner, message = t.partner, t.message_type
    if subject is None or partner is None or message is None:
        return None
    return _Communication(subject, partner, message)


def _communications(t: Transition) -> list[_Communication]:
    """The same for every subject that lists the behavior: an extension and the subject it extends may both do."""
    behavior, partner, message = t.behavior, t.partner, t.message_type
    if behavior is None or partner is None or message is None:
        return []
    return [_Communication(s, partner, message) for s in behavior._owners()]


def _matched(t: Transition, communications: set[_Communication]) -> bool:
    """Whether the partner of a transition has a transition for the same message with one of the transition's
    subjects."""
    return any(_matches(c.partner, c.subject, c.message, communications) for c in _communications(t))


def _matches(subject: Subject, partner: Subject, message: MessageSpecification,
             communications: set[_Communication]) -> bool:
    return any(c.message == message and _same(c.subject, subject) and _same(c.partner, partner)
               for c in communications)


def _same(a: Subject, b: Subject) -> bool:
    """The same subject, or one an interface subject stands for."""
    return a == b or a.referenced_subject == b or b.referenced_subject == a
