"""Compares SiSi in Python with the Java port (alps-sisi) on the same models.

    python tools/compare_sisi_with_java.py --jar path/to/alps-sisi-0.1.0-cli.jar MODEL_OR_FOLDER [...]

Both write subjects.csv, end-states.csv and findings.csv for each model; the tool prints the differences. Files
that are not readable models are skipped.
"""

from __future__ import annotations

import argparse
import difflib
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

from alps_api import PassDocument, UnreadableDocumentError
from alps_api.sisi.__main__ import main as python_sisi

MODEL_SUFFIXES = {".owl", ".rdf", ".xml", ".ttl", ".nt", ".jsonld", ".json"}
TABLES = ("subjects.csv", "end-states.csv", "findings.csv")


def model_files(paths: list[str]) -> list[Path]:
    files: list[Path] = []
    for p in map(Path, paths):
        if p.is_dir():
            files += sorted(f for f in p.rglob("*") if f.suffix.lower() in MODEL_SUFFIXES and f.is_file())
        else:
            files.append(p)
    return files


def tables(folder: Path) -> dict[str, str]:
    return {f.name: f.read_text(encoding="utf-8").replace("\r\n", "\n") for f in sorted(folder.glob("*.csv"))}


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--jar", required=True, type=Path, help="alps-sisi-<version>-cli.jar")
    parser.add_argument("--java", default=shutil.which("java") or "java", help="the java command (Java 21+)")
    parser.add_argument("paths", nargs="+")
    args = parser.parse_args()

    compared = same = 0
    for file in model_files(args.paths):
        try:
            doc = PassDocument.load(file)
        except UnreadableDocumentError:
            continue
        if not doc.process_models:
            continue
        compared += 1
        with tempfile.TemporaryDirectory() as tmp:
            java_dir, python_dir = Path(tmp, "java"), Path(tmp, "python")
            subprocess.run([args.java, "-jar", str(args.jar), str(file), "--csv", str(java_dir)], check=True,
                           stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            with open(Path(tmp, "out.txt"), "w", encoding="utf-8") as sink:
                stdout = sys.stdout
                sys.stdout = sink
                try:
                    python_sisi([str(file), "--csv", str(python_dir)])
                finally:
                    sys.stdout = stdout
            expected, actual = tables(java_dir), tables(python_dir)
        if expected == actual:
            same += 1
            continue
        print(f"=== {file}")
        for name in sorted(set(expected) | set(actual)):
            diff = difflib.unified_diff(expected.get(name, "").splitlines(), actual.get(name, "").splitlines(),
                                        f"java/{name}", f"python/{name}", lineterm="", n=0)
            for line in list(diff)[:20]:
                print(line)
    print(f"{same} of {compared} models simulate the same in Java and Python")
    return 0 if same == compared else 1


if __name__ == "__main__":
    sys.exit(main())
