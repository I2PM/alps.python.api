"""Models on a server, against a small imitation of a triple store (Graph Store Protocol) that can misbehave."""

from __future__ import annotations

import base64
import logging
import random
import threading
import time
from collections.abc import Callable, Iterator
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest

from alps_api import (
    Alps,
    ConcurrentChangeError,
    Credentials,
    HttpLocation,
    Links,
    ModelLocation,
    PassDocument,
    RdfFormat,
    Subject,
    _http,
)

GRAPH = "http://example.org/m?a=b&c#x y"
COMMENT = '<http://example.org/m#Customer> <http://www.w3.org/2000/01/rdf-schema#comment> "other" .'


def nothing() -> None:
    pass


class Server(ThreadingHTTPServer):
    def __init__(self) -> None:
        super().__init__(("127.0.0.1", 0), Handler)
        self.base = f"http://localhost:{self.server_port}"
        self.models: dict[str, list[str]] = {}  # stored models as N-Triples lines, by request target
        self.requests: list[str] = []
        self.etags = False
        self.weak = False
        self.if_match: list[str | None] = []
        self.encodings: list[str | None] = []
        self.login: str | None = None  # the Authorization header it wants
        self.put_status = 204
        self.before_put: Callable[[], None] = nothing
        self.after_put: Callable[[], None] = nothing
        self.rewrites_values = False
        self.fails_after_put = False
        self.plain_files: dict[str, str] = {}
        self.moved_to = self.base
        self.drip = False
        self.problems: list[str] = []

    def etag(self, key: str) -> str:
        return ("W/" if self.weak else "") + f'"{hash(tuple(self.models.get(key, ())))}"'

    def handle_error(self, request, client_address) -> None:  # type: ignore[override]
        if not self.drip:
            super().handle_error(request, client_address)


class Handler(BaseHTTPRequestHandler):
    server: Server
    protocol_version = "HTTP/1.1"

    def log_message(self, format: str, *args: object) -> None:
        pass

    def do_GET(self) -> None:
        self.handle_request()

    def do_PUT(self) -> None:
        self.handle_request()

    def handle_request(self) -> None:
        server, key = self.server, self.path
        body = self.rfile.read(int(self.headers.get("Content-Length", 0)))
        auth = self.headers.get("Authorization")
        server.requests.append(f"{self.command} {key}{'' if auth is None else ' [login]'}")
        server.encodings.append(self.headers.get("Accept-Encoding"))
        if server.drip:
            self.send_response(200)
            self.end_headers()
            for _ in range(100):
                self.wfile.write(b"#")
                time.sleep(0.05)
        elif key.startswith("/moved"):
            self.answer(307, None, "", {"Location": server.moved_to + key[6:]})
        elif server.login is not None and server.login != auth:
            self.answer(401, "text/html", "<html>login</html>")
        elif self.command == "PUT":
            server.before_put()
            expected = self.headers.get("If-Match")
            server.if_match.append(expected)
            if expected is not None and expected != server.etag(key):
                self.answer(412, "text/plain", "changed")
            elif server.put_status != 204:
                self.answer(server.put_status, "text/plain", "disk\nfull")
            else:
                self.put(key, body)
                self.answer(204, None, "")
        elif server.fails_after_put and any(r.startswith("PUT") for r in server.requests):
            self.answer(503, "text/plain", "restarting")
        elif key in server.plain_files:
            self.answer(200, "text/plain; charset=utf-8", server.plain_files[key])
        elif key in server.models:
            lines = list(server.models[key])
            random.shuffle(lines)  # a triple store keeps no order
            headers = {"ETag": server.etag(key)} if server.etags else {}
            self.answer(200, "application/n-triples", "\n".join(lines) + "\n", headers)
        else:
            self.answer(404, "text/plain", "no such graph")

    def answer(self, status: int, kind: str | None, text: str, headers: dict[str, str] | None = None) -> None:
        content = text.encode("utf-8")
        self.send_response(status)
        for name, value in (headers or {}).items():
            self.send_header(name, value)
        if kind is not None:
            self.send_header("Content-Type", kind)
        if status != 204:
            self.send_header("Content-Length", str(len(content)))
        self.end_headers()
        self.wfile.write(content)

    def put(self, key: str, body: bytes) -> None:
        if self.headers.get("Content-Type") != "text/turtle; charset=utf-8":
            self.server.problems.append(f"content type {self.headers.get('Content-Type')}")
        doc = PassDocument._load_quietly(body, RdfFormat.TURTLE, "http://example.org/m")  # its log is not the library's
        lines = doc.serialize(RdfFormat.N_TRIPLES, links=Links.AS_STATED).decode("utf-8").strip()
        if self.server.rewrites_values:  # as Oxigraph does
            lines = lines.replace('"PT0H30M"', '"PT30M"').replace("XMLSchema#positiveInteger", "XMLSchema#integer")
        self.server.models[key] = [line for line in lines.split("\n") if line]
        self.server.after_put()


@pytest.fixture
def server() -> Iterator[Server]:
    server = Server()
    threading.Thread(target=server.serve_forever, kwargs={"poll_interval": 0.01}, daemon=True).start()
    yield server
    server.shutdown()
    server.server_close()
    assert not server.problems


def graph(server: Server, **options) -> HttpLocation:
    return HttpLocation.graph(server.base + "/ds/data", GRAPH, **options)


def store(server: Server) -> PassDocument:
    doc = PassDocument.create("http://example.org/m")
    doc.create_process_model("M").create_layer("L").create_subject("Customer").set_label("Customer", "en")
    doc.save_as(graph(server))
    server.requests.clear()
    return doc


def customer(doc: PassDocument) -> Subject:
    subject = doc.element_by_id("Customer", Subject)
    assert subject is not None
    return subject


def test_opens_edits_and_saves_back(server: Server) -> None:
    first = store(server)
    address = graph(server).name
    assert address == server.base + "/ds/data?graph=http%3A%2F%2Fexample.org%2Fm%3Fa%3Db%26c%23x%20y"
    doc = PassDocument.open(address)  # the address alone, as in a configuration file
    assert doc.content_hash() == first.content_hash()
    doc.save()
    assert len(server.requests) == 1, "nothing to save: no request but the one of open"
    customer(doc).set_label("Client", "en")
    doc.save()
    customer(doc).set_label("Kunde", "de")
    doc.save()
    assert customer(PassDocument.open(address)).labels == {"en": "Client", "de": "Kunde"}


@pytest.mark.parametrize("etags", [False, True])
def test_never_overwrites_the_changes_of_others(server: Server, etags: bool) -> None:
    server.etags = etags
    store(server)
    mine, other = PassDocument.open(graph(server)), PassDocument.open(graph(server))
    customer(other).set_label("Kunde", "de")
    other.save()
    customer(mine).set_label("Client", "en")
    server.requests.clear()
    with pytest.raises(ConcurrentChangeError):
        mine.save()
    assert not [r for r in server.requests if r.startswith("PUT")]
    r = mine.merge_with_stored()
    assert r.clean, r.conflicts
    r.merged.save()
    assert customer(PassDocument.open(graph(server))).labels == {"en": "Client", "de": "Kunde"}


def test_an_etag_closes_the_gap_between_check_and_write(server: Server) -> None:
    server.etags = True
    store(server)
    mine = PassDocument.open(graph(server))
    customer(mine).set_label("Client", "en")
    [key] = server.models
    # someone else saves after the check, right before the write
    server.before_put = lambda: server.models[key].append(COMMENT)
    with pytest.raises(ConcurrentChangeError):
        mine.save()
    assert COMMENT in server.models[key], "the other change is still there"
    server.before_put = nothing
    mine.merge_with_stored().merged.save()
    assert customer(PassDocument.open(graph(server))).label == "Client"


def test_values_rewritten_by_the_server_are_not_a_change(server: Server) -> None:
    server.rewrites_values = True
    store(server)
    doc = PassDocument.open(graph(server))
    duration = Alps.hasSimpleSimDurationMeanValue
    customer(doc).set_value(duration, "PT0H30M", "http://www.w3.org/2001/XMLSchema#dayTimeDuration")
    doc.save()
    assert customer(doc).value(duration) == "PT0H30M", "the document itself stays as it is"
    customer(doc).set_label("Client", "en")
    doc.save()
    assert customer(PassDocument.open(graph(server))).value(duration) == "PT30M"

    # But a change by someone else right after the write is one, and the next save notices it
    [key] = server.models
    server.after_put = lambda: server.models[key].append(COMMENT)
    customer(doc).set_label("Buyer", "en")
    doc.save()
    server.after_put = nothing
    customer(doc).set_label("Kunde", "de")
    with pytest.raises(ConcurrentChangeError):
        doc.save()
    doc.merge_with_stored().merged.save()
    assert "#comment" in "\n".join(server.models[key])


def test_missing_and_deleted_models(server: Server) -> None:
    with pytest.raises(FileNotFoundError, match="no model at this address"):
        PassDocument.open(graph(server))
    store(server)
    doc = PassDocument.open(graph(server))
    customer(doc).set_label("Client", "en")
    server.models.clear()
    with pytest.raises(ConcurrentChangeError):
        doc.save()
    with pytest.raises(FileNotFoundError):
        doc.merge_with_stored()
    assert doc.location is not None
    doc.save_as(doc.location)
    assert customer(PassDocument.open(graph(server))).label == "Client"


def test_logins_are_sent_and_protected(server: Server) -> None:
    store(server)
    server.login = login = "Basic " + base64.b64encode("müller:geheim".encode()).decode()
    with pytest.raises(OSError, match="login.*401"):
        PassDocument.open(graph(server))
    known = graph(server, credentials=Credentials.basic("müller", "geheim"))
    doc = PassDocument.open(known)
    customer(doc).set_label("Client", "en")
    doc.save()
    with pytest.raises(OSError, match="login") as wrong:
        PassDocument.open(graph(server, credentials=Credentials.bearer("secret-token")))
    assert "secret-token" not in str(wrong.value)
    for shown in (repr(known), str(known), repr(known.credentials)):
        assert "geheim" not in shown and login[6:] not in shown

    # Asked for once for every reading and saving, so a token can be renewed
    asked = []

    def renew() -> str:
        asked.append(1)
        return login

    renewed = PassDocument.open(graph(server, credentials=renew))
    customer(renewed).set_label("Kunde", "de")
    renewed.save()
    assert len(asked) == 2

    # Never over plain HTTP to another computer, and not in an address
    elsewhere = HttpLocation("http://models.example.org/m.ttl", credentials=Credentials.bearer("t"))
    with pytest.raises(OSError, match="plain HTTP"):
        PassDocument.open(elsewhere)
    for address in ("https://user:geheim@example.org/m.ttl", "https://user:gehe im@example.org/m.ttl",
                    "https://user:gehe/im@example.org/m.ttl", "https://user:gehe#im@example.org/m.ttl",
                    "https:/user:geheim@example.org/m.ttl"):
        for refuse in (ModelLocation.of, HttpLocation, lambda a: HttpLocation.graph(a, "http://x/y")):
            with pytest.raises(ValueError) as in_address:
                refuse(address)
            assert "gehe" not in everything_said(in_address.value)
    with pytest.raises(ValueError, match="colon"):
        Credentials.basic("a:b", "c")


def everything_said(error: BaseException | None) -> str:
    """The messages of an error and of the errors behind it."""
    said = ""
    while error is not None:
        said += f"{error!r} {error}\n"
        error = error.__cause__ or error.__context__
    return said


def test_redirects_are_followed_only_without_login(server: Server) -> None:
    store(server)
    moved = server.base + "/moved" + graph(server).name[len(server.base):]
    assert customer(PassDocument.open(moved)).label == "Customer"
    server.requests.clear()
    with pytest.raises(OSError, match="another address"):
        PassDocument.open(HttpLocation(moved, credentials=Credentials.bearer("t")))
    assert len(server.requests) == 1
    # Writing is never redirected
    doc = PassDocument.open(moved)
    customer(doc).set_label("Client", "en")
    with pytest.raises(OSError, match="another address"):
        doc.save()
    assert doc.has_unsaved_changes


def test_server_errors_are_explained(server: Server) -> None:
    store(server)
    doc = PassDocument.open(graph(server))
    customer(doc).set_label("Client", "en")
    server.put_status = 500
    with pytest.raises(OSError, match="HTTP 500.*disk full$"):
        doc.save()
    assert doc.has_unsaved_changes
    server.put_status = 204
    doc.save()
    assert not doc.has_unsaved_changes
    server.plain_files["/page"] = "<html><body>Welcome</body></html>"
    with pytest.raises((OSError, ValueError)):
        PassDocument.open(server.base + "/page")
    server.shutdown()
    server.server_close()
    with pytest.raises(OSError, match="^No answer from "):
        PassDocument.open(graph(server))


def test_reads_model_files_from_any_server(server: Server) -> None:
    # Servers of plain files send "text/plain": the name tells the format, as for a file
    doc = store(server)
    for name in ("/a/model.ttl", "/a/model.owl", "/a/model.nt", "/a/model.jsonld"):
        fmt = RdfFormat.from_file_name(name)
        assert fmt is not None
        server.plain_files[name + "?raw=1"] = doc.serialize(fmt).decode("utf-8")
        assert PassDocument.open(server.base + name + "?raw=1").content_hash() == doc.content_hash(), name
    assert HttpLocation("https://example.org/model.owl").format is RdfFormat.RDF_XML
    assert HttpLocation("https://example.org/model.ttl").format is RdfFormat.CANONICAL_TURTLE
    assert HttpLocation.graph("https://example.org/data.owl", "http://x/y").format is RdfFormat.CANONICAL_TURTLE
    assert graph(server, fmt=RdfFormat.N_TRIPLES).format is RdfFormat.N_TRIPLES
    assert HttpLocation.graph("https://example.org/sparql?ds=1", "http://x/y").name.endswith(
        "/sparql?ds=1&graph=http%3A%2F%2Fx%2Fy")
    for bad in ("https://", "https:///m.ttl", "https://example.org/a b", "https://example.org/m#part",
                "ftp://example.org/m", "https://example.org/a\n", "https://example.org:99999/", "https://example.org/%zz"):
        with pytest.raises(ValueError):
            HttpLocation(bad)


# ---------------------------------------------------------------- beyond the Java tests

def test_the_whole_request_has_a_time_limit(server: Server, monkeypatch: pytest.MonkeyPatch) -> None:
    # A server that sends a byte now and then: a socket's own timeout would start again with each
    server.drip = True
    monkeypatch.setattr(_http, "TIMEOUT", 0.5)
    started = time.monotonic()
    with pytest.raises(OSError, match="No answer from .*within 0.5 seconds"):
        PassDocument.open(graph(server))
    assert time.monotonic() - started < 3


def test_a_failure_while_reading_back_is_not_a_failed_save(server: Server) -> None:
    store(server)
    doc = PassDocument.open(graph(server))
    customer(doc).set_label("Client", "en")
    server.fails_after_put = True
    doc.save()
    assert not doc.has_unsaved_changes
    server.fails_after_put = False
    customer(doc).set_label("Kunde", "de")
    doc.save()


def test_only_strong_etags_are_sent_back(server: Server) -> None:
    server.etags = True
    for weak in (False, True):
        server.weak = weak
        store(server)
        doc = PassDocument.open(graph(server))
        customer(doc).set_label("Client", "en")
        server.if_match.clear()
        doc.save()
        [sent] = server.if_match
        assert (sent is None) == weak


def test_logins_do_not_pass_a_proxy_on_the_way_to_this_computer(
        server: Server, monkeypatch: pytest.MonkeyPatch) -> None:
    store(server)
    for name in ("no_proxy", "NO_PROXY"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("http_proxy", "http://127.0.0.1:1")
    PassDocument.open(graph(server, credentials=Credentials.bearer("t")))
    # another computer's address does go through the proxy, here to our own server
    monkeypatch.setenv("http_proxy", server.base)
    server.requests.clear()
    with pytest.raises(FileNotFoundError):
        PassDocument.open("http://models.example.org/m.ttl")
    assert server.requests == ["GET http://models.example.org/m.ttl"]


@pytest.mark.parametrize("target", ["ftp://example.org", "http://user:pw@localhost", "file:///c:"])
def test_redirects_to_other_kinds_of_addresses_are_not_followed(server: Server, target: str) -> None:
    server.moved_to = target
    with pytest.raises(OSError, match="another address"):
        PassDocument.open(server.base + "/moved/m.ttl")


def test_redirects_never_lead_from_https_to_http() -> None:
    from email.message import Message

    headers = Message()
    headers["Location"] = "http://example.org/m"
    answer = _http.Response(302, headers, b"")
    assert _http._redirect("https://example.org/", answer) is None
    assert _http._redirect("http://example.org/", answer) == "http://example.org/m"


def test_redirects_in_a_circle_end(server: Server) -> None:
    server.moved_to = server.base + "/moved"
    with pytest.raises(OSError, match="another address"):
        PassDocument.open(server.base + "/moved/m.ttl")
    assert len(server.requests) == 6


def test_credentials_that_cannot_be_sent_are_not_shown(server: Server) -> None:
    with pytest.raises(ValueError) as fixed:
        Credentials.bearer("secret\n")  # for example read from a file
    with pytest.raises(ValueError) as own:
        PassDocument.open(graph(server, credentials=lambda: "Bearer secret\n"))
    assert "secret" not in everything_said(fixed.value) + everything_said(own.value)
    with pytest.raises(TypeError) as text:
        graph(server, credentials="secret")
    assert "secret" not in str(text.value)
    assert not server.requests


def test_addresses_with_other_characters(server: Server) -> None:
    doc = store(server)
    server.plain_files["/modell-%C3%A4%20b.ttl"] = doc.serialize(RdfFormat.TURTLE).decode("utf-8")
    assert PassDocument.open(server.base + "/modell-ä%20b.ttl").content_hash() == doc.content_hash()


def test_models_without_canonical_form(server: Server) -> None:
    # A blank node with two parents has no content hash: the bytes are the revision
    text = "_:b <http://x/p> <http://x/o> .\n<http://x/1> <http://x/p> _:b .\n<http://x/2> <http://x/p> _:b .\n"
    server.plain_files["/m.nt"] = text
    assert HttpLocation(server.base + "/m.nt").read().revision.startswith("bytes:")


def test_load_issues_are_logged_once(server: Server, caplog: pytest.LogCaptureFixture) -> None:
    server.rewrites_values = True  # so that saving compares without values too
    doc = store(server)
    duration = "http://www.w3.org/2001/XMLSchema#dayTimeDuration"
    customer(doc).set_value("http://example.org/p", "P1DT", duration)  # invalid
    customer(doc).set_value("http://example.org/q", "PT0H30M", duration)
    doc.save()
    caplog.clear()
    caplog.set_level(logging.WARNING, logger="alps_api")
    issues: list = []
    doc = PassDocument.open(graph(server), on_issue=issues.append)
    assert len(issues) == len(caplog.records) == 1
    customer(doc).set_label("Client", "en")
    customer(doc).set_value("http://example.org/q", "PT0H30M", duration)
    doc.save()
    assert doc.merge_with_stored().clean
    assert len(issues) == len(caplog.records) == 1


def test_no_compressed_answers(server: Server) -> None:
    store(server)
    doc = PassDocument.open(graph(server))
    customer(doc).set_label("Client", "en")
    doc.save()
    assert set(server.encodings) == {"identity"}


def test_mistyped_web_addresses_are_not_file_names() -> None:
    for text in ("https:/example.org/m.ttl", "HTTP:/example.org/m.ttl", "http:example.org/m.ttl", "https:"):
        with pytest.raises(ValueError, match="Not a valid http.* address") as refused:
            ModelLocation.of(text)
        assert text in str(refused.value)
        with pytest.raises(ValueError, match="Not a valid http.* address"):
            PassDocument.open(text)


def test_a_redirect_target_with_a_password_is_not_shown():
    from email.message import Message
    from types import SimpleNamespace
    from alps_api import http_location
    for target, shown in (("https://user:geheim@example.org/m", False), ("https://example.org/m", True)):
        headers = Message()
        headers["Location"] = target
        error = http_location._failure("read", "https://a/b", SimpleNamespace(status=307, headers=headers, body=b""))
        assert "geheim" not in str(error)
        assert (target in str(error)) is shown
