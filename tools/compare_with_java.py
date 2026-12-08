"""Compares how alps.python.api and alps.java.api read the same models.

    python tools/compare_with_java.py --jar path/to/alps-java-api-1.1.0-all.jar MODEL_OR_FOLDER [...]
    python tools/compare_with_java.py --jar ... --write-expected tests/data/*.owl tests/data/*.ttl

Both libraries write a canonical summary of each model (tools/JavaSummary.java, tests/model_summary.py); the tool
prints the differences. With --write-expected the Java summaries are stored in tests/expected/, where the test
suite compares against them without needing Java.
"""

from __future__ import annotations

import argparse
import difflib
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "tests"))

from model_summary import summarize  # noqa: E402

from alps_api import PassDocument  # noqa: E402

MODEL_SUFFIXES = {".owl", ".rdf", ".xml", ".ttl", ".nt", ".jsonld", ".json"}


def model_files(paths: list[str]) -> list[Path]:
    files: list[Path] = []
    for p in map(Path, paths):
        if p.is_dir():
            files += sorted(f for f in p.rglob("*") if f.suffix.lower() in MODEL_SUFFIXES and f.is_file())
        else:
            files.append(p)
    return files


def java_summaries(jar: Path, files: list[Path], java: str) -> dict[Path, str]:
    with tempfile.TemporaryDirectory() as out:
        cmd = [java, "-cp", str(jar), str(ROOT / "tools" / "JavaSummary.java"), out, *map(str, files)]
        subprocess.run(cmd, check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        result = {f: (Path(out) / (f.name + ".txt")).read_text(encoding="utf-8") for f in files}
        # only "it cannot be read" is compared, not the exception type
        return {f: "ERROR\n" if text.startswith("ERROR") else text for f, text in result.items()}


def python_summary(file: Path) -> str:
    try:
        return summarize(PassDocument.load(file))
    except Exception:  # noqa: BLE001 - only "it cannot be read" is compared
        return "ERROR\n"


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--jar", required=True, type=Path, help="alps-java-api-<version>-all.jar")
    parser.add_argument("--java", default=shutil.which("java") or "java", help="the java command (Java 21+)")
    parser.add_argument("--write-expected", action="store_true", help="store the Java summaries in tests/expected")
    parser.add_argument("paths", nargs="+")
    args = parser.parse_args()

    files = model_files(args.paths)
    expected = java_summaries(args.jar, files, args.java)
    if args.write_expected:
        target = ROOT / "tests" / "expected"
        target.mkdir(exist_ok=True)
        for f, text in expected.items():
            (target / (f.name + ".txt")).write_text(text, encoding="utf-8", newline="\n")
        print(f"Wrote {len(expected)} expected summaries to {target}")

    same = 0
    for f in files:
        actual = python_summary(f)
        if actual == expected[f]:
            same += 1
            continue
        print(f"=== {f}")
        diff = difflib.unified_diff(expected[f].splitlines(), actual.splitlines(), "java", "python", lineterm="", n=0)
        for line in list(diff)[:40]:
            print(line)
    print(f"{same} of {len(files)} models read the same in Java and Python")
    return 0 if same == len(files) else 1


if __name__ == "__main__":
    sys.exit(main())
