"""Who stands for whom, including subject groups and system interfaces (rule S9; the Java module's Groups). A message
of a group counts for every subject in it."""

from __future__ import annotations

from collections.abc import Collection, Iterable

from ._exchange import Exchange
from ._views import Element, Subject


class Groups:
    def __init__(self, x_subjects: Iterable[Subject], y_subjects: Iterable[Subject],
                 implementers: dict[str, list[Subject]], implemented: dict[str, list[Subject]],
                 split: Collection[str]):
        # IRI of a subject of X to the subjects of Y that have a link to it
        self._implementers = implementers
        # IRI of a subject of Y to the subjects of X it has a link to
        self._implemented = implemented
        # IRIs of the subjects of X that several subjects of Y share, so that each does only a part (rule S10)
        self._split = split
        self._x_groups = _groups_of(x_subjects)
        self._y_groups = _groups_of(y_subjects)

    def units(self, x: Element) -> list[dict[Subject, None]]:
        """The subjects of Y that have to do what a subject of X does. In each of the sets one subject is enough:
        every implementer of a normal subject is a set of its own. All that stand for a group or share a subject are
        one set."""
        result = [dict.fromkeys((y, *y.content)) for y in self._implementers.get(x.iri, ())]
        if not x.is_group and x.iri not in self._split:
            return result
        everyone: dict[Subject, None] = {}
        for unit in result:
            everyone.update(unit)
        for s in x.content:
            if not s.is_group:
                for unit in self.units(s):
                    everyone.update(unit)
            else:
                for y in self._implementers.get(s.iri, ()):
                    everyone.update(dict.fromkeys((y, *y.content)))
        return [everyone] if everyone else []

    def implementers(self, x: Element) -> dict[Subject, None]:
        """All subjects of Y that stand for a subject or group of X."""
        result: dict[Subject, None] = {}
        for unit in self.units(x):
            result.update(unit)
        return result

    def partners(self, x_subjects: Iterable[Subject]) -> dict[str, list[Subject]]:
        """For every subject of X the subjects and groups of Y that may be the partner of a message in its place."""
        result = {}
        for x in x_subjects:
            everyone = self.implementers(x)
            for y in list(everyone):
                everyone.update(self._y_groups.get(y.iri, {}))
            result[x.iri] = list(everyone)
        return result

    def covered(self, y: Element) -> list[Subject]:
        """What a subject of Y stands for in X: by its links, by those of the groups it is in, and the groups around
        that."""
        result = dict.fromkeys(self._implemented.get(y.iri, ()))
        for g in self._y_groups.get(y.iri, ()):
            result.update(dict.fromkeys(self._implemented.get(g.iri, ())))
        for x in list(result):
            result.update(self._x_groups.get(x.iri, {}))
        return list(result)


def _groups_of(subjects: Iterable[Subject]) -> dict[str, dict[Subject, None]]:
    """IRI of a subject to the groups it is in."""
    result: dict[str, dict[Subject, None]] = {}
    for g in subjects:
        for s in g.content:
            result.setdefault(s.iri, {})[g] = None
    return result


def expand(exchanges: Iterable[Exchange]) -> list[Exchange]:
    """The exchanges with one for every subject that is or is in the sender or receiver."""
    result = []
    for e in exchanges:
        for sender in dict.fromkeys((e.sender, *e.sender.content)):
            for receiver in dict.fromkeys((e.receiver, *e.receiver.content)):
                if sender is not receiver or e.sender is e.receiver:
                    result.append(Exchange(e.element, e.type, sender, receiver, e.message))
    return result
