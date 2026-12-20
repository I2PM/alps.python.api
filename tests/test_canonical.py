"""The canonical Turtle form and the content hash (alps.conformance FORMAT.md, canonical.ttl)."""

from __future__ import annotations

import hashlib
import re
from pathlib import Path

import pytest

from alps_api import PassDocument, RdfFormat

PREFIXES = """\
@prefix alps: <http://www.imi.kit.edu/abstract-pass-ont#> .
@prefix owl: <http://www.w3.org/2002/07/owl#> .
@prefix pass: <http://www.i2pm.net/standard-pass-ont#> .
@prefix rdf: <http://www.w3.org/1999/02/22-rdf-syntax-ns#> .
@prefix rdfs: <http://www.w3.org/2000/01/rdf-schema#> .
@prefix xsd: <http://www.w3.org/2001/XMLSchema#> .
"""


def turtle(text: str) -> PassDocument:
    return PassDocument.loads(text, RdfFormat.TURTLE, "http://example.org/")


def canonical(doc: PassDocument) -> str:
    return doc.serialize(RdfFormat.CANONICAL_TURTLE).decode("utf-8")


def test_layout_prefixes_and_escaping() -> None:
    doc = turtle(PREFIXES + r"""
@prefix : <http://example.org/m#> .
:Model a pass:PASSProcessModel ; pass:hasModelComponentLabel "Order", "Bestellung"@de .
:S pass:hasModelComponentComment "tab\there \"quoted\" back\\slash\nline\u0001end" .
:S <http://example.org/other#p> "1.0"^^xsd:decimal , "x"^^<http://example.org/dt> .
:S pass:hasModelComponentID "a.b" ; rdfs:seeAlso <http://example.org/m#a.b> .
""")
    assert canonical(doc) == "@prefix : <http://example.org/m#> .\n" + PREFIXES + r"""
:Model pass:hasModelComponentLabel "Bestellung"@de .
:Model pass:hasModelComponentLabel "Order" .
:Model a pass:PASSProcessModel .

:S <http://example.org/other#p> "1.0"^^xsd:decimal .
:S <http://example.org/other#p> "x"^^<http://example.org/dt> .
:S pass:hasModelComponentComment "tab\there \"quoted\" back\\slash\nline\u0001end" .
:S pass:hasModelComponentID "a.b" .
:S rdfs:seeAlso <http://example.org/m#a.b> .
"""


def test_lexical_forms_and_language_tags_as_read() -> None:
    doc = turtle(PREFIXES + """
<http://example.org/m#M> a pass:PASSProcessModel ;
    pass:hasModelComponentLabel "Kunde"@DE-at, "typed"^^xsd:string ;
    <http://example.org/m#n> "01"^^xsd:integer, "P1DT"^^xsd:dayTimeDuration .
""")
    text = canonical(doc)
    assert ':M pass:hasModelComponentLabel "Kunde"@de-AT .\n' in text
    assert ':M pass:hasModelComponentLabel "typed" .\n' in text
    assert ':M :n "01"^^xsd:integer .\n' in text
    assert ':M :n "P1DT"^^xsd:dayTimeDuration .\n' in text


def test_no_default_prefix_when_models_differ() -> None:
    doc = turtle(PREFIXES + """
<http://example.org/a#M> a pass:PASSProcessModel .
<http://example.org/b/M> a pass:PASSProcessModel .
""")
    assert canonical(doc).startswith(PREFIXES + "\n<http://example.org/a#M> a pass:PASSProcessModel .\n")


def test_stable_across_formats_and_reloads(tmp_path: Path) -> None:
    doc = turtle(PREFIXES + """
<http://example.org/m#M> a pass:PASSProcessModel ; pass:contains <http://example.org/m#S> .
<http://example.org/m#S> a pass:FullySpecifiedSubject ; pass:hasModelComponentLabel "Kunde"@de, "Customer"@en .
<http://example.org/m#C> rdfs:subClassOf [ a owl:Restriction ; owl:onProperty <http://example.org/m#p> ;
        owl:someValuesFrom [ a owl:Class ; owl:oneOf ( "a" "b" ) ] ] .
""")
    text = canonical(doc)
    hash_ = doc.content_hash()
    assert hash_ == hashlib.sha256(text.encode("utf-8")).hexdigest()
    for name in ("m.ttl", "m.nt", "m.jsonld", "m.owl"):
        doc.save(tmp_path / name)
        again = PassDocument.load(tmp_path / name)
        assert canonical(again) == text, name
        assert again.content_hash() == hash_, name
    doc.save(tmp_path / "c.ttl", RdfFormat.CANONICAL_TURTLE)
    assert (tmp_path / "c.ttl").read_bytes() == text.encode("utf-8")
    assert canonical(PassDocument.load(tmp_path / "c.ttl")) == text, "loading the canonical form changes nothing"
    assert canonical(PassDocument.loads(text, RdfFormat.CANONICAL_TURTLE, "http://example.org/")) == text


def test_blank_nodes_get_names_from_their_content() -> None:
    # Two identical restrictions on one class, each with a nested list: names must be distinct and consistent
    text = PREFIXES + """
<http://example.org/m#M> a pass:PASSProcessModel .
<http://example.org/m#C> rdfs:subClassOf [ a owl:Restriction ; owl:onProperty <http://example.org/m#p> ;
        owl:someValuesFrom [ a owl:Class ; owl:oneOf ( "a" "b" ) ] ] ,
    [ a owl:Restriction ; owl:onProperty <http://example.org/m#p> ;
        owl:someValuesFrom [ a owl:Class ; owl:oneOf ( "a" "b" ) ] ] ,
    [ a owl:Restriction ; owl:onProperty <http://example.org/m#q> ] .
"""
    first = canonical(turtle(text))
    assert canonical(turtle(first)) == first, "the canonical form of the canonical form is itself"
    lines = first.splitlines()
    assert any(re.fullmatch(r":C rdfs:subClassOf _:b[0-9a-f]{16}_2 \.", line) for line in lines), first
    # Each blank node has exactly one name and appears as subject in one group
    subjects = {line.split(" ", 1)[0] for line in lines if line.startswith("_:")}
    assert len(subjects) == 3 + 2 + 2 * 2, first  # 3 restrictions, 2 classes, 2 lists of 2 cells
    # Statement order in the input does not matter
    reordered = PREFIXES + """
<http://example.org/m#C> rdfs:subClassOf [ a owl:Restriction ; owl:onProperty <http://example.org/m#q> ] ,
    [ owl:someValuesFrom [ owl:oneOf ( "a" "b" ) ; a owl:Class ] ; owl:onProperty <http://example.org/m#p> ;
      a owl:Restriction ] ,
    [ a owl:Restriction ; owl:onProperty <http://example.org/m#p> ;
        owl:someValuesFrom [ a owl:Class ; owl:oneOf ( "a" "b" ) ] ] .
<http://example.org/m#M> a pass:PASSProcessModel .
"""
    assert canonical(turtle(reordered)) == first


def test_shared_blank_nodes_are_refused(tmp_path: Path) -> None:
    doc = turtle(PREFIXES + """
_:x a owl:Restriction .
<http://example.org/A> rdfs:subClassOf _:x .
<http://example.org/B> rdfs:subClassOf _:x .
""")
    with pytest.raises(ValueError):
        doc.content_hash()
    with pytest.raises(ValueError, match="several statements"):
        canonical(doc)
    with pytest.raises(ValueError, match="several statements"):
        doc.save(tmp_path / "refused.ttl", RdfFormat.CANONICAL_TURTLE)
    assert not (tmp_path / "refused.ttl").exists()
    doc.save(tmp_path / "ok.ttl")  # other formats still work


def test_blank_nodes_that_reach_themselves_are_refused() -> None:
    doc = turtle(PREFIXES + """
_:x rdfs:seeAlso _:y .
_:y rdfs:seeAlso _:x .
""")
    with pytest.raises(ValueError, match="reach themselves"):
        doc.content_hash()


def test_unpaired_surrogates_become_replacement_characters() -> None:
    doc = turtle(PREFIXES + "<http://example.org/m#M> a pass:PASSProcessModel .\n")
    doc.process_models[0].comment = "pair \U0001F600 lone \ud800 end \udc00"
    assert '"pair \U0001F600 lone \ufffd end \ufffd"' in canonical(doc)
    # a pair written as two code points is one character, as in UTF-16
    doc.process_models[0].comment = "split \ud83d\ude00"
    assert '"split \U0001F600"' in canonical(doc)
    doc.content_hash()


def test_any_change_changes_the_hash() -> None:
    doc = turtle(PREFIXES + "<http://example.org/m#M> a pass:PASSProcessModel .\n")
    before = doc.content_hash()
    doc.process_models[0].set_label("x", "en")
    assert doc.content_hash() != before
    doc.process_models[0].set_label(None, "en")
    assert doc.content_hash() == before


def test_no_extension_selects_the_canonical_form() -> None:
    assert RdfFormat.from_file_name("model.ttl") is RdfFormat.TURTLE


def test_language_tags_turtle_cannot_write_are_refused(tmp_path: Path) -> None:
    doc = PassDocument.loads("""<?xml version="1.0"?>
<rdf:RDF xmlns:rdf="http://www.w3.org/1999/02/22-rdf-syntax-ns#"
         xmlns:pass="http://www.i2pm.net/standard-pass-ont#">
  <rdf:Description rdf:about="http://example.org/m#M">
    <rdf:type rdf:resource="http://www.i2pm.net/standard-pass-ont#PASSProcessModel"/>
    <pass:hasModelComponentLabel xml:lang="en_US">Order</pass:hasModelComponentLabel>
  </rdf:Description>
</rdf:RDF>
""", RdfFormat.RDF_XML, "http://example.org/m")
    with pytest.raises(ValueError, match='the language tag "en_US" cannot be written in Turtle'):
        doc.content_hash()
    with pytest.raises(ValueError, match="cannot be written in Turtle"):
        doc.save(tmp_path / "c.ttl", RdfFormat.CANONICAL_TURTLE)
    assert not (tmp_path / "c.ttl").exists()
    doc.save(tmp_path / "ok.nt")  # other formats still work
