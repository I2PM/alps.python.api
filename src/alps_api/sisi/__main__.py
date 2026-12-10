"""The pilot application: checks and simulates the process models of a file.

    python -m alps_api.sisi model.owl [--depth N] [--weighted-min-max] [--validate] [--html file] [--csv folder]
    python -m alps_api.sisi model.owl --check [--depth N] [--validate] [--json]

--check runs the model check instead of the simulation (depth 2 unless --depth says otherwise) and prints its
findings by section with advice, or with --json as JSON for programs and agents.
--validate also runs the library's validation (the ontology-based model check) before SiSi. --html writes an HTML
report, --csv the tables subjects.csv, end-states.csv and findings.csv (with several process models, prefixed by
the model's ID).
"""

from __future__ import annotations

import re
import sys
from pathlib import Path

from .. import PassDocument
from . import ModelCheckOptions, model_check, reports, run
from .results import SiSiSettings


def main(argv: list[str] | None = None) -> int:
    args = list(sys.argv[1:] if argv is None else argv)
    if not args:
        print("usage: python -m alps_api.sisi <model file> [--depth N] [--weighted-min-max] [--validate]"
              " [--html file] [--csv folder]\n       python -m alps_api.sisi <model file> --check [--depth N]"
              " [--validate] [--json]", file=sys.stderr)
        return 2
    settings = SiSiSettings()
    validate = False
    check = False
    as_json = False
    depth = None
    html_file = None
    csv_folder = None
    i = 1
    while i < len(args):
        option = args[i]
        if option == "--depth":
            i += 1
            depth = int(args[i])
            settings = settings.with_max_recursion_depth(depth)
        elif option == "--check":
            check = True
        elif option == "--json":
            as_json = True
        elif option == "--weighted-min-max":
            settings = settings.with_absolute_min_max(False)
        elif option == "--validate":
            validate = True
        elif option == "--html":
            i += 1
            html_file = Path(args[i])
        elif option == "--csv":
            i += 1
            csv_folder = Path(args[i])
        else:
            print(f"unknown option: {option}", file=sys.stderr)
            return 2
        i += 1
    doc = PassDocument.load(args[0])
    if check:
        options = ModelCheckOptions()
        if depth is not None:
            options = options.with_depth(depth)
        if validate:
            options = options.with_validation()
        models = doc.process_models
        out = sys.stdout
        if as_json and len(models) != 1:
            out.write("[\n")
        for n, model in enumerate(models):
            report = model_check(model, options)
            out.write(report.to_json() + (",\n" if n < len(models) - 1 else "") if as_json else str(report))
        if as_json and len(models) != 1:
            out.write("]\n")
        return 0
    for issue in doc.load_issues:
        print(f"load issue: {issue.message}")
    if validate:
        report = doc.validate()
        print(f"==== Validation: {len(report.errors)} error(s), {len(report.warnings)} warning(s)")
        for issue in report:
            print(f"  {issue}")
    models = doc.process_models
    pages = []
    for model in models:
        name = model.id if model.id is not None else model.iri
        print(f"==== SiSi: {name}")
        result = run(model, settings)
        print(result.report())
        if csv_folder is not None:
            csv_folder.mkdir(parents=True, exist_ok=True)
            prefix = _safe(name) + "-" if len(models) > 1 else ""
            (csv_folder / f"{prefix}subjects.csv").write_text(reports.subjects_csv(result), encoding="utf-8")
            (csv_folder / f"{prefix}end-states.csv").write_text(reports.end_states_csv(result), encoding="utf-8")
            (csv_folder / f"{prefix}findings.csv").write_text(reports.findings_csv(result), encoding="utf-8")
            print(f"CSV written to {csv_folder.resolve()}")
        if html_file is not None:
            pages.append(reports.html(result, "SiSi: " + (model.label or name)))
    if html_file is not None:
        html_file.write_text("".join(pages), encoding="utf-8")
        print(f"HTML report written to {html_file.resolve()}")
    return 0


def _safe(name: str) -> str:
    local = name[max(name.rfind("#"), name.rfind("/")) + 1:]
    return re.sub(r"[^A-Za-z0-9_-]", "_", local)


if __name__ == "__main__":
    sys.exit(main())
