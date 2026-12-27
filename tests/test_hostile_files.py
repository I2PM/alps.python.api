"""Files made to do harm are refused quickly and clearly; the conformance suite's models/hostile has more of them."""

from __future__ import annotations

import inspect
import sys
import threading
import time
from collections.abc import Iterator
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest

from alps_api import (
    Alps,
    InvalidIriError,
    IriHandling,
    PassDocument,
    RdfFormat,
    SubjectKind,
    UnreadableDocumentError,
)
from alps_api._limits import check_json_nesting, check_turtle_nesting
from alps_api._recursion import with_deep_recursion

ROOT = ('<rdf:RDF xmlns:rdf="http://www.w3.org/1999/02/22-rdf-syntax-ns#"'
        ' xmlns:rdfs="http://www.w3.org/2000/01/rdf-schema#" xml:base="http://x/m">')


@pytest.fixture(autouse=True)
def quick() -> Iterator[None]:
    started = time.monotonic()
    yield
    assert time.monotonic() - started < 30


def load(text: str, fmt: RdfFormat, **options) -> PassDocument:
    return PassDocument.loads(text, fmt, "http://x/m", **options)


def refused(reason: str, text: str, fmt: RdfFormat) -> None:
    with pytest.raises(UnreadableDocumentError) as e:
        load(text, fmt)
    assert str(e.value).startswith(f"Not a readable {fmt.name} document: ")
    assert reason in str(e.value)


def label(dtd: str, text: str) -> str:
    return f'{dtd}{ROOT}<rdf:Description rdf:about="#A"><rdfs:label>{text}</rdfs:label></rdf:Description></rdf:RDF>'


def labels(doc: PassDocument) -> list[str]:
    return [str(o) for o in doc.raw_graph.objects()]


def test_entities_cannot_make_a_document_huge() -> None:
    dtd = '<!DOCTYPE rdf:RDF [<!ENTITY a0 "lol">'
    dtd += "".join(f'<!ENTITY a{i} "{f"&a{i - 1};" * 10}">' for i in range(1, 16))
    refused("too large", label(dtd + "]>", "&a15;"), RdfFormat.RDF_XML)
    refused("contains itself", label('<!DOCTYPE rdf:RDF [<!ENTITY a "&a;">]>', "&a;"), RdfFormat.RDF_XML)


def test_entities_that_double_without_text_are_harmless() -> None:
    dtd = '<!DOCTYPE rdf:RDF [<!ENTITY a0 "">'
    dtd += "".join(f'<!ENTITY a{i} "{f"&a{i - 1};" * 100}">' for i in range(1, 16))
    assert labels(load(label(dtd + "]>", "x&a15;"), RdfFormat.RDF_XML)) == ["x"]


def test_broken_entity_definitions_do_not_slow_down_loading() -> None:
    refused("", "<!DOCTYPE rdf:RDF [" + '<!ENTITY a "x" ' * 100_000 + "]>" + ROOT + "</rdf:RDF>", RdfFormat.RDF_XML)
    refused("does not end", "<!DOCTYPE rdf:RDF [" + '<!ENTITY a "x">' * 1000 + ROOT + "</rdf:RDF>", RdfFormat.RDF_XML)
    refused("", ROOT + '<rdf:Description rdf:about="' + "&" * 1_000_000 + '"/></rdf:RDF>', RdfFormat.RDF_XML)


def test_many_prefixes_and_invalid_iris_do_not_slow_down_loading() -> None:
    n = 20_000
    prefixes = "".join(f' xmlns:p{i}="http://www.w3.org/1999/02/22-rdf-syntax-ns#"' for i in range(n))
    elements = "".join(f'<rdf:Description p{i}:about="#a {i}"/>' for i in range(n))
    doc = load(ROOT.replace(">", prefixes + ">") + elements + "</rdf:RDF>", RdfFormat.RDF_XML)
    assert len(doc.load_issues) == n
    doc = load("[" + ",\n".join(f'{{"@id":"http://x/m#a {i}","http://x/p":1}}' for i in range(n)) + "]",
               RdfFormat.JSON_LD)
    assert [i.line for i in doc.load_issues] == list(range(1, n + 1))


def test_deep_nesting_is_refused() -> None:
    n = 100_000
    refused("levels deep", ROOT + "<rdf:Description><rdfs:seeAlso>" * n, RdfFormat.RDF_XML)
    refused("levels deep", "<http://x/a> <http://x/p> " + "(" * n, RdfFormat.TURTLE)
    refused("levels deep", "[" * n, RdfFormat.JSON_LD)


def test_brackets_count_only_where_they_are_brackets() -> None:
    many = "[({<<" * 50
    text = f'# {many}\n<http://x/{many}> x:\\( "{many}\\"{many}", """{many}"{many}\n""", \'{many}\', ( [] ) .'
    assert check_turtle_nesting(text) == 2
    check_json_nesting('{"' + many + '\\"' + many + '": [1]}')


def test_a_hundred_levels_are_read_however_little_of_the_stack_is_left() -> None:
    text = "<http://x/a> <http://x/p> " + "[ <http://x/p> " * 100 + "1" + "]" * 100 + " ."

    def with_few_frames_left(levels: int) -> int:
        return with_few_frames_left(levels - 1) if levels else len(load(text, RdfFormat.TURTLE).raw_graph)

    limit = sys.getrecursionlimit()
    assert with_few_frames_left(limit - len(inspect.stack(0)) - 200) == 101
    assert sys.getrecursionlimit() == limit


def test_the_recursion_limit_is_set_back_after_the_last_deep_task() -> None:
    limit = sys.getrecursionlimit()
    inside, leave = threading.Event(), threading.Event()

    def wait() -> None:
        inside.set()
        leave.wait(10)

    other = threading.Thread(target=with_deep_recursion, args=(wait,))
    other.start()
    inside.wait(10)
    with_deep_recursion(lambda: None)
    assert sys.getrecursionlimit() > limit, "the other task still runs"
    leave.set()
    other.join()
    assert sys.getrecursionlimit() == limit


def test_deeply_nested_blank_nodes_have_a_canonical_form() -> None:
    chain = "<http://x/a> <http://x/p> _:b0 .\n" + "".join(
        f"_:b{i} <http://x/p> _:b{i + 1} .\n" for i in range(30_000))
    doc = load(chain, RdfFormat.N_TRIPLES)
    assert len(doc.content_hash()) == 64
    with pytest.raises(ValueError, match="Could not write the document as TURTLE"):
        doc.serialize(RdfFormat.TURTLE)


def test_strange_values_do_not_stop_loading() -> None:
    digits = "9" * 6000
    xsd = "http://www.w3.org/2001/XMLSchema#"
    html = "http://www.w3.org/1999/02/22-rdf-syntax-ns#HTML"
    doc = load(f'<http://x/a> <http://x/p> "P{digits}Y"^^<{xsd}duration>, "P{digits}D"^^<{xsd}dayTimeDuration>,'
               f' "{"<b>" * 50_000}"^^<{html}> .', RdfFormat.TURTLE)
    assert len(doc.load_issues) == 2


def test_unreadable_json_and_strict_mode_keep_their_errors() -> None:
    refused("", '{"@id":', RdfFormat.JSON_LD)
    with pytest.raises(InvalidIriError, match="^Invalid IRIs"):
        load('{"@id":"http://x/a b","http://x/p":1}', RdfFormat.JSON_LD, iri_handling=IriHandling.STRICT)


def test_a_cut_document_is_not_read() -> None:
    whole = label("", "1<![CDATA[x & <y>]]>23")
    assert labels(load(whole, RdfFormat.RDF_XML)) == ["1x & <y>23"]
    for end in range(len(ROOT), len(whole), 7):
        refused("", whole[:end], RdfFormat.RDF_XML)


def test_deeply_nested_response_definitions_of_an_interface_do_no_harm() -> None:
    from alps_api.sisi import run

    doc = PassDocument.create("http://x/m")
    model = doc.create_process_model("M")
    interface = model.create_layer("L").create_subject("I", SubjectKind.INTERFACE)
    n = 100_000
    interface.set_value(Alps.hasSimpleSimInterfaceSubjectResponseDefinition,
                        f"<responseObjects><o><f>{'<b>' * n}A{'</b>' * n}</f></o></responseObjects>")
    assert any("incomplete" in f.message for f in run(model).findings)


def test_external_contexts_are_only_loaded_when_allowed() -> None:
    requests = []
    answers = {"/c": '{"@context":{"p":"http://x/p"}}'}

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self) -> None:
            if self.path == "/c":
                requests.append(self.path)
            body = answers[self.path].encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "application/ld+json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *_args) -> None:
            pass

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        address = f"http://127.0.0.1:{server.server_address[1]}"
        json = f'{{"@context":"{address}/c","@id":"http://x/a","p":"v"}}'
        refused("external context", json, RdfFormat.JSON_LD)
        for context in (f'[{{}},["{address}/c"]]', f'{{"@import":"{address}/c"}}',
                        f'{{"T":{{"@id":"http://x/T","@context":"{address}/c"}}}}'):
            refused("external context", f'{{"@context":{context},"@id":"http://x/a","@type":"T"}}', RdfFormat.JSON_LD)
        assert requests == []
        doc = load(json, RdfFormat.JSON_LD, allow_remote_contexts=True)
        assert len(requests) == 1
        assert '<http://x/p> "v"' in doc.serialize(RdfFormat.N_TRIPLES).decode("utf-8")

        # the same for a document on a server
        answers["/model"] = json
        with pytest.raises(UnreadableDocumentError, match="external context"):
            PassDocument.open(f"{address}/model")
        assert len(requests) == 1
        opened = PassDocument.open(f"{address}/model", allow_remote_contexts=True)
        assert opened.content_hash() == doc.content_hash()
        opened.create_process_model("M")
        assert len(opened.merge_with_stored().merged.process_models) == 1, "merging keeps the choice"
    finally:
        server.shutdown()
        server.server_close()


def test_what_is_saved_can_be_opened_again():
    rdf = "<http://www.w3.org/1999/02/22-rdf-syntax-ns#"
    text = "<http://x/a> <http://x/p> _:b0 .\n" + "".join(
        f"_:b{i} {rdf}first> _:b{i + 1} .\n_:b{i} {rdf}rest> {rdf}nil> .\n" for i in range(150))
    doc = PassDocument.loads(text, RdfFormat.N_TRIPLES, "http://x/m")
    for fmt in RdfFormat:
        try:
            content = doc.serialize(fmt)
        except ValueError as e:
            assert "levels deep" in str(e)
            continue
        assert PassDocument.loads(content, fmt, "http://x/m").content_hash() == doc.content_hash(), fmt
