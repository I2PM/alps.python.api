"""Which message counts as which (rules N1 and N2; the Java module's Messages): the same one, one that implements it, or
a sub-class of such a message. Sub-classes are stated on the message itself or on its payload definition."""

from __future__ import annotations

from enum import Enum, auto
from typing import TYPE_CHECKING

from ..vocab import Alps, StandardPass
from ._names import local, namespace, quoted
from ._views import Element, ProcessModel
from .results import Severity

if TYPE_CHECKING:
    from ._context import Context

_SUB_CLASS_OF = "http://www.w3.org/2000/01/rdf-schema#subClassOf"


class Match(Enum):
    YES = auto()
    NO = auto()
    UNKNOWN = auto()


class Messages:
    def __init__(self, context: Context):
        self._context = context
        # all models that can say what a message is derived from
        self._models: list[ProcessModel] = [context.x, context.y, *context.others]
        # payload IRI to the IRI of the message it describes
        self._payload_owner: dict[str, str] = {}
        for model in self._models:
            # also the stubs of messages of other models
            for m in model.document.message_specifications:
                for p in m.related(StandardPass.containsPayloadDescription):
                    self._payload_owner.setdefault(p.iri, m.iri)
        # the messages of each model with their payloads
        self._in_models = [{iri for m in model.message_specifications for iri in _with_payloads(m)}
                           for model in self._models]
        self._matches: dict[tuple[Element, Element], Match] = {}
        self._known_parents: dict[str, list[str]] = {}

    def match(self, in_y: Element | None, in_x: Element | None) -> Match:
        """Whether a message of Y counts as a message of X. A missing message of X allows every message."""
        if in_x is None:
            return Match.YES
        if in_y is None:
            return Match.NO
        known = self._matches.get((in_y, in_x))
        if known is None:
            known = self._matches[in_y, in_x] = self._find_match(in_y, in_x)
        return known

    def _find_match(self, in_y: Element, in_x: Element) -> Match:
        wanted = _with_payloads(in_x)
        unknown = False
        seen: set[str] = set()
        todo = list(_with_payloads(in_y))
        for iri in todo:  # grows meanwhile
            if iri in seen:
                continue
            seen.add(iri)
            if iri in wanted:
                return Match.YES
            todo += self._parents(iri)
            # a link to a specification that is not available says nothing about this one, but M5 reports it
            todo += (i for i in self._implemented(iri) if self._is_described(i))
            if not self._is_described(iri):
                unknown = True
        return Match.UNKNOWN if unknown else Match.NO

    def check_parents(self) -> None:
        """Rule N2: at most one parent message."""
        for spec, model in ((True, self._context.x), (False, self._context.y)):
            for m in model.message_specifications:
                # the relation between the messages leads; a payload that belongs to no known message adds nothing to it
                stated = bool(self._parents(m.iri))
                parents = dict.fromkeys(self._payload_owner.get(p, p) for iri in _with_payloads(m)
                                        for p in self._parents(iri)
                                        if not stated or iri == m.iri or p in self._payload_owner)
                parents.pop(m.iri, None)
                # a parent that another parent already has is only a repetition
                indirect = {a for p in parents for a in self._ancestors(p)}
                direct = [p for p in parents if p not in indirect or p in self._ancestors(p)]
                if len(direct) > 1:
                    self._context.add("N2", Severity.SPECIFICATION_ERROR if spec else Severity.ERROR,
                                      m if spec else None, None if spec else m,
                                      f"Message {quoted(m)} has several parent messages:"
                                      f" {', '.join(local(p) for p in direct)}.")

    def _implemented(self, iri: str) -> list[str]:
        elements = (model.document.element(iri) for model in self._models)
        return list(dict.fromkeys(i for e in elements if e is not None for i in e.implemented))

    def _ancestors(self, message: str) -> set[str]:
        result: set[str] = set()
        todo = [message]
        while todo:
            iri = todo.pop()
            for own in (iri, *(payload for payload, owner in self._payload_owner.items() if owner == iri)):
                for p in self._parents(own):
                    parent = self._payload_owner.get(p, p)
                    if parent not in result:
                        result.add(parent)
                        todo.append(parent)
        return result

    def _parents(self, iri: str) -> list[str]:
        """The direct parent classes in either model, without the classes of the ontologies and class expressions."""
        known = self._known_parents.get(iri)
        if known is None:
            elements = (model.document.element(iri) for model in self._models)
            known = self._known_parents[iri] = list(dict.fromkeys(
                p.iri for e in elements if e is not None for p in e.related(_SUB_CLASS_OF)
                if p.iri != iri and not p.iri.startswith((StandardPass.NS, Alps.NS, "http://www.w3.org/"))))
        return known

    def _is_described(self, iri: str) -> bool:
        """Whether one of the models describes a message, so that all its parents are known. An element of another
        namespace that no model contains is only a stub, the way Visio writes messages of other models."""
        return any(model.document.element(iri) is not None
                   and (namespace(iri) == namespace(model.iri) or iri in messages)
                   for model, messages in zip(self._models, self._in_models))


def _with_payloads(message: Element) -> list[str]:
    """The IRIs of a message and its payload definitions."""
    return [message.iri, *(p.iri for p in message.related(StandardPass.containsPayloadDescription)
                           if p.iri != message.iri)]
