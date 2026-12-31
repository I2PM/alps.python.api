"""What a verification gives: the report and its findings (the Java module's VerificationReport, Finding, Severity and
Mode)."""

from __future__ import annotations

from dataclasses import dataclass
from enum import Enum


class Mode(Enum):
    """How to treat what neither model describes (rule M5)."""

    OPEN_WORLD = "open world"
    """Unknown things stay unknown: they give a warning, or "not checked" where a rule depends on them."""
    STRICT = "strict"
    """Everything must be available: unknown things are errors."""


class Severity(Enum):
    """How serious a finding is, most serious first."""

    ERROR = "error"
    """The implementing model breaks a rule of the specification."""
    SPECIFICATION_ERROR = "specification error"
    """The specification contradicts itself."""
    NOT_CHECKED = "not checked"
    """A model uses something the verifier does not support yet, or a rule depends on something unknown."""
    WARNING = "warning"
    """Something unknown, or something probably unintended."""
    NOTE = "note"
    """Allowed, but good to know."""

    @property
    def text(self) -> str:
        """The name used in reports."""
        return self.value


_ORDER = {severity: n for n, severity in enumerate(Severity)}


class Result(Enum):
    """The overall result of a verification."""

    VALID = "valid"
    NOT_VALID = "not valid"
    NOT_FULLY_CHECKED = "not fully checked"

    @property
    def text(self) -> str:
        return self.value


@dataclass(frozen=True)
class FindingElement:
    """An element of one of the models."""

    name: str
    iri: str


@dataclass(frozen=True)
class Finding:
    """One result of a verification."""

    rule: str
    """The rule in the design document, e.g. ``B5``."""
    severity: Severity
    in_specification: FindingElement | None
    """The element of the specification it is about, if any."""
    in_implementation: FindingElement | None
    """The element of the implementing model it is about, if any."""
    message: str
    """What is wrong, in words."""
    path: tuple[str, ...] = ()
    """An example run through the implementing behavior that shows it (state names), or empty."""

    def __str__(self) -> str:
        example = f" Example: {' -> '.join(self.path)}" if self.path else ""
        return f"{self.severity.text} [{self.rule}] {self.message}{example}"


@dataclass(frozen=True)
class VerificationReport:
    """The result of a verification. ``findings`` are sorted, the most serious ones first."""

    specification: FindingElement
    implementation: FindingElement
    mode: Mode
    findings: tuple[Finding, ...]

    def __post_init__(self) -> None:
        object.__setattr__(self, "findings", tuple(sorted(self.findings, key=lambda f: _ORDER[f.severity])))

    @property
    def result(self) -> Result:
        """Never ``VALID`` if something was skipped or the specification contradicts itself."""
        if self.findings_of(Severity.ERROR):
            return Result.NOT_VALID
        if self.findings_of(Severity.SPECIFICATION_ERROR) or self.findings_of(Severity.NOT_CHECKED):
            return Result.NOT_FULLY_CHECKED
        return Result.VALID

    def findings_of(self, severity: Severity) -> list[Finding]:
        return [f for f in self.findings if f.severity is severity]

    def __str__(self) -> str:
        """The report as text."""
        return (f'"{self.implementation.name}" implements "{self.specification.name}": {self.result.text}'
                f" ({self.mode.value})\n" + "".join(f"  {f}\n" for f in self.findings))

    def to_json(self) -> str:
        """The report as JSON, the same text as the Java module writes."""
        findings = ",".join(
            f'\n    {{"rule": {_json(f.rule)}, "severity": {_json(f.severity.text)}'
            f', "inSpecification": {_element(f.in_specification)}, "inImplementation": {_element(f.in_implementation)}'
            f', "message": {_json(f.message)}, "path": [{", ".join(_json(s) for s in f.path)}]}}'
            for f in self.findings)
        return (f'{{\n  "specification": {_element(self.specification)},\n'
                f'  "implementation": {_element(self.implementation)},\n'
                f'  "mode": {_json(self.mode.value)},\n  "result": {_json(self.result.text)},\n'
                f'  "findings": [{findings}' + ("\n  ]\n}\n" if self.findings else "]\n}\n"))


def _element(e: FindingElement | None) -> str:
    return "null" if e is None else f'{{"name": {_json(e.name)}, "iri": {_json(e.iri)}}}'


def _json(s: str) -> str:
    return '"' + "".join("\\" + c if c in '"\\' else f"\\u{ord(c):04x}" if c < " " else c for c in s) + '"'
