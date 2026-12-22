"""The command line of the library: ``alps <command> ...`` or ``python -m alps_api <command> ...``.

::

    convert IN OUT [--format F] [--links-as-stated]   converts a model; F: rdfxml, turtle, canonical, ntriples, jsonld
                                                      (default: from OUT's extension); OUT "-" writes to the console
    hash FILE...                                      prints each file's content hash and name
    merge BASE OURS THEIRS [--output OUT] [--path P] [--format F]
                                                      three-way merge; writes OURS (or OUT), conflicts on stderr

The exit code is 0 on success, 1 if a file could not be read or written (or, for merge, on conflicts), and 2 for
wrong arguments. Lines end with a line feed on every system, as in the other PASS libraries' command lines.
"""

from __future__ import annotations

import logging
import sys
from pathlib import Path
from typing import TextIO

from .document import PassDocument
from .issues import Links, RdfFormat
from .merge import PassMerge

USAGE = """\
Usage:
  convert IN OUT [--format F] [--links-as-stated]
      Converts a PASS model. F is rdfxml, turtle, canonical, ntriples or jsonld; without --format the
      format comes from OUT's extension (.owl .rdf .xml .ttl .nt .jsonld .json). OUT "-" writes to the
      console (then --format is needed). canonical is the Turtle form for git, the same in all PASS
      libraries.
  hash FILE...
      Prints each file's content hash (SHA-256 of its canonical form) and its name.
  merge BASE OURS THEIRS [--output OUT] [--path P] [--format F]
      Merges OURS and THEIRS, two edits of BASE, and writes the result to OURS (or OUT). P is the
      file's real name, to tell the formats of files without extension (git's merge driver:
      merge %O %A %B --path %P). The result is written as F, else in the format of P's, OUT's or
      OURS's extension, where .ttl means canonical Turtle. An empty file is a model without statements.
      Conflicts are listed on stderr and, in Turtle, as comments at the top of the file.
      Exit code 0: merged without conflicts; 1: conflicts (the result is still written) or an error.
"""

_FORMATS = {
    "rdfxml": RdfFormat.RDF_XML, "owl": RdfFormat.RDF_XML,
    "turtle": RdfFormat.TURTLE, "ttl": RdfFormat.TURTLE,
    "canonical": RdfFormat.CANONICAL_TURTLE,
    "ntriples": RdfFormat.N_TRIPLES, "nt": RdfFormat.N_TRIPLES,
    "jsonld": RdfFormat.JSON_LD,
}


class _WrongArguments(Exception):
    pass


def main(argv: list[str] | None = None) -> int:
    """Runs a command from the command line (``sys.argv`` without ``argv``) and returns the exit code."""
    # Loading logs a warning for each document with load issues; problems that matter here are reported by the
    # command itself (as in alps.java.api, whose command line logs nothing). A handler set up by the caller still
    # receives them.
    logger = logging.getLogger("alps_api")
    if not logger.hasHandlers():
        logger.addHandler(logging.NullHandler())
    return run(list(sys.argv[1:] if argv is None else argv), sys.stdout, sys.stderr)


def run(args: list[str], out: TextIO, err: TextIO) -> int:
    """Runs a command and returns the exit code."""
    if not args or args[0] in ("--help", "-h"):
        _write(err if not args else out, USAGE)
        return 2 if not args else 0
    try:
        if args[0] == "convert":
            return _convert(args, out)
        if args[0] == "hash":
            return _hash(args, out)
        if args[0] == "merge":
            return _merge(args, err)
        raise _WrongArguments(f"unknown command: {args[0]}")
    except _WrongArguments as e:
        _write(err, f"Error: {e}\n{USAGE}")
        return 2
    except Exception as e:  # files that cannot be read or written, documents that cannot be written as asked
        _write(err, f"Error: {e}\n")
        return 1


def _convert(args: list[str], out: TextIO) -> int:
    files: list[str] = []
    fmt: RdfFormat | None = None
    links = Links.BOTH_DIRECTIONS
    i = 1
    while i < len(args):
        arg = args[i]
        if arg == "--format":
            i += 1
            if i == len(args):
                raise _WrongArguments("--format needs a value")
            fmt = _FORMATS.get(args[i].lower())
            if fmt is None:
                raise _WrongArguments(f"unknown format: {args[i]}")
        elif arg == "--links-as-stated":
            links = Links.AS_STATED
        elif arg.startswith("--"):
            raise _WrongArguments(f"unknown option: {arg}")
        else:
            files.append(arg)
        i += 1
    if len(files) != 2:
        raise _WrongArguments("convert needs IN and OUT")
    console = files[1] == "-"
    if fmt is None:
        if console:
            raise _WrongArguments("writing to the console needs --format")
        fmt = RdfFormat.from_file_name(files[1])
        if fmt is None:
            raise _WrongArguments(f"cannot tell the format from the name {files[1]}; use --format")
    doc = PassDocument.load(files[0])
    if console:
        _write(out, doc.serialize(fmt, links=links))
    else:
        doc.save(Path(files[1]), fmt, links=links)
    return 0


def _hash(args: list[str], out: TextIO) -> int:
    if len(args) < 2:
        raise _WrongArguments("hash needs at least one file")
    for name in args[1:]:
        _write(out, f"{PassDocument.load(name).content_hash()}  {name}\n")
    return 0


def _merge(args: list[str], err: TextIO) -> int:
    files: list[str] = []
    output: str | None = None
    path: str | None = None
    fmt: RdfFormat | None = None
    i = 1
    while i < len(args):
        arg = args[i]
        if arg in ("--output", "--path", "--format"):
            i += 1
            if i == len(args):
                raise _WrongArguments(f"{arg} needs a value")
            if arg == "--output":
                output = args[i]
            elif arg == "--path":
                path = args[i]
            else:
                fmt = _FORMATS.get(args[i].lower())
                if fmt is None:
                    raise _WrongArguments(f"unknown format: {args[i]}")
        elif arg.startswith("--"):
            raise _WrongArguments(f"unknown option: {arg}")
        else:
            files.append(arg)
        i += 1
    if len(files) != 3:
        raise _WrongArguments("merge needs BASE, OURS and THEIRS")
    base, ours, theirs = (_load_for_merge(f, path) for f in files)
    result = PassMerge.three_way(base, ours, theirs)

    target = Path(output if output is not None else files[1])
    if fmt is None:
        for name in (path, output, files[1]):
            by_name = RdfFormat.from_file_name(name) if name is not None else None
            if by_name is not None:
                fmt = RdfFormat.CANONICAL_TURTLE if by_name is RdfFormat.TURTLE else by_name
                break
        if fmt is None:
            raise _WrongArguments("cannot tell the output format; use --format or --path")
    data = b""
    if fmt in (RdfFormat.CANONICAL_TURTLE, RdfFormat.TURTLE):
        data = "".join(f"# merge conflict: {c.text}\n" for c in result.conflicts).encode("utf-8")
    target.write_bytes(data + result.merged.serialize(fmt))
    for c in result.conflicts:
        _write(err, f"Conflict: {c.text}\n")
    return 0 if result.clean else 1


def _load_for_merge(file: str, path: str | None) -> PassDocument:
    """Loads a merge input; an empty file is an empty document, a file without extension takes P's format."""
    p = Path(file)
    if p.stat().st_size == 0:
        return PassDocument.loads(b"", RdfFormat.N_TRIPLES, p.absolute().as_uri())  # without any statement
    if RdfFormat.from_file_name(p) is not None or path is None:
        return PassDocument.load(p)
    fmt = RdfFormat.from_file_name(path)
    if fmt is None:
        raise ValueError(f"Cannot tell the RDF format from the name {path}")
    return PassDocument.loads(p.read_bytes(), fmt, Path(path).absolute().as_uri())


def _write(stream: TextIO, text: str | bytes) -> None:
    """Writes to a console stream with line feeds on every system, as alps.java.api does: to the bytes beneath a
    text stream where there are some (text in the stream's encoding, a saved document as its bytes), else as text.
    A text stream on Windows would turn each line feed into CR LF."""
    buffer = getattr(stream, "buffer", None)
    if buffer is None:
        stream.write(text if isinstance(text, str) else text.decode("utf-8", "replace"))
        stream.flush()
        return
    stream.flush()
    buffer.write(text if isinstance(text, bytes) else text.encode(stream.encoding or "utf-8", "replace"))
    buffer.flush()
