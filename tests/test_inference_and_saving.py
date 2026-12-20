"""Inverse links, generic editing and saving."""

from __future__ import annotations

import os
import re
from pathlib import Path

import pytest

from rdflib import Graph, URIRef
from rdflib.compare import isomorphic

from alps_api import Links, PassDocument, RdfFormat, State, StandardPass, Subject, SubjectBehavior

NS = "http://example.org/alps-test/order-process#"


def order_process(data: Path) -> PassDocument:
    return PassDocument.load(data / "order-process.ttl")


def test_links_read_from_both_ends(data: Path) -> None:
    doc = order_process(data)
    send = doc.element(NS + "C_SendOrder")
    assert isinstance(send, State)
    out = send.outgoing_transitions
    assert len(out) == 1
    assert out[0].source == send
    # the file states only one direction; the other is inferred
    assert doc.graph.value(URIRef(NS + "C_SendOrder"), URIRef(StandardPass.hasOutgoingTransition)) is not None


def test_types_follow_the_class_hierarchy(data: Path) -> None:
    customer = order_process(data).element(NS + "Customer")
    assert isinstance(customer, Subject)
    assert customer.has_type(StandardPass.FullySpecifiedSubject)
    assert customer.has_type(StandardPass.Subject), "inferred super-class"


def test_generic_links_and_removal_from_the_other_end(data: Path) -> None:
    doc = order_process(data)
    behavior = doc.element(NS + "SBD_Customer")
    done = doc.element(NS + "C_Done")
    send = doc.element(NS + "C_SendOrder")
    assert isinstance(behavior, SubjectBehavior) and isinstance(done, State) and isinstance(send, State)

    behavior.add_related(StandardPass.hasEndState, send)
    assert send.is_end_state
    assert behavior in send.related(StandardPass.isEndStateOf), "inverse read automatically"

    send.remove_related(StandardPass.isEndStateOf, behavior)
    assert not send.is_end_state
    assert done.is_end_state, "other links stay"


def test_type_changes_change_the_view(data: Path) -> None:
    doc = order_process(data)
    customer = doc.element(NS + "Customer")
    assert customer is not None
    customer.add_type(NS + "Category_Approval")
    assert customer.has_type(NS + "Category_Approval")
    customer.remove_type(NS + "Category_Approval")
    assert not customer.has_type(NS + "Category_Approval")


def test_saving_adds_reverse_links_and_is_stable(data: Path, tmp_path: Path) -> None:
    doc = order_process(data)
    first = tmp_path / "first.ttl"
    doc.save(first)
    saved = Graph().parse(first)
    assert (URIRef(NS + "C_SendOrder"), URIRef(StandardPass.hasOutgoingTransition), None) in saved
    assert len(saved) > len(doc.raw_graph)

    second = tmp_path / "second.ttl"
    PassDocument.load(first).save(second)
    assert isomorphic(saved, Graph().parse(second)), "saving a saved file changes nothing"


def test_saving_as_stated_round_trips(data: Path, tmp_path: Path) -> None:
    doc = order_process(data)
    out = tmp_path / "out.owl"
    doc.save(out, links=Links.AS_STATED)
    assert isomorphic(Graph().parse(out, format="xml"), doc.raw_graph)


def test_all_formats_save_and_load(data: Path, tmp_path: Path) -> None:
    doc = order_process(data)
    for fmt, name in [(RdfFormat.RDF_XML, "m.owl"), (RdfFormat.TURTLE, "m.ttl"), (RdfFormat.N_TRIPLES, "m.nt"),
                      (RdfFormat.JSON_LD, "m.jsonld")]:
        doc.save(tmp_path / name, links=Links.AS_STATED)
        again = PassDocument.load(tmp_path / name)
        assert isomorphic(again.raw_graph, doc.raw_graph), fmt


def test_created_documents(tmp_path: Path) -> None:
    doc = PassDocument.create("http://example.org/new")
    model = doc.create_process_model("Model")
    assert model.iri == "http://example.org/new#Model"
    assert doc.process_models == [model]
    model.set_label("A model", "en")
    assert model.label == "A model"
    doc.save(tmp_path / "new.ttl")
    assert PassDocument.load(tmp_path / "new.ttl").process_models[0].label == "A model"


@pytest.mark.parametrize(("prop", "message"), [
    ("http://example.org/props/9", "http://example.org/props/9"),
    ("urn:x-props:limit-5", "Not an RDF IRI: <urn:x-props:>"),
    ("urn:a:b", "Not an RDF IRI: <urn:a:>"),
    ("HTTP://e.org/a#b", "Not an RDF IRI: <HTTP://e.org/a#>"),
])
def test_rdf_xml_refuses_properties_it_cannot_hold(prop: str, message: str) -> None:
    # as Java: RDF/XML needs a property that ends in an XML name (split as Jena does) in a namespace Jena accepts
    doc = PassDocument.loads(f'<http://e.org/x#S> <{prop}> "v" .', RdfFormat.TURTLE, "http://e.org/x")
    with pytest.raises(ValueError, match="Could not write the document as RDF_XML: " + re.escape(message)):
        doc.serialize(RdfFormat.RDF_XML)
    for fmt in (RdfFormat.TURTLE, RdfFormat.N_TRIPLES, RdfFormat.JSON_LD):
        assert doc.serialize(fmt)


def test_rdf_xml_writes_properties_jena_can_split() -> None:
    props = ["http://example.org/props#1value", "http://example.org/props#max%20count",
             "http://example.org/props/weight.v2", "urn:example:a:b", "http://example.org/x#_9"]
    ttl = "<http://e.org/x#S> " + " ; ".join(f'<{p}> "v"' for p in props) + " ."
    doc = PassDocument.loads(ttl, RdfFormat.TURTLE, "http://e.org/x")
    again = PassDocument.loads(doc.serialize(RdfFormat.RDF_XML), RdfFormat.RDF_XML, "http://e.org/x")
    assert {str(p) for p in again.raw_graph.predicates()} == set(props)


def test_literal_property_names_model_is_refused_as_rdf_xml() -> None:
    suite = Path(__file__).resolve().parents[2] / "alps.conformance" / "models" / "basic"
    model = Path(os.environ.get("ALPS_CONFORMANCE", "")) / "models" / "basic"
    model = model if (model / "literal-property-names.ttl").is_file() else suite
    if not (model / "literal-property-names.ttl").is_file():
        pytest.skip("conformance suite not found")
    doc = PassDocument.load(model / "literal-property-names.ttl")
    with pytest.raises(ValueError, match="Could not write the document as RDF_XML"):
        doc.serialize(RdfFormat.RDF_XML)


def test_rdf_xml_refuses_characters_xml_does_not_allow(tmp_path: Path) -> None:
    doc = PassDocument.loads('<http://example.org/m#S> <http://example.org/m#p> "control \\u0001 tab\\t" .\n',
                             RdfFormat.N_TRIPLES, "http://example.org/m")
    with pytest.raises(ValueError, match="Could not write the document as RDF_XML: cannot encode"):
        doc.save(tmp_path / "m.owl")
    assert not (tmp_path / "m.owl").exists()
    doc.save(tmp_path / "m.ttl")  # other formats still write it
    fine = PassDocument.loads('<http://example.org/m#S> <http://example.org/m#p> "tab\\t line\\n return\\r" .\n',
                              RdfFormat.N_TRIPLES, "http://example.org/m")
    fine.save(tmp_path / "fine.owl")
