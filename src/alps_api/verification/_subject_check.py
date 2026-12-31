"""The subject level (the Java module's SubjectCheck): which subject implements which, and the messages between them
(rules M2, M6, S1 to S10)."""

from __future__ import annotations

from collections.abc import Collection, Iterable, Mapping
from typing import NamedTuple

from ..elements import BehaviorKind, StateKind, SubjectKind
from ..vocab import Alps, StandardPass
from . import _additional_guards
from ._behavior_check import BehaviorCheck
from ._context import Context
from ._exchange import Exchange, ExchangeType
from ._groups import Groups, expand
from ._guard import GuardStatus, all_guards_of, guards_of, status
from ._messages import Match
from ._names import joined, quoted
from ._views import Element, ModelLayer, ProcessModel, State, Subject, SubjectBehavior
from .results import Mode, Severity


class _Pair(NamedTuple):
    """A communication channel or restriction between two subjects."""

    element: Element
    one: str
    other: str

    def connects(self, a: str, b: str) -> bool:
        return (a, b) in ((self.one, self.other), (self.other, self.one))


_RULES = {ExchangeType.STANDARD: "S2", ExchangeType.ABSTRACT: "S3", ExchangeType.FINALIZED: "S4"}


class SubjectCheck:
    _groups: Groups
    _x_exchanges: list[Exchange]
    _y_exchanges: list[Exchange]
    _restrictions: list[_Pair]
    _channels: list[_Pair]

    def __init__(self, context: Context):
        self._context = context
        self._x_subjects: dict[str, Subject] = {}
        self._y_subjects: list[Subject] = []
        # IRI of a subject of X to the subjects of Y that implement it
        self._implementers: dict[str, list[Subject]] = {}
        # IRI of a subject of Y to the subjects of X it implements
        self._implemented: dict[str, list[Subject]] = {}
        # IRIs of the subjects of X that several subjects of Y share (rule S10)
        self._split: set[str] = set()

    def run(self) -> None:
        context = self._context
        context.check_support(context.x)
        context.check_support(context.y)
        context.check_links()
        context.check_calls()
        context.check_provided_links()
        self._check_priorities(context.x, True)
        self._check_priorities(context.y, False)
        self._check_deactivated(context.x, True)
        self._check_deactivated(context.y, False)
        context.messages.check_parents()
        self._x_subjects = {s.iri: s for s in _subjects(context.x) if self._is_supported(s, True)}
        self._y_subjects = [s for s in _subjects(context.y) if self._is_supported(s, False)]
        self._implementers = {iri: [] for iri in self._x_subjects}
        for y in self._y_subjects:
            targets = [self._x_subjects[iri] for iri in y.implemented if iri in self._x_subjects]
            self._implemented[y.iri] = targets
            for x in targets:
                self._implementers[x.iri].append(y)
        self._x_exchanges = self._complete(Exchange.of(context.x), True)
        self._y_exchanges = expand(self._complete(Exchange.of(context.y), False))
        self._split = {x.iri for x in self._x_subjects.values() if self._is_split(x)}
        self._groups = Groups(self._x_subjects.values(), self._y_subjects, self._implementers, self._implemented,
                              self._split)
        self._restrictions = self._pairs(Alps.CommunicationRestriction)
        self._channels = self._pairs(Alps.CommunicationChannel)

        self._check_specification()
        if not any(self._implementers.values()):
            if not context.x.subjects:
                context.not_supported(True, context.x, f"The specification {quoted(context.x)} has no subjects.")
            elif self._x_subjects:
                context.error("M1", context.x, context.y, f"No subject of {quoted(context.y)} implements a subject of"
                                                          f" {quoted(context.x)}.")
            return
        for x in self._x_subjects.values():
            self._check_subject(x)
        for y in self._y_subjects:
            self._check_merging(y)
        for e in self._x_exchanges:
            self._check_required(e)
        self._check_additional_messages()
        self._check_restrictions()
        self._check_channels()
        self._check_behaviors()

    def _is_supported(self, s: Subject, spec: bool) -> bool:
        context = self._context
        if s.is_provider:
            guard = not s.behaviors or any(b.is_guard for b in s.behaviors)
            if guard and (s.extended_subject is None or s.extended_subject.is_provider):
                context.not_supported(spec, s, f"The guard extension {quoted(s)}"
                                      + (" extends no available subject." if s.extended_subject is None
                                         else " extends another extension, which is not supported yet."))
            return False  # what counts is who calls the macro or is guarded
        if s.kind is SubjectKind.EXTENSION:
            return False  # could not be combined with its subject, which is reported (E1)
        if s.has_type(Alps.SystemInterfaceSubject):
            m = next((m for m in s.members if m.kind is not SubjectKind.INTERFACE), None)
            if m is not None:
                context.add("S9", Severity.SPECIFICATION_ERROR if spec else Severity.ERROR, s if spec else None,
                            None if spec else s, f"The system interface {quoted(s)} contains {quoted(m)}, which is not"
                                                 " an interface subject. Only a subject group may contain it.")
        return True

    def _complete(self, exchanges: list[Exchange], spec: bool) -> list[Exchange]:
        for e in exchanges:
            if not e.is_complete:
                self._context.not_supported(spec, e.element, f"The message exchange {quoted(e.element)} has no sender"
                                                             " or no receiver.")
        return [Exchange(e.element, e.type, _owner(e.sender), _owner(e.receiver), e.message)
                for e in exchanges if e.sender is not None and e.receiver is not None]

    def _pairs(self, type_iri: str) -> list[_Pair]:
        result = []
        for e in self._context.x.all:
            if not e.has_type(type_iri):
                continue
            ends = list(dict.fromkeys(s.iri for p in (StandardPass.hasCorrespondent, StandardPass.hasSender,
                                                      StandardPass.hasReceiver) for s in e.related(p)))
            if len(ends) == 2:
                result.append(_Pair(e, ends[0], ends[1]))
            else:
                self._context.not_supported(True, e, f"{quoted(e)} does not connect exactly two subjects.")
        return result

    def _check_specification(self) -> None:
        for r in self._restrictions:
            channel = any(c.connects(r.one, r.other) for c in self._channels)
            if channel or any(e.connects(r.one, r.other) for e in expand(self._x_exchanges)):
                self._context.add("S6", Severity.SPECIFICATION_ERROR, r.element, None,
                                  f"The communication restriction {quoted(r.element)} forbids what a"
                                  f" {'communication channel' if channel else 'message exchange'} between the same"
                                  " subjects describes.")

    # ---------------------------------------------------------------- subjects

    def _is_split(self, x: Subject) -> bool:
        """Whether several subjects of Y share a subject of X (rule S10). An interface subject may always be shared. An
        abstract one with a behavior is shared if its implementers do not all implement the same states of it; otherwise
        each of them is a complete implementation of its own."""
        if x.kind is SubjectKind.INTERFACE:
            return True
        ys = self._implementers[x.iri]
        if x.is_abstract and any(y.content for y in ys):
            return True
        if not x.is_abstract or len(ys) < 2:
            return False
        states = frozenset(s.iri for s in _main_states(x))
        if not states:
            return True
        parts = {states.intersection(iri for s in _main_states(y) for iri in s.implemented)
                 for y in ys if _is_described(y)}
        others_elsewhere = any(not _is_described(y) for y in ys)
        return len(parts) > 1 or len(parts) == 1 and others_elsewhere and states not in parts

    def _check_splitting(self, x: Subject, group: Subject) -> None:
        """Rule S10: a normal subject must not be split up over the subjects of a group."""
        inside = sum(not s.is_group for s in group.content)
        if x.kind is SubjectKind.INTERFACE or x.is_abstract or inside < 2:
            return
        self._context.error("S10", x, group, f"The group {quoted(group)} with {inside} subjects implements {quoted(x)}."
                                             " Only interface and abstract subjects may be split up.")

    def _described(self, x: Element) -> list[Subject]:
        return [y for y in self._groups.implementers(x) if _is_described(y)]

    def _check_subject(self, x: Subject) -> None:
        context = self._context
        ys = self._implementers[x.iri]
        if not self._groups.implementers(x):
            needed = next((e for e in self._x_exchanges if e.sender.iri == x.iri and self._described(e.receiver)
                           or e.receiver.iri == x.iri and self._described(e.sender)), None)
            if needed is not None:
                context.error("M6", x, None, f"No subject implements {quoted(x)}, although it exchanges"
                                             f" {needed.message_name} with a subject whose behavior is described.")
            elif not x.content:
                context.add("M6", Severity.NOTE, x, None, f"The subject {quoted(x)} is not covered.")
            return
        if x.is_group:
            if x.is_finalized and x.content:
                self._check_content(x, ys)
            return
        for y in ys:
            if y.is_group:
                self._check_splitting(x, y)
                continue
            described = _is_described(y)
            if x.kind is SubjectKind.FULLY_SPECIFIED and not x.is_abstract and described and y.is_abstract:
                context.error("S1", x, y, f"The abstract subject {quoted(y)} cannot implement the fully specified"
                                          f" subject {quoted(x)}.")
            if _is_single(x) and _is_multi(y):
                context.error("S1", x, y, f"{quoted(y)} may have several instances, but {quoted(x)} is a single"
                                          " subject.")
            if _is_multi(x) and not _is_multi(y) and not any(_is_single(s) for s in self._implemented[y.iri]):
                context.error("S1", x, y, f"{quoted(y)} is not a multi-subject, but {quoted(x)} is one.")
            if (_is_multi(x) and _is_multi(y) and x.maximum_instances is not None
                    and (y.maximum_instances is None or y.maximum_instances > x.maximum_instances)):
                context.add("S1", Severity.WARNING, x, y, f"{quoted(y)} may have more instances than {quoted(x)} (at"
                                                          f" most {x.maximum_instances}).")
            if x.is_start_subject and described:
                # if the subject is split up, one part that can start is enough
                another_starts = x.iri in self._split and any(_begins_with_receive(o) is None for o in ys)
                receive = _begins_with_receive(y)
                if not another_starts and receive is not None:
                    context.error("S1", x, y, f"The start subject {quoted(y)} begins with the receive state"
                                              f" {quoted(receive)}.")

    def _check_content(self, x: Subject, ys: list[Subject]) -> None:
        """Rule S9: a finalized group gets no additional subjects."""
        inside = dict.fromkeys(ys)
        for y in ys:
            inside.update(dict.fromkeys(y.content))
        for y in inside:
            if y.is_group or any(s in x.content for s in self._implemented.get(y.iri, ())):
                continue
            self._context.error("S9", x, y, f"The group {quoted(x)} is finalized, but {quoted(y)} is an additional"
                                            " subject in it.")

    def _check_merging(self, y: Subject) -> None:
        context = self._context
        implemented = self._implemented[y.iri]
        # a group together with a subject in it is no merging
        xs = [x for x in implemented if not any(s in implemented for s in x.content)]
        if len(xs) < 2:
            return
        start = f"{quoted(y)} implements several subjects, but "
        for x in xs:
            if x.is_finalized:
                context.error("S5", x, y, f"{start}{quoted(x)} is finalized.")
            elif not x.is_abstract and x.kind is not SubjectKind.INTERFACE:
                context.error("S7", x, y, f"{start}{quoted(x)} is neither abstract nor an interface subject.")
        for i, a in enumerate(xs):
            for b in xs[i + 1:]:
                both = f"{quoted(a)} and {quoted(b)}"
                for e in self._x_exchanges:
                    if e.type is not ExchangeType.ABSTRACT and e.connects(a.iri, b.iri):
                        context.error("S7", e.element, y, f"{start}the exchange of {e.message_name} between {both} is"
                                                          " not abstract, so they must stay separate.")
                for r in self._restrictions:
                    if (self._is_in(a, r.one) and self._is_in(b, r.other)
                            or self._is_in(b, r.one) and self._is_in(a, r.other)):
                        context.error("S7", r.element, y, f"{start}a communication restriction keeps {both} apart.")

    def _is_in(self, x: Subject, iri: str) -> bool:
        """Whether a subject of X is the given one or inside it."""
        return x.iri == iri or iri in self._x_subjects and x in self._x_subjects[iri].content

    # ---------------------------------------------------------------- messages

    def _check_required(self, x: Exchange) -> None:
        """Rules S2 to S4: the exchange must exist, for every described subject that takes part in it."""
        senders = self._groups.implementers(x.sender)
        receivers = self._groups.implementers(x.receiver)
        if not senders or not receivers:
            return  # reported with the subject
        if not any(map(_is_described, senders)) and not any(map(_is_described, receivers)):
            if not any(self._matches(e, x, senders, receivers) is Match.YES for e in self._y_exchanges):
                self._context.add("M6", Severity.NOTE, x.element, None, f"The exchange of {x.message_name} from"
                                                                        f" {quoted(x.sender)} to {quoted(x.receiver)}"
                                                                        " is not covered.")
            return
        for unit in self._groups.units(x.sender):
            self._check_required_of(x, unit, True, senders, receivers)
        for unit in self._groups.units(x.receiver):
            self._check_required_of(x, unit, False, senders, receivers)

    def _check_required_of(self, x: Exchange, unit: Collection[Subject], sends: bool, senders: Collection[Subject],
                           receivers: Collection[Subject]) -> None:
        """One of the subjects in ``unit`` must take part in the exchange."""
        described = [y for y in unit if _is_described(y)]
        if not described:
            return
        # Merged: nothing to send if the exchange is abstract; otherwise _check_merging reports it. With a group on the
        # other side, the rest of the group still has to take part.
        for y in unit:
            if y in (receivers if sends else senders) and (
                    x.type is ExchangeType.ABSTRACT or _contains(self._implemented.get(y.iri, ()), x.sender)
                    and _contains(self._implemented.get(y.iri, ()), x.receiver)):
                return
        best = Match.NO
        for e in self._y_exchanges:
            if not _contains(unit, e.sender if sends else e.receiver):
                continue
            m = self._matches(e, x, senders, receivers)
            if m is Match.YES or best is Match.NO:
                best = m
        if best is Match.YES:
            return
        who = (f"{quoted(described[0])} does not " if len(described) == 1 else f"None of {joined(described)} can ")
        what = (f"send {x.message_name} to the subject that implements {quoted(x.receiver)}." if sends
                else f"receive {x.message_name} from the subject that implements {quoted(x.sender)}.")
        self._missing(_RULES[x.type], x.element, described[0], who + what, best)

    def _missing(self, rule: str, x: Element, y: Element, message: str, match: Match) -> None:
        """Reports a missing message; in open world mode not as an error if a message with an unknown parent may be
        it."""
        if match is Match.UNKNOWN and self._context.mode is Mode.OPEN_WORLD:
            self._context.add(rule, Severity.NOT_CHECKED, x, y, f"{message} A message whose parent is in neither model"
                                                                " may stand for it.")
        else:
            self._context.error(rule, x, y, message)

    def _matches(self, y: Exchange, x: Exchange, senders: Collection[Subject], receivers: Collection[Subject]) -> Match:
        if not _contains(senders, y.sender) or not _contains(receivers, y.receiver):
            return Match.NO
        return self._context.messages.match(y.message, x.message)

    def _check_additional_messages(self) -> None:
        """Rules S4 and S5: no additional messages for finalized exchanges and finalized subjects."""
        for y in self._y_exchanges:
            senders = self._groups.covered(y.sender)
            receivers = self._groups.covered(y.receiver)
            closed = next((x for x in self._x_exchanges if x.type is ExchangeType.FINALIZED
                           and _contains(senders, x.sender) and _contains(receivers, x.receiver)), None)
            finalized = next((s for s in (*senders, *receivers) if s.is_finalized and not s.content
                              and not (s in senders and s in receivers)), None)
            if closed is None and finalized is None:
                continue
            best = Match.NO
            for x in self._x_exchanges:
                if not _contains(senders, x.sender) or not _contains(receivers, x.receiver):
                    continue
                m = self._context.messages.match(y.message, x.message)
                if m is Match.YES or best is Match.NO:
                    best = m
            if best is Match.YES:
                continue
            start = (f"The message {y.message_name} from {quoted(y.sender)} to {quoted(y.receiver)} is additional, but"
                     " ")
            if closed is not None:
                self._missing("S4", closed.element, y.element, f"{start}the exchange {quoted(closed.element)} is"
                                                               " finalized.", best)
            else:
                assert finalized is not None
                self._missing("S5", finalized, y.element, f"{start}{quoted(finalized)} is finalized.", best)

    def _check_restrictions(self) -> None:
        for r in self._restrictions:
            for e in self._y_exchanges:
                if self._implements_both(e, r):
                    self._context.error("S6", r.element, e.element, "A communication restriction forbids the message"
                                                                    f" {e.message_name} from {quoted(e.sender)} to"
                                                                    f" {quoted(e.receiver)}.")

    def _check_channels(self) -> None:
        for c in self._channels:
            if c.one not in self._x_subjects or c.other not in self._x_subjects:
                continue
            ones = self._groups.implementers(self._x_subjects[c.one])
            others = self._groups.implementers(self._x_subjects[c.other])
            if not ones or not others or any(s in others for s in ones):
                continue
            if not any(self._implements_both(e, c) for e in self._y_exchanges):
                self._context.add("S8", Severity.NOTE, c.element, None, f"The communication channel {quoted(c.element)}"
                                                                        " is not used.")

    def _implements_both(self, e: Exchange, p: _Pair) -> bool:
        receivers = self._groups.covered(e.receiver)
        return any(p.connects(a.iri, b.iri) for a in self._groups.covered(e.sender) for b in receivers)

    # ---------------------------------------------------------------- behaviors

    def _check_behaviors(self) -> None:
        context = self._context
        partners = self._groups.partners(self._x_subjects.values())
        exchanges = expand(self._x_exchanges)
        for y in self._y_subjects:
            owned = {b.iri for x in self._groups.covered(y) for b in x.behaviors}
            for b in y.behaviors:
                if not b.is_provided:
                    self._check_state_links(b, owned)
        called: set[SubjectBehavior] = set()
        for x in self._x_subjects.values():
            called |= _with_macros(x.behaviors)
            called |= _with_macros(all_guards_of(x, context.x))
        for b in context.x.elements(SubjectBehavior):
            if b.kind is BehaviorKind.MACRO and b not in called:
                context.add("B18", Severity.NOTE, b, None, f"The macro {quoted(b)} is never called, so nothing follows"
                                                           " from it.")
        _additional_guards.check_places(context, self._x_subjects.keys(),
                                        {s.main_behavior for s in self._x_subjects.values()
                                         if s.main_behavior is not None})
        for x in self._x_subjects.values():
            for b in x.behaviors:
                self._report_other(b, x, True)
            for y in self._implementers[x.iri]:
                self._check_behavior(x, y, partners, exchanges)

    def _check_behavior(self, x: Subject, y: Subject, partners: Mapping[str, list[Subject]],
                        exchanges: list[Exchange]) -> None:
        context = self._context
        xb = x.main_behavior
        if xb is None or not xb.all_states:
            _additional_guards.check_without_behavior(context, x, y)
            for inner in y.content:
                _additional_guards.check_without_behavior(context, x, inner)
            if guards_of(x, context.x):
                context.not_supported(True, x, f"{quoted(x)} has a guard, but no behavior that it could guard.")
            return
        if x.iri in self._split and (len(self._implementers[x.iri]) > 1 or y.content):
            if y is self._implementers[x.iri][0]:
                self._check_together(x, xb, partners, exchanges)
            return
        if y.content:
            if len(y.content) < 2:
                context.not_supported(False, y, f"The behavior of {quoted(x)} was not compared, because the group"
                                                f" {quoted(y)} implements it, not the subject inside.")
            return  # otherwise reported by _check_splitting
        if not _is_described(y):
            context.add("M6", Severity.NOTE, x, y, f"The behavior of {quoted(x)} is not covered, because {quoted(y)} is"
                                                   " an interface subject.")
            return
        for b in y.behaviors:
            self._report_other(b, y, False)
        yb = y.main_behavior
        if yb is None or not yb.all_states:
            context.error("M2", x, y, f"{quoted(y)} has no behavior, but {quoted(x)} has one.")
            return
        BehaviorCheck(context, partners, exchanges, x, [y], xb, [yb]).run()

    def _check_together(self, x: Subject, xb: SubjectBehavior, partners: Mapping[str, list[Subject]],
                        exchanges: list[Exchange]) -> None:
        """Rule S11: several subjects of Y share the behavior of an abstract subject."""
        context = self._context
        parts = [y for y in self._groups.implementers(x) if not y.content]
        who = joined(parts)
        if len(parts) > 1 and guards_of(x, context.x):
            context.error("S10", x, parts[0], f"{quoted(x)} has a guard, so it must not be split up over {who}.")
            return
        if not any(map(_is_described, parts)):
            context.add("M6", Severity.NOTE, x, parts[0], f"The behavior of {quoted(x)} is not covered, because {who}"
                                                          " are interface subjects.")
            return
        behaviors = []
        for y in parts:
            for b in y.behaviors:
                self._report_other(b, y, False)
            yb = y.main_behavior
            if not _is_described(y) or yb is None or not yb.all_states:
                context.not_supported(False, y, f"The behavior of {quoted(x)} is split up over {who}, but {quoted(y)}"
                                                " has no behavior here. So it was not checked.")
                return
            behaviors.append(yb)
        BehaviorCheck(context, partners, exchanges, x, parts, xb, behaviors).run_together(self._y_exchanges)

    def _check_state_links(self, behavior: SubjectBehavior, owned: Collection[str]) -> None:
        """A state may only implement states of the subjects its own subject implements."""
        for s in behavior.all_states:
            for iri in s.implemented:
                target = self._context.in_x(iri)
                if not isinstance(target, State):
                    continue
                home = target.behavior
                if home is not None and not home.is_provided and home.iri not in owned:
                    self._context.error("M5", target, s, f"The state {quoted(s)} implements {quoted(target)}, but its"
                                                         " subject does not implement the subject that one belongs to.")

    def _report_other(self, b: SubjectBehavior, s: Subject, spec: bool) -> None:
        if b.kind is BehaviorKind.EXTENSION:
            self._context.not_supported(spec, b, f"The extension behavior {quoted(b)} of {quoted(s)} is not supported"
                                                 " yet.")

    def _check_deactivated(self, model: ProcessModel, spec: bool) -> None:
        """Rule B27: reports guards that never become active because of their priority."""
        for s in model.subjects:
            if s.extended_subject is not None:
                continue
            for b in all_guards_of(s, model):
                state = status(b, s, model)
                if state is GuardStatus.DEACTIVATED:
                    self._context.add("B27", Severity.WARNING, b if spec else None, None if spec else b,
                                      f"The guard {quoted(b)} is deactivated, because its layer has a lower priority (a"
                                      f" greater number) than the normal behavior of {quoted(s)}."
                                      f" {'So nothing follows from it.' if spec else 'So it was ignored.'}")
                elif state is GuardStatus.UNCLEAR:
                    self._context.not_supported(spec, b, f"Whether the guard {quoted(b)} can interrupt the normal"
                                                         f" behavior of {quoted(s)} everywhere is not clear, because"
                                                         " its layer does not have a higher priority than all layers of"
                                                         " that behavior.")

    def _check_priorities(self, model: ProcessModel, spec: bool) -> None:
        """Two layers with the same priority: which one comes first is not clear (B24)."""
        layers: dict[int, list[ModelLayer]] = {}
        for layer in model.layers:
            if layer.priority is not None:
                layers.setdefault(layer.priority, []).append(layer)
        for priority, same in sorted(layers.items(), key=lambda e: e[0]):
            if len(same) > 1:
                self._context.add("B24", Severity.WARNING, same[0] if spec else None, None if spec else same[0],
                                  f"The layers {joined(same)} have the same priority number {priority}. Every layer of a"
                                  " model should have its own.")


def _subjects(model: ProcessModel) -> dict[Subject, None]:
    """The subjects of a model, also those that are only listed in a group."""
    result = dict.fromkeys(model.subjects)
    for s in model.subjects:
        result.update(dict.fromkeys(s.content))
    return result


def _owner(e: Element) -> Element:
    """The subject an exchange belongs to: for a macro or guard extension the one it extends."""
    if isinstance(e, Subject) and e.is_provider and e.extended_subject is not None:
        return e.extended_subject
    return e


def _main_states(s: Subject) -> tuple[State, ...]:
    return () if s.main_behavior is None else s.main_behavior.all_states


def _is_described(y: Subject) -> bool:
    """Whether Y describes what this subject does; an interface subject says it does not (M6)."""
    return y.kind is not SubjectKind.INTERFACE and not y.is_group


def _is_multi(s: Subject) -> bool:
    return s.is_multi_subject or (s.maximum_instances or 0) > 1


def _is_single(s: Subject) -> bool:
    return not _is_multi(s) and (s.has_type(StandardPass.SingleSubject) or s.maximum_instances == 1)


def _begins_with_receive(y: Subject) -> State | None:
    first = None if y.main_behavior is None else y.main_behavior.initial_state
    return first if first is not None and first.kind is StateKind.RECEIVE else None


def _contains(subjects: Iterable[Subject], e: Element) -> bool:
    return any(s.iri == e.iri for s in subjects)


def _with_macros(behaviors: Iterable[SubjectBehavior]) -> set[SubjectBehavior]:
    """The behaviors and all macros they call, directly or through other macros."""
    result: set[SubjectBehavior] = set()
    # a macro counts only if it is called
    todo = [b for b in behaviors if b.kind is not BehaviorKind.MACRO]
    while todo:
        b = todo.pop()
        if b not in result:
            result.add(b)
            todo += (s.macro_behavior for s in b.all_states if s.macro_behavior is not None)
    return result
