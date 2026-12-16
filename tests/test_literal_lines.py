"""The lines of invalid literals: the Turtle token scan and the RDF/XML parser positions (_literal_lines)."""

from alps_api import LoadIssueKind, PassDocument, RdfFormat
from alps_api._literal_lines import scan_turtle, turtle_lines


def _tokens(text: str) -> list[tuple[int, str, bool]]:
    tokens = scan_turtle(text)
    assert tokens is not None
    return [(t.line, t.value, t.typed) for t in tokens]


def test_strings_with_lines_values_and_datatypes() -> None:
    text = '# "no"\n<http://x/a{b}> <p> "x"^^<d> ;\n <q> """multi\nline""" , \'a\\u00e4\' .'
    assert _tokens(text) == [(2, "x", True), (3, "multi\nline", False), (4, "aä", False)]


def test_escapes() -> None:
    assert _tokens(r'<a> <p> "two\tx\U0001F600\n\"q\"\\" .') == [(1, 'two\tx\U0001F600\n"q"\\', False)]
    assert _tokens(r"<a> <p> 'it\'s' .") == [(1, "it's", False)]


def test_long_strings() -> None:
    text = '<a> <p> """P6X\n"""^^<d> ;\n <q> \'\'\'one "two"\nthree\'\'\' ;\n <r> "after"^^<d> .'
    assert _tokens(text) == [(1, "P6X\n", True), (3, 'one "two"\nthree', False), (5, "after", True)]


def test_single_quoted_strings() -> None:
    assert _tokens("<a> <p> 'P5X'^^<d>, \"it's\" .") == [(1, "P5X", True), (1, "it's", False)]


def test_comments_and_iris_do_not_count() -> None:
    text = '# "P9X"^^<d>\n<http://x/"P7X"> <p> <http://x/#"no"> ;\n <q> "P7X"^^<d> . # \'P8X\''
    assert _tokens(text) == [(3, "P7X", True)]


def test_datatype_after_white_space() -> None:
    assert _tokens('<a> <p> "x"\n  ^^<d> ; <q> "y" ^ <d> .') == [(1, "x", True), (2, "y", False)]


def test_triple_terms_are_not_iris() -> None:
    assert _tokens('<a> <p> << <a> <b> "c"^^<d> >> .') == [(1, "c", True)]


def test_what_cannot_be_scanned_gives_none() -> None:
    assert scan_turtle('<a> <p> "unterminated .') is None
    assert scan_turtle('<a> <p> "line\nbreak" .') is None
    assert scan_turtle("<a> <p> <unterminated .") is None
    assert turtle_lines('<a> <p> "x .', {"x"}) == {}


def test_first_typed_occurrence_of_each_invalid_value() -> None:
    text = '<a> <p> "P9X" ;\n <q> "P9X"^^<d> ;\n <r> "P9X"^^<d> ;\n <s> "ok"^^<d> .'
    assert turtle_lines(text, {"P9X"}) == {"P9X": 2}


_TTL = """@prefix pass: <http://www.i2pm.net/standard-pass-ont#> .
@prefix alps: <http://www.imi.kit.edu/abstract-pass-ont#> .
@prefix xsd: <http://www.w3.org/2001/XMLSchema#> .
# P9X
<http://x/S> a pass:FullySpecifiedSubject ;
    alps:hasSimpleSimDurationMeanValue "P9X"^^xsd:dayTimeDuration .
"""


def _lines(text: str, fmt: RdfFormat) -> list[tuple[str, int]]:
    doc = PassDocument.loads(text, fmt, "http://x/")
    return [(i.original, i.line) for i in doc.load_issues if i.kind is LoadIssueKind.LITERAL_INVALID]


def test_turtle_line_is_where_the_literal_starts() -> None:
    assert _lines(_TTL, RdfFormat.TURTLE) == [("P9X", 6)]


def test_turtle_falls_back_to_the_text_search(monkeypatch) -> None:
    import alps_api._literal_lines as lines

    def fail(text: str) -> None:
        raise RuntimeError("scan failed")

    monkeypatch.setattr(lines, "scan_turtle", fail)
    assert _lines(_TTL, RdfFormat.TURTLE) == [("P9X", 4)]  # loading works; the line is the first occurrence


_XML = """<?xml version="1.0"?>
<!DOCTYPE rdf:RDF [ <!ENTITY xsd "http://www.w3.org/2001/XMLSchema#"> <!ENTITY bad "P3X"> ]>
<!-- P1X P3X -->
<rdf:RDF xmlns:rdf="http://www.w3.org/1999/02/22-rdf-syntax-ns#"
         xmlns:alps="http://www.imi.kit.edu/abstract-pass-ont#">
  <rdf:Description rdf:about="http://x/S">
    <alps:hasSimpleSimDurationMeanValue rdf:datatype="&xsd;dayTimeDuration">P1X
    </alps:hasSimpleSimDurationMeanValue>
    <alps:hasSimpleSimDurationMinValue rdf:datatype="&xsd;dayTimeDuration"><![CDATA[P2X]]></alps:hasSimpleSimDurationMinValue>
    <alps:hasSimpleSimDurationMaxValue rdf:datatype="&xsd;dayTimeDuration">&bad;</alps:hasSimpleSimDurationMaxValue>
  </rdf:Description>
</rdf:RDF>
"""


def test_rdf_xml_line_is_where_the_element_is_closed() -> None:
    assert sorted(_lines(_XML, RdfFormat.RDF_XML)) == [("P1X\n    ", 8), ("P2X", 9), ("P3X", 10)]
