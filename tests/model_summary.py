"""The canonical summary of a model, in the same format as tools/JavaSummary.java writes it.

Both libraries must give the same summary for the same file; tests/expected/ holds the summaries the Java library
gives for the test models, and tools/compare_with_java.py compares any folder of models.
"""

from __future__ import annotations

from collections.abc import Iterable

from alps_api import PassDocument, PassElement
from alps_api.elements import iso_duration


def _sorted(elements: Iterable[PassElement]) -> list:
    return sorted(elements, key=lambda e: e.iri)


def _label(e: PassElement) -> str:
    label = e.label
    return f' "{label.replace(chr(10), " ")}"' if label is not None else ""


def _iri(e: PassElement | None) -> str:
    return e.iri if e is not None else "-"


def _iris(elements: Iterable[PassElement]) -> str:
    return "[" + ",".join(sorted(e.iri for e in elements)) + "]"


def _num(n: int | None) -> str:
    return "-" if n is None else str(n)


def _bool(b: bool) -> str:
    return "true" if b else "false"


def summarize(doc: PassDocument) -> str:
    out: list[str] = []
    for m in _sorted(doc.process_models):
        out.append(f"model {m.iri}{_label(m)}")
        for layer in _sorted(m.layers):
            out.append(f"  layer {layer.iri} kind={layer.kind.name} priority={_num(layer.priority)}"
                       f" extends={_iris(layer.extended_layers)}")
        for s in _sorted(m.subjects):
            out.append(f"  subject {s.iri}{_label(s)} kind={s.kind.name} start={_bool(s.is_start_subject)}"
                       f" extends={_iri(s.extended_subject)} max={_num(s.maximum_instances)}")
            for b in _sorted(s.behaviors):
                out.append(f"    behavior {b.iri} kind={b.kind.name} initial={_iri(b.initial_state)}"
                           f" ends={_iris(b.end_states)}")
                for st in _sorted(b.states):
                    out.append(f"      state {st.iri}{_label(st)} kind={st.kind.name}"
                               f" initial={_bool(st.is_initial_state)} end={_bool(st.is_end_state)}"
                               f" out={_iris(st.outgoing_transitions)}")
                for t in _sorted(b.transitions):
                    condition = t.condition
                    out.append(f"      transition {t.iri} kind={t.kind.name} alps={t.alps_type.name}"
                               f" source={_iri(t.source)} target={_iri(t.target)}"
                               f" condition={condition.kind.name if condition else '-'}"
                               f" message={_iri(t.message_type)} partner={_iri(t.partner)}"
                               f" timeout={t.timeout if t.timeout is not None else '-'}")
        for ms in _sorted(m.message_specifications):
            out.append(f"  message {ms.iri}{_label(ms)}")
        for x in _sorted(m.message_exchanges):
            out.append(f"  exchange {x.iri} sender={_iri(x.sender)} receiver={_iri(x.receiver)}"
                       f" message={_iri(x.message_type)}")
        snap = m.snapshot()
        out.append(f"  snapshot size={len(snap)} start={_iris(snap.start_subjects)}")
        for s in snap.subjects:
            out.append(f"    snap-subject {s.iri} kind={s.kind.name} base={_iri(s.base_behavior)}"
                       f" behaviors={_iris(s.behaviors)} in={_iris(s.incoming_message_exchanges)}"
                       f" out={_iris(s.outgoing_message_exchanges)} refs={_iri(s.referenced_subject)}")
            for b in s.behaviors:
                out.append(f"      snap-behavior {b.iri} initial={_iri(b.initial_state)} ends={_iris(b.end_states)}"
                           f" states={len(b.states)} transitions={len(b.transitions)}")
                for st in b.states:
                    out.append(f"        snap-state {st.iri} containing={_iri(st.containing_state)}"
                               f" inner={_iris(st.inner_states)} initialInner={_iri(st.initial_inner_state)}"
                               f" out={_iris(st.outgoing_transitions)} in={_iris(st.incoming_transitions)}")
                for t in b.transitions:
                    duration = t.timeout_duration
                    out.append(f"        snap-transition {t.iri} source={_iri(t.source)} target={_iri(t.target)}"
                               f" message={_iri(t.message_type)} partner={_iri(t.partner)}"
                               f" exchange={_iri(t.message_exchange)}"
                               f" duration={iso_duration(duration) if duration is not None else '-'}")
                    if t.is_send:
                        out.append(f"          receives={_iris(snap.matching_receives(t))}")
                    if t.is_receive:
                        out.append(f"          sends={_iris(snap.matching_sends(t))}")
    for i in doc.validate():
        message = i.message.replace("\n", " ")
        out.append(f"issue {i.severity.name} {i.rule} {i.element_iri} | {message}")
    return "\n".join(out) + "\n"
