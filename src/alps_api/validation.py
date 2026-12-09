"""Validation: which checks run (ValidationOptions), and what they find (ValidationReport, ValidationIssue).

Validation never changes the model. By default it runs only when ``doc.validate()`` is called::

    # validate every loaded document and log the findings
    PassDocument.load(path, validation=ValidationOptions(validate_on_load=True, on_report=print))

    # refuse to save a document with errors; skip the interaction checks and one rule
    doc.validation_options = ValidationOptions(reject_save_with_errors=True).without(Check.INTERACTION) \\
        .disable("behavior-priority")

    # switch validation off entirely
    doc.validation_options = ValidationOptions.off()

The checks, their rule names and severities are those of alps.java.api.
"""

from __future__ import annotations

import dataclasses
from collections import Counter
from collections.abc import Callable
from dataclasses import dataclass, field
from enum import Enum
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from .elements import PassElement


class Check(Enum):
    """Groups of checks. Later versions may add groups."""

    STRUCTURE = "structure"
    """What an element must have, and how many: a transition has one source and one target state, a send transition
    a send condition naming the message, a behavior one initial state, and so on. Checked with SHACL shapes derived
    from the ontologies' restrictions, read strictly: what is missing is missing. Also: types in the PASS
    namespaces that the ontologies do not define."""
    CONTRADICTIONS = "contradictions"
    """Types the ontologies declare disjoint on one element, such as a state that is a send and an end state."""
    LINK_TYPES = "link-types"
    """Links to the wrong kind of element, judged by the ranges of the properties in the ontologies, and links to
    elements the document does not describe."""
    BEHAVIOR = "behavior"
    """Inside each behavior: states not reachable from the initial state, dead ends, transitions that do not fit
    their source state, transitions or states outside any behavior."""
    INTERACTION = "interaction"
    """Between subjects: every send has a matching receive in the partner's behavior and the other way round,
    message exchanges are used, conditions agree with their message exchange, the model has a start subject."""


class Severity(Enum):
    """How serious a finding is."""

    INFO = 0
    """The model is unusual, but may well be intended."""
    WARNING = 1
    """Probably a modelling mistake, or the model is incomplete."""
    ERROR = 2
    """The model breaks a rule of PASS or ALPS."""

    def at_least(self, other: Severity) -> bool:
        return self.value >= other.value


@dataclass(frozen=True)
class ValidationIssue:
    """One finding. Created by the library."""

    severity: Severity
    rule: str
    """The rule that found it, such as ``transition-source``; stable, so it can be used to disable a rule."""
    check: Check
    element_iri: str
    """The IRI of the element the finding is about."""
    message: str

    def element(self, document) -> PassElement | None:
        """The element the finding is about, as a view of ``document``."""
        return document.element(self.element_iri)

    def __str__(self) -> str:
        return f"{self.severity.name} [{self.rule}] {self.message} ({self.element_iri})"


class ValidationReport:
    """All findings, ordered by severity (errors first), rule and element."""

    def __init__(self, issues: list[ValidationIssue]):
        self._issues = list(issues)

    @property
    def issues(self) -> list[ValidationIssue]:
        return list(self._issues)

    @property
    def conforms(self) -> bool:
        """Whether no rule reported an error. Warnings and information do not count."""
        return not self.errors

    @property
    def errors(self) -> list[ValidationIssue]:
        return [i for i in self._issues if i.severity is Severity.ERROR]

    @property
    def warnings(self) -> list[ValidationIssue]:
        return [i for i in self._issues if i.severity is Severity.WARNING]

    def about(self, element: PassElement) -> list[ValidationIssue]:
        """The findings about one element."""
        return [i for i in self._issues if i.element_iri == element.iri]

    def of_rule(self, rule: str) -> list[ValidationIssue]:
        return [i for i in self._issues if i.rule == rule]

    def count_by_rule(self) -> dict[str, int]:
        """How many findings each rule reported, sorted by rule."""
        return dict(sorted(Counter(i.rule for i in self._issues).items()))

    def __len__(self) -> int:
        return len(self._issues)

    def __iter__(self):
        return iter(self._issues)

    def __str__(self) -> str:
        if not self._issues:
            return "No findings"
        lines = [f"{len(self._issues)} finding(s): {len(self.errors)} error(s), {len(self.warnings)} warning(s)"]
        return "\n".join(lines + [f"  {i}" for i in self._issues])


def _no_report(_report: ValidationReport) -> None:
    pass


@dataclass(frozen=True)
class ValidationOptions:
    """Which checks ``validate()`` runs, and whether validation also runs when a document is loaded or saved.

    Immutable; change a copy with the methods below or with ``dataclasses.replace``.
    """

    checks: frozenset[Check] = field(default_factory=lambda: frozenset(Check))
    """The groups of checks that run; empty switches validation off."""
    disabled_rules: frozenset[str] = frozenset()
    """Rules not to run (by ValidationIssue.rule)."""
    minimum_severity: Severity = Severity.INFO
    """Findings below this severity are left out."""
    validate_on_load: bool = False
    validate_on_save: bool = False
    reject_save_with_errors: bool = False
    """Refuse to save (with a ValueError) if validation before saving finds errors; implies validate_on_save."""
    on_report: Callable[[ValidationReport], None] = _no_report
    """Told about every report produced on load or save."""

    def __post_init__(self) -> None:
        object.__setattr__(self, "checks", frozenset(self.checks))
        object.__setattr__(self, "disabled_rules", frozenset(self.disabled_rules))
        if self.reject_save_with_errors:
            object.__setattr__(self, "validate_on_save", True)

    @staticmethod
    def defaults() -> ValidationOptions:
        """All checks, all severities, run only when validate() is called."""
        return ValidationOptions()

    @staticmethod
    def off() -> ValidationOptions:
        """No checks: validate() reports nothing, and nothing runs on load or save."""
        return ValidationOptions(checks=frozenset())

    @property
    def enabled(self) -> bool:
        return bool(self.checks)

    def only(self, *groups: Check) -> ValidationOptions:
        """These options, running only the given groups of checks."""
        return dataclasses.replace(self, checks=frozenset(groups))

    def without(self, *groups: Check) -> ValidationOptions:
        """These options, without the given groups of checks."""
        return dataclasses.replace(self, checks=self.checks - set(groups))

    def disable(self, *rules: str) -> ValidationOptions:
        """These options, not running the given rules."""
        return dataclasses.replace(self, disabled_rules=self.disabled_rules | set(rules))
