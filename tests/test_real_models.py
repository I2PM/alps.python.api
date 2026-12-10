"""Real models: every readable file in a folder loads, and all typed properties can be read.

Enable with the environment variable ALPS_REAL_MODELS (folders separated by the OS path separator, ';' on
Windows). To compare with alps.java.api on the same folders, use tools/compare_with_java.py.
"""

from __future__ import annotations

import os
from pathlib import Path

import pytest
from conformance import model_files

from alps_api import PassDocument, UnreadableDocumentError

SUFFIXES = {".owl", ".rdf", ".xml", ".ttl", ".nt", ".jsonld", ".json"}
FOLDERS = [Path(p) for p in os.environ.get("ALPS_REAL_MODELS", "").split(os.pathsep) if p]
FILES = sorted(f for folder in FOLDERS for f in folder.rglob("*") if f.suffix.lower() in SUFFIXES and f.is_file())


@pytest.mark.skipif(not FOLDERS, reason="set ALPS_REAL_MODELS to run")
@pytest.mark.parametrize("file", FILES, ids=[f.name for f in FILES])
def test_real_model(file: Path) -> None:
    try:
        doc = PassDocument.load(file)
    except UnreadableDocumentError:
        pytest.skip("not a readable RDF document")
    model_files(file)  # reads, validates, takes snapshots and simulates everything
    for model in doc.process_models:
        assert model.elements(), f"{model.iri} contains nothing"
