"""RDF/XML is decoded as Java decodes it (tools/JavaCharsets.java generates the tables from Java)."""

import pytest

from alps_api import PassDocument, RdfFormat
from alps_api._iri_repair import decode
from alps_api.issues import UnreadableDocumentError


def _xml(encoding: str, label: bytes) -> bytes:
    return (f'<?xml version="1.0" encoding="{encoding}"?>\n'
            '<rdf:RDF xmlns:rdf="http://www.w3.org/1999/02/22-rdf-syntax-ns#"\n'
            '         xmlns:rdfs="http://www.w3.org/2000/01/rdf-schema#">\n'
            '  <rdf:Description rdf:about="http://example.org/x#A"><rdfs:label>').encode("ascii") + label + \
        b"</rdfs:label></rdf:Description>\n</rdf:RDF>\n"


@pytest.mark.parametrize(("encoding", "byte", "char"), [
    ("x-MacRoman", b"\x80", "Ä"),
    ("MacRoman", b"\xdb", "€"),          # an alias Java knows; Python's mac-roman has U+00A4 there
    ("windows-1250", b"\x81", "�"),      # unassigned in Java's table
    ("ibm-850", b"\x80", "Ç"),
    ("koi8", b"\xc1", "а"),              # Java's alias of KOI8-R
    ("x-windows-874", b"\xa1", "ก"),
    ("US-ASCII", b"\xe9", "�"),
    ("ISO-8859-15", b"\xa4", "€"),
    ("no-such-charset", "é".encode("utf-8"), "é"),   # unknown: UTF-8, as Java
])
def test_decoded_as_java(encoding: str, byte: bytes, char: str) -> None:
    text = decode(_xml(encoding, byte))
    assert f"<rdfs:label>{char}</rdfs:label>" in text
    doc = PassDocument.loads(_xml(encoding, byte), RdfFormat.RDF_XML, "http://example.org/x")
    assert char in {str(o) for o in doc.raw_graph.objects()}


def test_utf16_alias_has_java_byte_order() -> None:
    # a declared UTF-16 (no byte order mark, or it would have been honored first) is big-endian, as in Java
    text = decode('<?xml version="1.0" encoding="UTF-16"?>'.encode("ascii"))
    assert text.startswith("\u3c3f\u786d")
    assert decode('<?xml version="1.0" encoding="x-UTF-16LE-BOM"?>'.encode("ascii")).startswith("\u3f3c")


def test_utf16_without_byte_order_mark_is_unreadable() -> None:
    # Java finds no declaration, decodes as UTF-8 and its XML parser refuses the NUL characters
    with pytest.raises(UnreadableDocumentError):
        PassDocument.loads(_xml("UTF-16BE", b"x").decode("ascii").encode("utf-16-be"), RdfFormat.RDF_XML,
                           "http://example.org/x")
