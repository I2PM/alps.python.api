"""Keeps the tutorials in docs/ true: their code is their program's, and every output they show is what the program
prints."""

from __future__ import annotations

import re
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
DOCS = ROOT / "docs"
EXAMPLES = ROOT / "examples"
TUTORIALS = [("GETTING_STARTED.md", "getting_started.py"),
             ("WORKING_TOGETHER.md", "working_together.py"),
             ("CHECK_AND_SIMULATE.md", "check_and_simulate.py")]


def _read(path: Path) -> str:
    return path.read_text(encoding="utf-8").replace("\r\n", "\n")


@pytest.mark.parametrize(("page", "program"), TUTORIALS)
def test_tutorial_shows_the_programs_code(page: str, program: str) -> None:
    """The snippets are the program's ``# [name]`` parts, all of them, in the same order."""
    parts: dict[str, str] = {}
    for m in re.finditer(r"(?ms)^( *)# \[(\w+)\]\n(.*?)\n *# \[/\2\]", _read(EXAMPLES / program)):
        indent = len(m.group(1))
        parts[m.group(2)] = "\n".join(line[indent:] if len(line) >= indent else line.strip()
                                      for line in m.group(3).split("\n"))
    snippets = {m.group(1): m.group(2)
                for m in re.finditer(r"(?s)<!-- snippet: (\w+) -->\n```\w+\n(.*?)\n```", _read(DOCS / page))}
    assert parts
    assert list(parts) == list(snippets), "the tutorial shows every part of the program, in order"
    for name, code in parts.items():
        assert snippets[name] == code, f"snippet {name}"


@pytest.mark.parametrize(("page", "program"), TUTORIALS)
def test_tutorial_shows_the_programs_output(page: str, program: str, tmp_path: Path) -> None:
    """The complete output, and the piece shown after a snippet ("..." stands for left out lines at its end)."""
    text = _read(DOCS / page)
    complete = re.search(r"(?s)<!-- output -->\n```text\n(.*?)\n```", text)
    assert complete
    argument = DOCS / "holiday-request.owl" if program == "check_and_simulate.py" else tmp_path
    run = subprocess.run([sys.executable, str(EXAMPLES / program), str(argument)], capture_output=True, check=True)
    output = run.stdout.decode("utf-8").replace("\r\n", "\n").strip()
    assert output == complete.group(1)
    pieces = re.findall(r"(?s)```python\n[^`]*?\n```\n\n```text\n(.*?)\n```", text)
    assert pieces
    for piece in pieces:
        shown = re.sub(r"\n *\.\.\.$", "", piece)
        assert f"\n{shown}\n" in f"\n{output}\n"
    if argument == tmp_path:
        assert (tmp_path / "order-process.owl").exists()
        assert (tmp_path / "order-process.ttl").exists()


@pytest.mark.parametrize("page", [page for page, _ in TUTORIALS])
def test_tutorial_links_lead_somewhere(page: str) -> None:
    for link in re.findall(r"\]\((?!https?:|#)([^)#]+)", _read(DOCS / page)):
        assert (DOCS / link).exists(), link
