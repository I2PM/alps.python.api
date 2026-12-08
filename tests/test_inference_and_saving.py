"""Inverse links, generic editing and saving."""

from __future__ import annotations

from pathlib import Path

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
