"""Compares alps.python.api with the reference, alps.java.api and alps-sisi, on any folder of models (for example
real models that are not part of the conformance suite).

    python tools/compare_with_java.py --suite ../alps.conformance --java-api alps-java-api-1.1.1-all.jar
        --sisi alps-sisi-1.1.1.jar MODEL_FOLDER [...]

The suite's generator writes the reference's files for every model (FORMAT.md in alps.conformance): how it reads,
its load issues, validation findings, snapshot and SiSi tables. This tool writes the same files with Python and
prints the differences.
"""

from __future__ import annotations

import argparse
import difflib
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "tests"))

from conformance import model_files  # noqa: E402


def main() -> int:
    # differences may hold any character; a console in a legacy code page must not stop the comparison
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(errors="backslashreplace")
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--suite", required=True, type=Path, help="the alps.conformance folder")
    parser.add_argument("--java-api", required=True, type=Path, help="alps-java-api-<version>-all.jar")
    parser.add_argument("--sisi", required=True, type=Path, help="alps-sisi-<version>.jar")
    parser.add_argument("--java", default=shutil.which("java") or "java", help="the java command (Java 21+)")
    parser.add_argument("folders", nargs="+", type=Path)
    args = parser.parse_args()

    compared = same = 0
    for folder in args.folders:
        with tempfile.TemporaryDirectory() as tmp:
            classpath = os.pathsep.join(str(p.resolve()) for p in (args.java_api, args.sisi))
            subprocess.run([args.java, "-cp", classpath, str(args.suite / "generator" / "Generate.java"),
                            "--models", str(folder), tmp], check=True, stdout=subprocess.DEVNULL,
                           stderr=subprocess.DEVNULL)
            for expected_dir in sorted({p.parent for p in Path(tmp).rglob("reading.txt")}):
                relative = expected_dir.relative_to(tmp)
                compared += 1
                expected = {p.relative_to(expected_dir).as_posix(): p.read_text(encoding="utf-8")
                            for p in expected_dir.rglob("*") if p.is_file()}
                actual = model_files(folder / relative)
                if actual == expected:
                    same += 1
                    continue
                print(f"=== {folder / relative}")
                for name in sorted(set(expected) | set(actual)):
                    diff = difflib.unified_diff(expected.get(name, "").splitlines(), actual.get(name, "").splitlines(),
                                                f"java/{name}", f"python/{name}", lineterm="", n=0)
                    for line in list(diff)[:20]:
                        print(line)
    print(f"{same} of {compared} models give the same results in Java and Python")
    return 0 if same == compared else 1


if __name__ == "__main__":
    sys.exit(main())
