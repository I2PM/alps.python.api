"""Message exchanges (the Java module's Exchange)."""

from __future__ import annotations

from enum import Enum, auto
from typing import NamedTuple

from ..vocab import Alps, StandardPass
from ._names import quoted
from ._views import Element, MessageExchange, ProcessModel


class ExchangeType(Enum):
    STANDARD = auto()
    ABSTRACT = auto()
    FINALIZED = auto()


_ABSTRACT = (StandardPass.NS + "AbstractMessageExchange", StandardPass.NS + "AbstractMessageConnector",
             Alps.NS + "AbstractMessageConnector")
_FINALIZED = (StandardPass.NS + "FinalizedMessageExchange", StandardPass.NS + "FinalizedMessageConnector",
              Alps.NS + "FinalizedMessageConnector")


class Exchange(NamedTuple):
    """A message exchange. Sender, receiver and message may be None if the model leaves them out."""

    element: Element
    type: ExchangeType
    sender: Element | None
    receiver: Element | None
    message: Element | None

    @staticmethod
    def of(model: ProcessModel) -> list[Exchange]:
        result = []
        for e in model.all:
            kind = legacy_type(e)
            if kind is None:
                if not isinstance(e, MessageExchange):
                    continue
                kind = (ExchangeType.FINALIZED if e.has_type(Alps.FinalizedMessageExchange)
                        else ExchangeType.ABSTRACT if e.has_type(Alps.AbstractMessageExchange)
                        else ExchangeType.STANDARD)
            result.append(Exchange(e, kind, _first(e, StandardPass.hasSender), _first(e, StandardPass.hasReceiver),
                                   _first(e, StandardPass.hasMessageType)))
        return result

    @property
    def is_complete(self) -> bool:
        return self.sender is not None and self.receiver is not None

    def connects(self, one_iri: str, other_iri: str) -> bool:
        return (self.sender is not None and self.receiver is not None
                and (self.sender.iri, self.receiver.iri) in ((one_iri, other_iri), (other_iri, one_iri)))

    @property
    def message_name(self) -> str:
        return "a message" if self.message is None else quoted(self.message)


def legacy_type(e: Element) -> ExchangeType | None:
    """The type of an exchange as older Visio exports wrote it, with names the ontology does not have; else None."""
    for t in e.type_iris:
        if t in _ABSTRACT:
            return ExchangeType.ABSTRACT
        if t in _FINALIZED:
            return ExchangeType.FINALIZED
    return None


def _first(e: Element, property_iri: str) -> Element | None:
    return next(iter(e.related(property_iri)), None)
