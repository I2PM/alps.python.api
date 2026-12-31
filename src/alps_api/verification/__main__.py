"""The command line tool: checks a model against its specifications.

    python -m alps_api.verification specification.owl [further specifications] implementation.owl
        [--spec-model name] [--impl-model name] [--without-layer name] [--strict] [--json]

The model names (IRI, ID or label) are only needed for files with several models. --without-layer can be given several
times, and --spec-model too if several models of the files are specifications. Exit codes: 0 valid, 1 not valid, 3 not
fully checked, 2 wrong use or unreadable file. Lines end with a line feed on every system.
"""

from __future__ import annotations

import logging
import sys
from typing import TextIO

from .. import PassDocument
from ..cli import _write
from ..elements import ProcessModel
from . import Mode, Result, choose, verify_all


def main(argv: list[str] | None = None) -> int:
    # Loading logs a warning for each document with load issues, which the Java tool does not show.
    logger = logging.getLogger("alps_api")
    if not logger.hasHandlers():
        logger.addHandler(logging.NullHandler())
    return run(list(sys.argv[1:] if argv is None else argv), sys.stdout, sys.stderr)


def run(args: list[str], out: TextIO, err: TextIO) -> int:
    """Runs the tool and returns the exit code."""
    files: list[str] = []
    spec_models: list[str] = []
    without: list[str] = []
    impl_model = None
    mode = Mode.OPEN_WORLD
    as_json = False
    i = 0
    while i < len(args):
        option = args[i]
        if option == "--strict":
            mode = Mode.STRICT
        elif option == "--json":
            as_json = True
        elif option in ("--spec-model", "--impl-model", "--without-layer"):
            i += 1
            if i == len(args):
                return _usage(err, f"missing name after {option}")
            if option == "--impl-model":
                impl_model = args[i]
            else:
                (spec_models if option == "--spec-model" else without).append(args[i])
        elif option.startswith("--"):
            return _usage(err, f"unknown argument: {option}")
        else:
            files.append(option)
        i += 1
    if len(files) < 2:
        return _usage(err, "two files are needed")
    try:
        documents = {f: PassDocument.open(f) for f in dict.fromkeys(files)}
        specifications = _specifications([documents[f] for f in dict.fromkeys(files[:-1])], spec_models)
        reports = verify_all(specifications, choose(documents[files[-1]], impl_model), mode, without)
    except Exception as e:  # whatever is wrong with the files, as in Java
        _write(err, f"{e or repr(e)}\n")
        return 2
    texts = [(r.to_json() if as_json else str(r)).rstrip() for r in reports]
    _write(out, (texts[0] if len(texts) == 1 else "[" + ",\n".join(texts) + "]" if as_json else "\n\n".join(texts))
           + "\n")
    # The worst result counts.
    results = {r.result for r in reports}
    return 1 if Result.NOT_VALID in results else 0 if results <= {Result.VALID} else 3


def _specifications(documents: list[PassDocument], names: list[str]) -> list[ProcessModel]:
    """The named models of the files; a file with only one model needs no name."""
    if len(documents) == 1 and len(names) < 2:
        return [choose(documents[0], names[0] if names else None)]
    result: dict[ProcessModel, None] = {}
    unused = dict.fromkeys(names)
    for d in documents:
        before = len(result)
        for name in names:
            if any(name in (m.iri, m.id, *m.labels.values()) for m in d.process_models):
                result[choose(d, name)] = None
                unused.pop(name, None)
        if len(result) == before:
            result[choose(d)] = None
    if unused:
        raise ValueError(f"No such process model: [{', '.join(unused)}]")
    return list(result)


def _usage(err: TextIO, problem: str) -> int:
    _write(err, f"{problem}\nusage: <specification file> [further specification files] <implementation file>"
                " [--spec-model name] [--impl-model name] [--without-layer name] [--strict] [--json]\n")
    return 2


if __name__ == "__main__":
    sys.exit(main())
