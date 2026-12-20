"""The command line: python -m alps_api convert|hash ..."""

from __future__ import annotations

import io
import subprocess
import sys
from pathlib import Path

from alps_api import PassDocument, RdfFormat
from alps_api.cli import run


def call(*args: str) -> tuple[int, str, str]:
    out, err = io.StringIO(), io.StringIO()
    code = run(list(args), out, err)
    return code, out.getvalue(), err.getvalue()


def test_converts_and_hashes(tmp_path: Path) -> None:
    owl = tmp_path / "m.owl"
    doc = PassDocument.create("http://example.org/m")
    doc.create_process_model("M").create_layer("L").create_subject("S").set_label("Customer", "en")
    doc.save(owl)

    ttl = tmp_path / "m.ttl"
    assert call("convert", str(owl), str(ttl), "--format", "canonical")[0] == 0
    canonical = ttl.read_bytes().decode("utf-8")
    assert canonical.startswith("@prefix : <http://example.org/m#> ."), canonical
    assert call("convert", str(owl), "-", "--format", "canonical")[1] == canonical

    jsonld = tmp_path / "back.jsonld"
    assert call("convert", str(ttl), str(jsonld))[0] == 0
    code, out, _ = call("hash", str(owl), str(jsonld))
    assert code == 0
    lines = out.strip().splitlines()
    assert lines[0] == f"{doc.content_hash()}  {owl}"
    assert lines[1] == f"{doc.content_hash()}  {jsonld}", "same model, same hash"


def test_reports_wrong_calls_and_missing_files(tmp_path: Path) -> None:
    assert call()[0] == 2
    assert call("convert", "only-one")[0] == 2
    assert call("convert", "a.owl", "-")[0] == 2, "the console needs a format"
    assert call("convert", "a.owl", "b.xyz")[0] == 2
    assert call("convert", "a.owl", "b.ttl", "--format")[0] == 2
    assert call("convert", "a.owl", "b.ttl", "--format", "xyz")[0] == 2
    assert call("convert", "a.owl", "b.ttl", "--frobnicate")[0] == 2
    assert call("frobnicate")[0] == 2
    code, _, err = call("hash", str(tmp_path / "missing.owl"))
    assert code == 1
    assert err.startswith("Error: "), err
    code, out, _ = call("--help")
    assert code == 0 and out.startswith("Usage:")


def test_module_writes_the_exact_bytes_to_the_console(tmp_path: Path) -> None:
    ttl = tmp_path / "m.ttl"
    doc = PassDocument.create("http://example.org/m")
    doc.create_process_model("M").set_label("Kunde \u00fc", "de")
    doc.save(ttl)
    result = subprocess.run([sys.executable, "-m", "alps_api", "convert", str(ttl), "-", "--format", "canonical"],
                            capture_output=True, check=False)
    assert result.returncode == 0, result.stderr
    assert result.stdout == doc.serialize(RdfFormat.CANONICAL_TURTLE)
    hashed = subprocess.run([sys.executable, "-m", "alps_api", "hash", str(ttl)], capture_output=True, check=False)
    assert hashed.stdout == f"{doc.content_hash()}  {ttl}\n".encode(), "line feeds on every system"
    wrong = subprocess.run([sys.executable, "-m", "alps_api"], capture_output=True, check=False)
    assert wrong.returncode == 2
    assert wrong.stderr.startswith(b"Usage:\n  convert")
