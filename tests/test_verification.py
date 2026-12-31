"""What the shared cases (test_verification_cases.py) do not cover: choosing models, wrong arguments, JSON and the
command line."""

from __future__ import annotations

import io
import json
import subprocess
import sys
from pathlib import Path

import pytest

from alps_api import PassDocument, RdfFormat, verification
from alps_api.verification import Mode, Result, Severity
from alps_api.verification.__main__ import run

PREFIXES = """\
@prefix s: <http://www.i2pm.net/standard-pass-ont#> .
@prefix a: <http://www.imi.kit.edu/abstract-pass-ont#> .
@prefix rdfs: <http://www.w3.org/2000/01/rdf-schema#> .
@prefix x: <http://example.org/x#> .
@prefix y: <http://example.org/y#> .
"""
# A must be followed by B
SPECIFICATION = """\
x:X a s:PASSProcessModel ; s:hasModelComponentLabel "Rules"@en ; s:contains x:P .
x:P a a:AbstractSubject ; s:containsBaseBehavior x:PB .
x:PB a s:SubjectBaseBehavior ; s:contains x:A , x:B , x:t .
x:A a a:GeneralAbstractState .
x:B a a:GeneralAbstractState .
x:t a s:DoTransition ; s:hasSourceState x:A ; s:hasTargetState x:B .
"""
IMPLEMENTATION = """\
y:Y a s:PASSProcessModel ; s:contains y:P .
y:P a s:FullySpecifiedSubject ; a:implements x:P ; s:containsBaseBehavior y:PB .
y:PB a s:SubjectBaseBehavior ; s:hasInitialState y:A ; s:contains y:A , y:B , y:C , y:t , y:u .
y:A a s:DoState ; a:implements x:A .
y:B a s:DoState , s:EndState ; a:implements x:B .
y:C a s:DoState , s:EndState .
y:t a s:DoTransition ; a:implements x:t ; s:hasSourceState y:A ; s:hasTargetState y:B .
"""
# another way out of A, which ends without B
WAY_OUT = "y:u a s:DoTransition ; s:hasSourceState y:A ; s:hasTargetState y:C .\n"
DANGLING = "y:C a:implements x:Missing .\n"


def _load(*parts: str) -> PassDocument:
    return PassDocument.loads(PREFIXES + "".join(parts), RdfFormat.TURTLE, "http://example.org/base")


@pytest.fixture
def files(tmp_path: Path) -> dict[str, str]:
    texts = {"spec": [SPECIFICATION], "other": ["@prefix x: <http://example.org/w#> .\n", SPECIFICATION],
             "good": [IMPLEMENTATION], "bad": [IMPLEMENTATION, WAY_OUT], "both": [SPECIFICATION, IMPLEMENTATION],
             "unclear": [IMPLEMENTATION, "y:v a s:DoTransition ; s:hasSourceState y:A .\ny:PB s:contains y:v .\n"],
             "broken": ["this is no Turtle"]}
    for name, parts in texts.items():
        (tmp_path / f"{name}.ttl").write_text(PREFIXES + "".join(parts), encoding="utf-8")
    return {name: str(tmp_path / f"{name}.ttl") for name in texts}


def _run(*args: str) -> tuple[int, str, str]:
    out, err = io.StringIO(), io.StringIO()
    code = run(list(args), out, err)
    return code, out.getvalue(), err.getvalue()


# -------------------------------------------------------------------- choose

def test_choose() -> None:
    only = _load(SPECIFICATION)
    model = only.process_models[0]
    assert verification.choose(only) == model
    for name in ("http://example.org/x#X", "Rules"):
        assert verification.choose(only, name) == model
    both = _load(SPECIFICATION, IMPLEMENTATION)
    assert verification.choose(both, "http://example.org/y#Y").iri == "http://example.org/y#Y"
    held = '; the file holds: ["Rules" <http://example.org/x#X>, "Y" <http://example.org/y#Y>]'
    with pytest.raises(ValueError) as several:
        verification.choose(both)
    assert str(several.value) == "Several process models, name one" + held
    with pytest.raises(ValueError) as none:
        verification.choose(both, "Z")
    assert str(none.value) == "No such process model" + held


# -------------------------------------------------------------------- verify

def test_valid_and_not_valid() -> None:
    spec = verification.choose(_load(SPECIFICATION))
    assert verification.verify(spec, verification.choose(_load(IMPLEMENTATION))).result is Result.VALID
    report = verification.verify(spec, verification.choose(_load(IMPLEMENTATION, WAY_OUT)))
    assert report.result is Result.NOT_VALID
    finding, = report.findings_of(Severity.ERROR)
    assert (finding.rule, finding.path) == ("B7", ("A", "C"))
    assert finding.in_implementation is not None and finding.in_implementation.iri == "http://example.org/y#A"


def test_both_models_in_one_document() -> None:
    document = _load(SPECIFICATION, IMPLEMENTATION)
    x, y = (verification.choose(document, f"http://example.org/{m}") for m in ("x#X", "y#Y"))
    assert verification.verify(x, y).result is Result.VALID


def test_mode() -> None:
    spec = verification.choose(_load(SPECIFICATION))
    model = verification.choose(_load(IMPLEMENTATION, DANGLING))
    assert verification.verify(spec, model).result is Result.VALID
    assert verification.verify(spec, model, Mode.STRICT).result is Result.NOT_VALID


def test_wrong_arguments() -> None:
    spec = verification.choose(_load(SPECIFICATION))
    model = verification.choose(_load(IMPLEMENTATION))
    with pytest.raises(ValueError, match="^No such layer: Winter$"):
        verification.verify(spec, model, without_layers=["Winter"])
    with pytest.raises(ValueError, match="^The same model is given twice: http://example.org/x#X$"):
        verification.verify(spec, spec)
    with pytest.raises(ValueError, match="^No specification is given$"):
        verification.verify_all([], model)
    with pytest.raises(TypeError):
        verification.verify(spec, model, without_layers="Winter")


def test_documents_stay_unchanged() -> None:
    # the transition without a target gets a placeholder, but only in a copy
    spec = _load(SPECIFICATION, "x:open a s:DoTransition ; s:hasSourceState x:B .\nx:PB s:contains x:open .\n")
    model = _load(IMPLEMENTATION)
    before = spec.content_hash(), model.content_hash(), spec.revision, model.revision
    report = verification.verify(verification.choose(spec), verification.choose(model))
    assert "anywhere" in str(report)
    assert before == (spec.content_hash(), model.content_hash(), spec.revision, model.revision)


def test_changes_between_calls_count() -> None:
    spec = verification.choose(_load(SPECIFICATION))
    document = _load(IMPLEMENTATION)
    model = verification.choose(document)
    assert verification.verify(spec, model).result is Result.VALID
    a, c = (document.element(f"http://example.org/y#{n}") for n in "AC")
    a.behavior.create_transition("u2", a, c)
    assert verification.verify(spec, model).result is Result.NOT_VALID


def test_final_transition_to_an_empty_group() -> None:
    # broken, but reported and no exception; the group has no state for the example run
    spec = _load(SPECIFICATION.replace("x:t a s:DoTransition", "x:t a a:FinalizedDoTransition"))
    model = _load(IMPLEMENTATION.replace("s:hasTargetState y:B", "s:hasTargetState y:G"),
                  "y:PB s:contains y:G .\ny:G a a:GroupState .\n")
    report = verification.verify(verification.choose(spec), verification.choose(model))
    assert [f.path for f in report.findings if f.rule == "B9"] == [("A",)]


def test_json() -> None:
    report = verification.verify(verification.choose(_load(SPECIFICATION)),
                                 verification.choose(_load(IMPLEMENTATION, WAY_OUT)))
    data = json.loads(report.to_json())
    assert data["result"] == "not valid"
    assert data["findings"][0] == {
        "rule": "B7", "severity": "error",
        "inSpecification": {"name": "t", "iri": "http://example.org/x#t"},
        "inImplementation": {"name": "A", "iri": "http://example.org/y#A"},
        "message": 'After leaving "A" by "u" the process can end without "B".', "path": ["A", "C"]}


# -------------------------------------------------------------------- command line

def test_exit_codes(files: dict[str, str]) -> None:
    code, out, err = _run(files["spec"], files["good"])
    assert (code, err) == (0, "")
    assert out.endswith("\n") and not out.endswith("\n\n") and "\r" not in out
    assert _run(files["spec"], files["bad"])[0] == 1
    code, out, _ = _run(files["spec"], files["unclear"])
    assert code == 3 and "not fully checked" in out


def test_json_output(files: dict[str, str]) -> None:
    code, out, _ = _run("--json", files["spec"], files["bad"])
    assert code == 1 and json.loads(out)["result"] == "not valid"
    # several reports are a list; here nothing implements the other specification
    code, out, _ = _run("--json", files["spec"], files["other"], files["good"])
    assert code == 1 and [r["result"] for r in json.loads(out)] == ["valid", "not valid"]
    text = _run(files["spec"], files["other"], files["good"])[1]
    assert "\n\n" in text and text.count('"Y" implements "Rules": ') == 2


def test_models_by_name(files: dict[str, str]) -> None:
    both = files["both"]
    assert _run(files["spec"], files["good"], "--strict")[0] == 0
    assert _run(both, both, "--spec-model", "Rules", "--impl-model", "http://example.org/y#Y")[0] == 0
    code, out, err = _run(both, both)
    assert (code, out) == (2, "") and err.startswith("Several process models, name one; the file holds: ")
    code, _, err = _run(files["spec"], both, files["good"], "--spec-model", "Rules", "--spec-model", "Other")
    assert (code, err) == (2, "No such process model: [Other]\n")


def test_wrong_use(files: dict[str, str]) -> None:
    for args, problem in (([files["spec"]], "two files are needed"), (["--html"], "unknown argument: --html"),
                          ([files["spec"], "--spec-model"], "missing name after --spec-model"),
                          ([files["spec"], "--without-layer"], "missing name after --without-layer")):
        code, out, err = _run(*args)
        assert (code, out) == (2, "") and err.startswith(problem + "\nusage: ")
    assert _run(files["spec"], files["broken"])[0] == 2
    assert _run(files["spec"], files["spec"] + ".missing")[0] == 2
    code, _, err = _run(files["spec"], files["good"], "--without-layer", "Winter")
    assert (code, err) == (2, "No such layer: Winter\n")


def test_module_runs(files: dict[str, str]) -> None:
    done = subprocess.run([sys.executable, "-m", "alps_api.verification", files["spec"], files["bad"]],
                          capture_output=True, check=False)
    assert done.returncode == 1 and done.stderr == b""
    assert done.stdout.decode("utf-8") == _run(files["spec"], files["bad"])[1]
