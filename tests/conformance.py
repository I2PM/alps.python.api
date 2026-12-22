"""Writes the conformance suite's files (see FORMAT.md in alps.conformance) with this library, and runs its editing
scenarios. Used by tests/test_conformance.py and tools/compare_with_java.py."""

from __future__ import annotations

import json
import re
from collections.abc import Iterable
from datetime import timedelta
from pathlib import Path

from alps_api import (
    BehaviorKind,
    LayerKind,
    ModelLayer,
    PassDocument,
    PassElement,
    PassMerge,
    RdfFormat,
    StateKind,
    SubjectBehavior,
    SubjectKind,
    Transition,
    TransitionKind,
    UnreadableDocumentError,
)
from alps_api.elements import iso_duration
from alps_api.sisi import ModelCheckOptions, model_check, reports
from alps_api.sisi import run as sisi_run

PREFIXES = {
    "pass:": "http://www.i2pm.net/standard-pass-ont#",
    "alps:": "http://www.imi.kit.edu/abstract-pass-ont#",
    "xsd:": "http://www.w3.org/2001/XMLSchema#",
    "rdf:": "http://www.w3.org/1999/02/22-rdf-syntax-ns#",
    "rdfs:": "http://www.w3.org/2000/01/rdf-schema#",
    "owl:": "http://www.w3.org/2002/07/owl#",
}


def model_files(model: Path) -> dict[str, str]:
    """The suite's files for one model file, by relative path."""
    try:
        doc = PassDocument.load(model)
    except UnreadableDocumentError:
        return {"reading.txt": "unreadable\n"}
    models = doc.process_models
    files = {
        "load-issues.txt": _text(f"{i.kind.name} {i.line} {i.occurrences} | {_one_line(i.message)}"
                                 for i in doc.load_issues),
        "reading.txt": _text(reading(doc)),
        "validation.txt": _text(f"{i.severity.name} {i.rule} {i.element_iri} | {_one_line(i.message)}"
                                for i in doc.validate()),
        "snapshot.txt": _text(line for m in models for line in snapshot(m)),
    }
    # the canonical form and its hash, or "refused" without a canonical form (blank nodes that are not trees)
    try:
        files["content-hash.txt"] = doc.content_hash() + "\n"
        files["canonical.ttl"] = canonical(doc)
    except ValueError:
        files["content-hash.txt"] = "refused\n"
    for m in models:
        folder = "sisi" if len(models) == 1 else "sisi-" + re.sub(r"[^A-Za-z0-9_-]", "_", _local(m.id or m.iri))
        result = sisi_run(m)
        files[f"{folder}/subjects.csv"] = reports.subjects_csv(result)
        files[f"{folder}/end-states.csv"] = reports.end_states_csv(result)
        files[f"{folder}/findings.csv"] = reports.findings_csv(result)
        files[f"{folder}/model-check.json"] = model_check(m).to_json()
        # validation.txt above validated the unchanged document already: the model check reuses that result
        files[f"{folder}/model-check-validated.json"] = model_check(m, ModelCheckOptions().with_validation()).to_json()
    return files


def canonical(doc: PassDocument) -> str:
    """The document in canonical Turtle, exactly as the library writes it."""
    return doc.serialize(RdfFormat.CANONICAL_TURTLE).decode("utf-8")


def reading(doc: PassDocument) -> list[str]:
    out: list[str] = []
    for m in doc.process_models:
        out.append(f"model {m.iri}{_label(m)}")
        for layer in m.layers:
            out.append(f"  layer {layer.iri} kind={layer.kind.name} priority={_num(layer.priority)}"
                       f" extends={_iris(layer.extended_layers)}")
        for s in m.subjects:
            out.append(f"  subject {s.iri}{_label(s)} kind={s.kind.name} start={_bool(s.is_start_subject)}"
                       f" extends={_iri(s.extended_subject)} max={_num(s.maximum_instances)}")
            for b in s.behaviors:
                out.append(f"    behavior {b.iri} kind={b.kind.name} initial={_iri(b.initial_state)}"
                           f" ends={_iris(b.end_states)}")
                for st in b.states:
                    out.append(f"      state {st.iri}{_label(st)} kind={st.kind.name}"
                               f" initial={_bool(st.is_initial_state)} end={_bool(st.is_end_state)}"
                               f" out={_iris(st.outgoing_transitions)}")
                for t in b.transitions:
                    condition = t.condition
                    out.append(f"      transition {t.iri} kind={t.kind.name} alps={t.alps_type.name}"
                               f" source={_iri(t.source)} target={_iri(t.target)}"
                               f" condition={condition.kind.name if condition else '-'}"
                               f" message={_iri(t.message_type)} partner={_iri(t.partner)}"
                               f" timeout={t.timeout if t.timeout is not None else '-'}")
        for ms in m.message_specifications:
            out.append(f"  message {ms.iri}{_label(ms)}")
        for x in m.message_exchanges:
            out.append(f"  exchange {x.iri} sender={_iri(x.sender)} receiver={_iri(x.receiver)}"
                       f" message={_iri(x.message_type)}")
    return out


def snapshot(model) -> list[str]:
    snap = model.snapshot()
    out = [f"snapshot {model.iri} size={len(snap)} start={_iris(snap.start_subjects)}"]
    for s in snap.subjects:
        out.append(f"  subject {s.iri} kind={s.kind.name} base={_iri(s.base_behavior)}"
                   f" behaviors={_iris(s.behaviors)} in={_iris(s.incoming_message_exchanges)}"
                   f" out={_iris(s.outgoing_message_exchanges)} refs={_iri(s.referenced_subject)}")
        for b in s.behaviors:
            out.append(f"    behavior {b.iri} initial={_iri(b.initial_state)} ends={_iris(b.end_states)}"
                       f" states={len(b.states)} transitions={len(b.transitions)}")
            for st in b.states:
                out.append(f"      state {st.iri} containing={_iri(st.containing_state)} inner={_iris(st.inner_states)}"
                           f" initialInner={_iri(st.initial_inner_state)} out={_iris(st.outgoing_transitions)}"
                           f" in={_iris(st.incoming_transitions)}")
            for t in b.transitions:
                duration = t.timeout_duration
                out.append(f"      transition {t.iri} source={_iri(t.source)} target={_iri(t.target)}"
                           f" message={_iri(t.message_type)} partner={_iri(t.partner)}"
                           f" exchange={_iri(t.message_exchange)}"
                           f" duration={iso_duration(duration) if duration is not None else '-'}")
                if t.is_send:
                    out.append(f"        receives={_iris(snap.matching_receives(t))}")
                if t.is_receive:
                    out.append(f"        sends={_iris(snap.matching_sends(t))}")
    return out


# ---------------------------------------------------------------- merges

def merge_files(case: Path) -> dict[str, str]:
    """The suite's files for one merge case: merged.ttl and conflicts.txt, or conflicts.txt "refused"."""
    try:
        result = PassMerge.three_way(merge_input(case, "base"), merge_input(case, "ours"), merge_input(case, "theirs"))
    except ValueError:
        return {"conflicts.txt": "refused\n"}
    return {"merged.ttl": canonical(result.merged), "conflicts.txt": _text(c.text for c in result.conflicts)}


def merge_input(case: Path, name: str) -> PassDocument:
    """base.*, ours.* or theirs.* of a merge case; an empty file is an empty document, without any statement."""
    file = next(f for f in sorted(case.iterdir()) if f.name.startswith(name + "."))
    if file.stat().st_size == 0:
        return PassDocument.loads(b"", RdfFormat.N_TRIPLES, file.resolve().as_uri())
    return PassDocument.load(file)


# ---------------------------------------------------------------- editing scenarios

def run_scenario(suite: Path, scenario: Path) -> PassDocument:
    steps = json.loads(scenario.read_text(encoding="utf-8"))["steps"]
    doc: PassDocument | None = None
    for step in steps:
        op = step["op"]
        if op == "create_document":
            doc = PassDocument.create(step["base"])
            continue
        if op == "load":
            doc = PassDocument.load(suite / step["file"])
            continue
        assert doc is not None, f"{op} before a document exists"

        def el(key: str, d: PassDocument = doc) -> PassElement:
            found = d.element_by_id(step[key])
            if found is None:
                raise ValueError(f"{op}: no element with ID {step[key]}")
            return found

        if op == "create_process_model":
            doc.create_process_model(step["id"])
        elif op == "create_layer":
            el("in").create_layer(step["id"], LayerKind[step.get("kind", "STANDARD")])
        elif op == "create_subject":
            el("in").create_subject(step["id"], SubjectKind[step.get("kind", "FULLY_SPECIFIED")])
        elif op == "create_message_specification":
            el("in").create_message_specification(step["id"])
        elif op == "create_message_exchange":
            el("in").create_message_exchange(step["id"], el("sender"), el("receiver"), el("message"))
        elif op == "create_base_behavior":
            el("subject").create_base_behavior(step["id"])
        elif op == "create_behavior":
            el("subject").create_behavior(step["id"], BehaviorKind[step["kind"]])
        elif op == "create_state":
            el("behavior").create_state(step["id"], StateKind[step["kind"]])
        elif op == "create_transition":
            kind = TransitionKind[step["kind"]] if "kind" in step else None
            el("behavior").create_transition(step["id"], el("source"), el("target"), kind)
        elif op == "set_priority":
            target = el("element")   # a layer, a behavior or a transition
            if not isinstance(target, (ModelLayer, SubjectBehavior, Transition)):
                raise ValueError(f"set_priority on {target!r}")
            target.priority = step["value"]
        elif op == "set_start_subject":
            el("element").is_start_subject = step["value"]
        elif op == "set_maximum_instances":
            el("element").maximum_instances = step["value"]
        elif op == "set_extended_subject":
            el("element").extended_subject = el("target")
        elif op == "set_referenced_subject":
            el("element").referenced_subject = el("target")
        elif op == "set_initial_state":
            el("element").is_initial_state = step["value"]
        elif op == "set_end_state":
            el("element").is_end_state = step["value"]
        elif op == "set_source":
            el("element").source = el("target")
        elif op == "set_target":
            el("element").target = el("target")
        elif op == "set_message":
            el("transition").set_message(el("partner"), el("message"))
        elif op == "set_timeout":
            el("transition").set_timeout(_duration(step["duration"]))
        elif op == "set_sender":
            el("element").sender = el("target")
        elif op == "set_receiver":
            el("element").receiver = el("target")
        elif op == "set_message_type":
            el("element").message_type = el("target")
        elif op == "set_id":
            el("element").id = step["value"]
        elif op == "set_label":
            el("element").set_label(step["text"], step.get("language", ""))
        elif op == "set_comment":
            el("element").comment = step["text"]
        elif op == "set_value":
            datatype = _expand(step["datatype"]) if "datatype" in step else None
            el("element").set_value(_expand(step["property"]), step["value"], datatype)
        elif op == "add_related":
            el("element").add_related(_expand(step["property"]), el("target"))
        elif op == "remove_related":
            el("element").remove_related(_expand(step["property"]), el("target"))
        elif op == "add_type":
            el("element").add_type(_expand(step["type"]))
        elif op == "remove_type":
            el("element").remove_type(_expand(step["type"]))
        elif op == "delete":
            el("element").delete()
        else:
            raise ValueError(f"unknown operation {op}")
    assert doc is not None
    return doc


def _duration(text: str) -> timedelta:
    m = re.fullmatch(r"P(?:(\d+)D)?(?:T(?:(\d+)H)?(?:(\d+)M)?(?:(\d+(?:\.\d+)?)S)?)?", text)
    if m is None:
        raise ValueError(f"unsupported duration {text}")
    days, hours, minutes, seconds = (float(g) if g else 0.0 for g in m.groups())
    return timedelta(days=days, hours=hours, minutes=minutes, seconds=seconds)


def _expand(text: str) -> str:
    for prefix, ns in PREFIXES.items():
        if text.startswith(prefix):
            return ns + text[len(prefix):]
    return text


# ---------------------------------------------------------------- helpers

def _text(lines: Iterable[str]) -> str:
    lines = list(lines)
    return "\n".join(lines) + "\n" if lines else ""


def _one_line(s: str) -> str:
    return s.replace("\r", " ").replace("\n", " ")


def _local(name: str) -> str:
    return name[max(name.rfind("#"), name.rfind("/")) + 1:]


def _label(e: PassElement) -> str:
    return f' "{_one_line(e.label)}"' if e.label is not None else ""


def _iri(e) -> str:
    return e.iri if e is not None else "-"


def _iris(elements: Iterable) -> str:
    return "[" + ",".join(e.iri for e in elements) + "]"


def _num(n: int | None) -> str:
    return "-" if n is None else str(n)


def _bool(b: bool) -> str:
    return "true" if b else "false"
