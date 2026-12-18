"""Keeps docs/GETTING_STARTED.md true: its code is the program's, and its output is what the program prints."""

from __future__ import annotations

import re
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
PROGRAM = ROOT / "examples" / "getting_started.py"
TUTORIAL = ROOT / "docs" / "GETTING_STARTED.md"


def _read(path: Path) -> str:
    return path.read_text(encoding="utf-8").replace("\r\n", "\n")


def test_tutorial_shows_the_programs_code() -> None:
    regions: dict[str, str] = {}
    for m in re.finditer(r"(?ms)^( *)# \[(\w+)\]\n(.*?)\n *# \[/\2\]", _read(PROGRAM)):
        indent = len(m.group(1))
        regions[m.group(2)] = "\n".join(line[indent:] if len(line) >= indent else line.strip()
                                        for line in m.group(3).split("\n"))
    snippets = {m.group(1): m.group(2)
                for m in re.finditer(r"(?s)<!-- snippet: (\w+) -->\n```\w+\n(.*?)\n```", _read(TUTORIAL))}
    assert regions
    assert list(regions) == list(snippets), "the tutorial shows every part of the program, in order"
    for name, code in regions.items():
        assert snippets[name] == code, f"snippet {name}"


def test_tutorial_shows_the_programs_output(tmp_path: Path) -> None:
    m = re.search(r"(?s)<!-- output -->\n```text\n(.*?)\n```", _read(TUTORIAL))
    assert m
    run = subprocess.run([sys.executable, str(PROGRAM), str(tmp_path)], capture_output=True, check=True)
    assert run.stdout.decode("utf-8").replace("\r\n", "\n").strip() == m.group(1)
    assert (tmp_path / "order-process.owl").exists()
    assert (tmp_path / "order-process.ttl").exists()
