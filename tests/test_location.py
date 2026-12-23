"""Opening a model from a location and saving it back (alps.conformance design/remote-storage.md, section 4)."""

from __future__ import annotations

from pathlib import Path

import pytest
from rdflib import Literal, URIRef

from alps_api import (
    ConcurrentChangeError,
    FileLocation,
    InvalidIriError,
    IriHandling,
    Links,
    ModelLocation,
    PassDocument,
    RdfFormat,
    StandardPass,
    StateKind,
    StoredModel,
    Subject,
    ValidationOptions,
)


@pytest.fixture
def file(tmp_path: Path) -> Path:
    path = tmp_path / "model.ttl"
    doc = PassDocument.create("http://example.org/m")
    subject = doc.create_process_model("M").create_layer("L").create_subject("Customer")
    subject.set_label("Customer", "en")
    doc.save_as(FileLocation(path))
    return path


def customer(doc: PassDocument) -> Subject:
    subject = doc.element_by_id("Customer", Subject)
    assert subject is not None
    return subject


def test_opens_edits_and_saves_back(file: Path) -> None:
    doc = PassDocument.open(str(file))
    assert doc.location is not None and doc.location.name == str(file)
    assert not doc.has_unsaved_changes
    customer(doc).set_label("Client", "en")
    assert doc.has_unsaved_changes
    doc.save()
    assert not doc.has_unsaved_changes
    customer(doc).set_label("Kunde", "de")
    doc.save()  # a second save knows its own first one
    again = PassDocument.open(file.as_uri())
    assert customer(again).label == "Client"
    assert customer(again).labels["de"] == "Kunde"
    assert file.read_bytes().startswith(b"@prefix : <http://example.org/m#> ."), ".ttl is canonical Turtle"


def test_saving_without_changes_leaves_the_file_alone(file: Path) -> None:
    # Written by another tool: not the text this library would write
    foreign = b"# a comment\n" + file.read_bytes()
    file.write_bytes(foreign)
    doc = PassDocument.open(file)
    doc.validate()
    doc.save()
    assert file.read_bytes() == foreign
    # Not even a change by someone else is a problem then
    file.write_bytes(foreign + b"# more\n")
    doc.save()
    assert file.read_bytes() == foreign + b"# more\n"


def test_never_overwrites_the_changes_of_others(file: Path) -> None:
    mine = PassDocument.open(file)
    other = PassDocument.open(file)
    customer(other).set_label("Kunde", "de")
    other.save()
    stored = file.read_bytes()

    customer(mine).set_label("Client", "en")
    with pytest.raises(ConcurrentChangeError, match="was changed by someone else"):
        mine.save()
    assert file.read_bytes() == stored, "nothing written"
    assert mine.has_unsaved_changes

    # Merge both, and save the result
    r = mine.merge_with_stored()
    assert r.clean, r.conflicts
    assert customer(PassDocument.load(file)).labels["en"] == "Customer", "merging does not save"
    assert r.merged.has_unsaved_changes
    r.merged.save()
    again = PassDocument.open(file)
    assert customer(again).labels == {"en": "Client", "de": "Kunde"}
    with pytest.raises(ConcurrentChangeError):
        mine.save()  # mine itself still has the old base


def test_the_base_of_a_merge_is_the_last_saved_state(file: Path) -> None:
    mine = PassDocument.open(file)
    customer(mine).set_label("Client", "en")
    mine.save()
    other = PassDocument.open(file)
    customer(other).set_label("Buyer", "en")
    other.save()
    customer(mine).set_label("Kunde", "de")
    r = mine.merge_with_stored()
    assert r.clean, r.conflicts
    assert customer(r.merged).labels["en"] == "Buyer", "mine changed the English label before its last save"


def test_colliding_changes_are_reported(file: Path) -> None:
    mine = PassDocument.open(file)
    other = PassDocument.open(file)
    customer(other).set_label("Buyer", "en")
    other.save()
    customer(mine).set_label("Client", "en")
    conflicts = mine.merge_with_stored().conflicts
    assert len(conflicts) == 1, conflicts
    assert conflicts[0].text.endswith('| ours: "Client"@en | theirs: "Buyer"@en')
    # Or overwrite on purpose
    assert mine.location is not None
    mine.save_as(mine.location)
    assert customer(PassDocument.load(file)).label == "Client"


def test_a_deleted_model_is_a_change_too(file: Path) -> None:
    doc = PassDocument.open(file)
    customer(doc).set_label("Client", "en")
    file.unlink()
    with pytest.raises(ConcurrentChangeError):
        doc.save()
    with pytest.raises(FileNotFoundError):
        doc.merge_with_stored()
    assert not file.exists()
    assert doc.location is not None
    doc.save_as(doc.location)
    assert file.exists()
    with pytest.raises(FileNotFoundError):
        PassDocument.open(file.with_name("missing.ttl"))


def test_save_as_moves_the_document(file: Path) -> None:
    doc = PassDocument.open(file)
    owl = file.with_name("model.owl")
    doc.save_as(owl)
    assert doc.location == FileLocation(owl)
    before = file.read_bytes()
    customer(doc).set_label("Client", "en")
    doc.save()
    assert file.read_bytes() == before
    assert b"Client" in owl.read_bytes()
    # A named format wins over the extension, also for files without one
    plain = FileLocation(file.with_name("model"), RdfFormat.N_TRIPLES)
    doc.save_as(plain)
    assert PassDocument.open(plain).content_hash() == doc.content_hash()
    odd = FileLocation(file.with_name("turtle.owl"), RdfFormat.TURTLE)
    doc.save_as(odd)
    assert PassDocument.open(odd).content_hash() == doc.content_hash(), "read as it was written"
    # RDF/XML and JSON-LD are told apart by content
    doc.save(odd.path, RdfFormat.JSON_LD)
    assert PassDocument.open(FileLocation(odd.path, RdfFormat.RDF_XML)).content_hash() == doc.content_hash()
    doc.save_as(plain)
    with pytest.raises(ValueError, match="Cannot tell the format"):
        doc.save_as(str(file.with_name("other")))
    assert doc.location == plain, "a failed save_as changes nothing"


def test_documents_without_location(file: Path) -> None:
    for doc in (PassDocument.create("http://example.org/m"), PassDocument.load(file)):
        assert doc.location is None
        assert doc.has_unsaved_changes
        with pytest.raises(ValueError, match="no location"):
            doc.save()
        with pytest.raises(ValueError, match="no location"):
            doc.merge_with_stored()
    opened = PassDocument.open(file)
    customer(opened).set_label("Client", "en")
    opened.save(file.with_name("copy.ttl"))
    assert opened.has_unsaved_changes, "save(path) writes a copy; the document stays where it was"
    for text in ("https://example.org/model", "HTTP://example.org/model"):
        with pytest.raises(ValueError, match="not supported yet"):
            ModelLocation.of(text)


def test_validation_can_refuse_saving(file: Path) -> None:
    doc = PassDocument.open(file)
    doc.validation_options = ValidationOptions(validate_on_save=True, reject_save_with_errors=True)
    before = file.read_bytes()
    send = customer(doc).create_base_behavior("SBD").create_state("Send", StateKind.SEND)
    send.is_end_state = True  # a send state must not be an end state
    with pytest.raises(ValueError, match="Not saved"):
        doc.save()
    assert file.read_bytes() == before
    assert doc.has_unsaved_changes


def test_strict_handling_is_kept_for_merges(file: Path) -> None:
    # Loaded strictly, then given a location: a merge refuses invalid IRIs of the stored model as well
    doc = PassDocument.load(file, iri_handling=IriHandling.STRICT)
    owl = file.with_name("model.owl")
    doc.save_as(owl)
    text = owl.read_bytes()
    broken = text.replace(b'#Customer"', b'#My Customer"')
    assert broken != text
    owl.write_bytes(broken)
    with pytest.raises(InvalidIriError):
        doc.merge_with_stored()
    PassDocument.open(owl)  # repaired by default


class Memory(ModelLocation):
    """A program's own storage: here a variable with a counter."""

    name = "memory"
    format = RdfFormat.JSON_LD

    def __init__(self) -> None:
        self.content = b""
        self.version = 1

    def read(self) -> StoredModel:
        return StoredModel(self.content, RdfFormat.JSON_LD, "http://example.org/m", f"v{self.version}")

    def write(self, content: bytes, expected_revision: str | None) -> str:
        if expected_revision is not None and expected_revision != f"v{self.version}":
            raise ConcurrentChangeError(self.name)
        self.content = content
        self.version += 1
        return f"v{self.version}"


def test_own_kinds_of_storage(file: Path) -> None:
    memory = Memory()
    doc = PassDocument.open(file)
    content_hash = doc.content_hash()
    doc.save_as(memory)
    assert memory.content.strip().startswith((b"{", b"["))
    a = PassDocument.open(memory)
    assert a.content_hash() == content_hash, "the same model, wherever it is stored"
    customer(a).set_label("Client", "en")
    a.save()
    customer(doc).set_label("Kunde", "de")
    with pytest.raises(ConcurrentChangeError):
        doc.save()
    doc.merge_with_stored().merged.save()
    assert customer(PassDocument.open(memory)).labels == {"en": "Client", "de": "Kunde"}


# ---------------------------------------------------------------- beyond the Java tests

def test_format_and_links_need_a_path(file: Path) -> None:
    doc = PassDocument.open(file)
    with pytest.raises(ValueError, match="need a path"):
        doc.save(fmt=RdfFormat.TURTLE)  # type: ignore[call-overload]
    with pytest.raises(ValueError, match="need a path"):
        doc.save(links=Links.AS_STATED)  # type: ignore[call-overload]


def replace_label(doc: PassDocument, old: Literal, new: Literal) -> None:
    """Replaces a label directly in the raw graph; the number of statements stays the same."""
    [(s, p, o)] = [t for t in doc.raw_graph if t[2] == old and t[1] == URIRef(StandardPass.hasModelComponentLabel)]
    doc.raw_graph.remove((s, p, o))
    doc.raw_graph.add((s, p, new))


def test_statements_replaced_in_the_raw_graph_are_saved(file: Path) -> None:
    doc = PassDocument.open(file)
    assert customer(doc).label == "Customer"  # the inferences are computed
    replace_label(doc, Literal("Customer", lang="en"), Literal("Client", lang="en"))
    assert doc.has_unsaved_changes
    doc.save()
    assert not doc.has_unsaved_changes
    assert customer(doc).label == "Client"
    assert customer(PassDocument.open(file)).labels == {"en": "Client"}
    # also after a save, and if only the case of the language tag changes, which rdflib's literals ignore
    replace_label(doc, Literal("Client", lang="en"), Literal("Client", lang="EN"))
    assert doc.has_unsaved_changes


def test_replaced_statements_are_validated_again(file: Path) -> None:
    doc = PassDocument.open(file)
    sbd = customer(doc).create_base_behavior("SBD")
    send, done = sbd.create_state("Send", StateKind.SEND), sbd.create_state("Done", StateKind.DO)
    done.is_end_state = True
    doc.save()
    doc.validation_options = ValidationOptions(validate_on_save=True, reject_save_with_errors=True)
    assert doc.validate().conforms
    # the end state moves to the send state, which must not be one
    for t in [t for t in doc.raw_graph if t[0] == done.node and str(t[2]) == StandardPass.EndState]:
        doc.raw_graph.remove(t)
        doc.raw_graph.add((send.node, t[1], t[2]))
    before = file.read_bytes()
    with pytest.raises(ValueError, match="Not saved"):
        doc.save()
    assert file.read_bytes() == before


@pytest.mark.parametrize("missing", [None, ""])
def test_a_location_without_revision_is_an_error(file: Path, missing: str | None) -> None:
    class Careless(Memory):
        def read(self) -> StoredModel:
            return StoredModel(self.content, RdfFormat.JSON_LD, "http://example.org/m", missing)  # type: ignore[arg-type]

        def write(self, content: bytes, expected_revision: str | None) -> str:
            super().write(content, expected_revision)
            return missing  # type: ignore[return-value]

    careless = Careless()
    doc = PassDocument.open(file)
    with pytest.raises(ValueError, match="gave no revision: memory"):
        doc.save_as(careless)
    assert doc.location == FileLocation(file)
    with pytest.raises(ValueError, match="gave no revision: memory"):
        PassDocument.open(careless)


def test_relative_paths_do_not_follow_the_current_directory(file: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.chdir(file.parent)
    doc = PassDocument.open("model.ttl")
    elsewhere = file.parent / "elsewhere"
    elsewhere.mkdir()
    monkeypatch.chdir(elsewhere)
    customer(doc).set_label("Client", "en")
    doc.save()
    assert doc.merge_with_stored().clean
    assert doc.location is not None and doc.location.name == "model.ttl"
    assert customer(PassDocument.load(file)).label == "Client"
    assert not list(elsewhere.iterdir())
    assert doc.location != FileLocation("model.ttl"), "another file by now"


def test_file_uris(tmp_path: Path) -> None:
    path = tmp_path / "mein Modell ä#1.ttl"
    assert ModelLocation.of(path.as_uri()) == FileLocation(path)
    assert ModelLocation.of("FILE" + path.as_uri()[4:]) == FileLocation(path)
    for text in ("file:model.ttl", "file:///model.ttl?x", "file:///model.ttl#x"):
        with pytest.raises(ValueError, match="Not the URI of a file"):
            ModelLocation.of(text)


def test_merging_keeps_the_options_but_reports_nothing(file: Path) -> None:
    issues: list = []
    reports: list = []
    options = ValidationOptions(validate_on_load=True, on_report=reports.append)
    text = file.read_text(encoding="utf-8")
    file.write_text(text + ':Customer :size "x"^^<http://www.w3.org/2001/XMLSchema#integer> .\n', encoding="utf-8")
    mine = PassDocument.open(file, on_issue=issues.append, validation=options)
    assert (len(issues), len(reports)) == (1, 1)
    merged = mine.merge_with_stored().merged
    assert (len(issues), len(reports)) == (1, 1)
    assert merged.validation_options is options
    assert merged.location is mine.location


def test_merging_stays_strict(data: Path, tmp_path: Path) -> None:
    path = tmp_path / "model.owl"
    doc = PassDocument.create("http://example.org/m")
    doc.create_process_model("M")
    doc.save(path)
    strict = PassDocument.open(path, iri_handling=IriHandling.STRICT)
    tolerant = PassDocument.open(path)
    path.write_bytes((data / "invalid-iris.owl").read_bytes())
    with pytest.raises(InvalidIriError):
        strict.merge_with_stored()
    tolerant.merge_with_stored()
