"""Checks whether a PASS model keeps the rules of the abstract model (specification) it implements (the Java module's
ModelVerifier). The rules have names such as ``B5``; every finding names its rule.

What implements what is taken only from ``abstract-pass-ont:implements``, messages from ``rdfs:subClassOf``. The models
may come from several documents or from the same one. None is changed.
"""

from __future__ import annotations

from collections.abc import Collection, Iterable, Sequence

from .. import elements as api
from ..document import PassDocument
from . import _extensions, _names
from ._context import Context
from ._extensions import Combined, is_named
from ._subject_check import SubjectCheck
from ._views import Document, ProcessModel
from .results import FindingElement, Mode, VerificationReport


def verify(specification: api.ProcessModel, implementation: api.ProcessModel, mode: Mode = Mode.OPEN_WORLD,
           without_layers: Collection[str] = ()) -> VerificationReport:
    """Checks a model against its specification.

    Normally all extension layers of a model apply together. ``without_layers`` leaves some out, for variants that are
    never used at the same time: the IRI, ID or label of each, in either model. Raises ValueError if neither model has
    such a layer.
    """
    return verify_all([specification], implementation, mode, without_layers)[0]


def verify_all(specifications: Sequence[api.ProcessModel], implementation: api.ProcessModel,
               mode: Mode = Mode.OPEN_WORLD, without_layers: Collection[str] = ()) -> list[VerificationReport]:
    """Checks a model against several specifications, which may implement each other (rule C1). Links count through the
    models between: if I implements C, and C implements B, then I is checked against B as well.

    Returns the reports of the implementing model, one per specification in the given order, and then those of every
    specification that implements another one of them. Raises ValueError if there is no specification, if a model is
    given twice, or if no model has one of the layers to leave out.
    """
    if isinstance(without_layers, str):
        raise TypeError("without_layers is a collection of names, not one name")
    models = [*specifications, implementation]
    for i, model in enumerate(models):
        if model in models[:i]:
            raise ValueError(f"The same model is given twice: {model.iri}")
    if not specifications:
        raise ValueError("No specification is given")
    # one reader for each document, however many of the models it holds
    readers: dict[int, Document] = {}
    for model in models:
        if id(model.document) not in readers:
            readers[id(model.document)] = Document(model.document)
    given: list[ProcessModel] = [readers[id(m.document)].view(m) for m in models]
    for name in without_layers:
        if not any(is_named(layer, (name,)) for m in given for layer in m.layers):
            raise ValueError(f"No such layer: {name}")

    documents: dict[Document, list[ProcessModel]] = {}
    for m in given:
        documents.setdefault(m.document, []).append(m)
    combined = {d: _extensions.combine(d, own, without_layers, {}) for d, own in documents.items()}
    # Links may lead to elements that extensions of a model in another document have replaced.
    renamed: dict[Document, Combined] = dict(combined)
    for d, own in documents.items():
        names = {old: new for other, result in combined.items() if other is not d
                 for old, new in result.names.items()}
        if names:
            renamed[d] = _extensions.combine(d, own, without_layers, names)
    iris = {m.iri for m in specifications}
    ready = {d: _extensions.with_open_targets(result.document, documents[d], iris) for d, result in renamed.items()}
    current = _current(given, ready)
    if len(specifications) > 1:
        links = _links_through_others(current)
        if links:
            for d, copy in ready.items():
                additional = {iri: targets for iri, targets in links.items() if copy.element(iri) is not None}
                if additional:
                    ready[d] = _extensions.with_links(copy, additional)
            current = _current(given, ready)
    remarks = []
    for m in given:
        elements = {e.iri for e in m.all}
        remarks.append([r for r in renamed[m.document].remarks if r.element.iri in elements])

    reports = []
    last = len(given) - 1
    for y in range(last, -1, -1):
        for x in range(last):
            if x == y or y != last and not _implements_part_of(current[y], current[x]):
                continue
            others = [m for m in current[:last] if m is not current[x] and m is not current[y]]
            context = Context(current[x], current[y], mode, others)
            for r in remarks[x]:
                context.add_remark(r, True)
            for r in remarks[y]:
                context.add_remark(r, False)
            context.check_own_specifications()
            SubjectCheck(context).run()
            reports.append(VerificationReport(FindingElement(given[x].name, given[x].iri),
                                              FindingElement(given[y].name, given[y].iri), mode,
                                              tuple(context.findings)))
    return reports


def _current(given: Iterable[ProcessModel], ready: dict[Document, Document]) -> list[ProcessModel]:
    return [_extensions.same(ready[m.document], [m])[0] for m in given]


def _implements_part_of(y: ProcessModel, x: ProcessModel) -> bool:
    own = {e.iri for e in x.all}
    return any(iri in own for e in y.all for iri in e.implemented)


def _links_through_others(models: Iterable[ProcessModel]) -> dict[str, list[str]]:
    """For every element what it implements only through elements of the other models."""
    direct: dict[str, dict[str, None]] = {}
    for m in models:
        for e in m.all:
            if e.implemented:
                direct.setdefault(e.iri, {}).update(dict.fromkeys(e.implemented))
    result = {}
    for iri, targets in direct.items():
        seen: dict[str, None] = {}
        todo = list(targets)
        for target in todo:  # grows meanwhile
            if target not in seen:
                seen[target] = None
                todo += direct.get(target, ())
        indirect = [t for t in seen if t not in targets and t != iri]
        if indirect:
            result[iri] = indirect
    return result


def choose(document: PassDocument, name: str | None = None) -> api.ProcessModel:
    """The model of a document with the given IRI, ID or label. No name is needed if the document holds only one model.
    Raises ValueError if there is no such model, or if the choice is not clear."""
    models = document.process_models
    found = models if name is None else [m for m in models if name in (m.iri, m.id, *m.labels.values())]
    if len(found) == 1:
        return found[0]
    held = ", ".join(f'"{_names.of(m)}" <{m.iri}>' for m in models)
    raise ValueError(("Several process models, name one" if found else "No such process model")
                     + f"; the file holds: [{held}]")
