"""The model check: SiSi with the settings of the Visio add-in's Model Check button, reporting only its findings,
sorted into the add-in's sections; optionally the library's ontology validation first (port of the Java port's
ModelCheck, ModelCheckOptions and ModelCheckReport)."""

from __future__ import annotations

import json
import logging
from dataclasses import dataclass, replace

from ..elements import ProcessModel
from ..snapshot import ProcessSnapshot
from ..validation import ValidationReport
from .results import Finding, Section, SiSiSettings

log = logging.getLogger("alps_api.sisi")


@dataclass(frozen=True)
class ModelCheckOptions:
    """What :func:`model_check` does: the recursion depth of its SiSi run, and whether the library's ontology
    validation runs first. Immutable.

    ::

        ModelCheckOptions()                                   # SiSi only, depth 2 (the Model Check button)
        ModelCheckOptions().with_depth(1)                     # faster: enough for construction problems
        ModelCheckOptions().with_validation()                 # validation (or its current result), then SiSi
        ModelCheckOptions().with_validation().simulating_despite_validation_errors()
    """

    depth: int = 2
    """The recursion depth of the SiSi run, 1 to 5."""
    validation: bool = False
    """Whether the library's ontology validation runs before SiSi."""
    simulate_despite_validation_errors: bool = False
    """Whether SiSi runs even if the validation found errors."""

    def __post_init__(self) -> None:
        if not 1 <= self.depth <= 5:
            raise ValueError(f"The model check's depth must be 1 to 5, not {self.depth}")

    @staticmethod
    def defaults() -> ModelCheckOptions:
        """The Visio add-in's Model Check button: SiSi with recursion depth 2, without the ontology validation."""
        return ModelCheckOptions()

    def with_depth(self, depth: int) -> ModelCheckOptions:
        """The recursion depth of the SiSi run, 1 to 5 (else ValueError): 1 already reaches every element (enough
        for construction problems), 2 or 3 give reliable runtime chances; time and memory grow exponentially with
        it."""
        return replace(self, depth=depth)

    def with_validation(self) -> ModelCheckOptions:
        """Runs the library's ontology validation before SiSi, with the document's validation options. If the
        document was validated after its last change, that result is used instead of validating again. With
        validation errors SiSi does not run, as its results would not be meaningful (see
        :meth:`simulating_despite_validation_errors`)."""
        return replace(self, validation=True)

    def simulating_despite_validation_errors(self) -> ModelCheckOptions:
        """Runs SiSi even if the validation found errors."""
        return replace(self, simulate_despite_validation_errors=True)


class ModelCheckReport:
    """What :func:`model_check` found: SiSi's findings in the Visio add-in's sections, the ontology validation if it
    ran, and advice what to do next. ``str(report)`` is a text report for people, :meth:`to_json` the same for
    programs and agents (its format is fixed: see FORMAT.md of alps.conformance)."""

    def __init__(self, model_iri: str, depth: int, validation: ValidationReport | None, validation_reused: bool,
                 simulated: bool, findings: tuple[Finding, ...] | list[Finding] | None):
        self._model_iri = model_iri
        self._depth = depth
        self._validation = validation
        self._validation_reused = validation_reused
        self._simulated = simulated
        self._findings = tuple(findings or ())

    @property
    def model_iri(self) -> str:
        """The IRI of the checked process model."""
        return self._model_iri

    @property
    def depth(self) -> int:
        """The recursion depth of the SiSi run."""
        return self._depth

    @property
    def validation(self) -> ValidationReport | None:
        """The ontology validation, if the check included it."""
        return self._validation

    @property
    def validation_reused(self) -> bool:
        """Whether the validation was taken from an earlier validation of the unchanged document."""
        return self._validation_reused

    @property
    def simulated(self) -> bool:
        """Whether SiSi ran; it does not if the validation found errors (unless the options say otherwise)."""
        return self._simulated

    @property
    def findings(self) -> tuple[Finding, ...]:
        """All of SiSi's findings, section by section in the order SiSi found them."""
        return self._findings

    def findings_of(self, section: Section) -> list[Finding]:
        """The findings of one section."""
        return [f for f in self._findings if f.section is section]

    @property
    def construction_problems(self) -> list[Finding]:
        """The findings to fix first: the structure of the model is broken."""
        return self.findings_of(Section.CONSTRUCTION)

    @property
    def additional_problems(self) -> list[Finding]:
        return self.findings_of(Section.ADDITIONAL)

    @property
    def runtime_chance_problems(self) -> list[Finding]:
        return self.findings_of(Section.RUNTIME_CHANCE)

    @property
    def is_clean(self) -> bool:
        """Whether nothing was found: no validation errors and no SiSi findings. Validation warnings do not
        count."""
        return (self._validation is None or self._validation.conforms) and self._simulated and not self._findings

    @property
    def advice(self) -> str:
        """What to do next, as the Visio add-in tells its agents."""
        v = self._validation
        if v is not None and not v.conforms and not self._simulated:
            return (f"The ontology validation found {len(v.errors)} error(s), so SiSi did not run: its results would"
                    " not be meaningful. Fix the validation errors first, then check again.")
        prefix = f"The ontology validation found {len(v.errors)} error(s): fix them first. " \
            if v is not None and not v.conforms else ""
        if self.construction_problems:
            return (prefix + "Fix the construction problems first (structure: messages of the SID that a behavior"
                    " never sends or receives, missing start states, transitions without partner or message), then"
                    " check again. The other findings are often consequences of them: ignore them until there are"
                    " no construction problems.")
        if self._findings:
            deeper = ""
            if self._depth < 3:
                deeper = ("; for more reliable runtime chances check again with depth "
                          + ("2 or 3" if self._depth < 2 else "3") + " (slower)")
            return (prefix + "No construction problems. The other findings are hints of the simulation (responses"
                    " that never come, chances of paths and end states)" + deeper + ". Fix those that point to a"
                    " real modelling error (e.g. subjects waiting for each other). A sum of chances to reach an end"
                    " state of 0 is normal for a behavior that runs in a cycle.")
        if self._depth < 2:
            return (prefix + "The simulation found no problems at depth 1. For the runtime chances check again with"
                    " depth 2 or 3 (slower).")
        return prefix + "The simulation found no problems."

    def __str__(self) -> str:
        """A text report: the validation if it ran, then SiSi's findings section by section, then the advice."""
        out = [f"Model check of {self._model_iri} (depth {self._depth})\n"]
        v = self._validation
        if v is not None:
            out.append(f"#### Ontology validation{' (reused)' if self._validation_reused else ''}: {len(v.errors)}"
                       f" error(s), {len(v.warnings)} warning(s)\n")
            out += [f"  {i}\n" for i in v.issues]
        if not self._simulated:
            out.append("#### SiSi did not run\n")
        else:
            for title, section in (("Construction Problems", Section.CONSTRUCTION),
                                   ("Additional Problems", Section.ADDITIONAL),
                                   ("Runtime Chance Problems", Section.RUNTIME_CHANCE)):
                found = self.findings_of(section)
                out.append(f"#### {title} ({len(found)})\n")
                out += [f"  {f}\n" for f in found]
        out.append(f"Advice: {self.advice}\n")
        return "".join(out)

    def __repr__(self) -> str:
        return (f"ModelCheckReport({self._model_iri!r}, depth={self._depth}, simulated={self._simulated},"
                f" findings={len(self._findings)})")

    def to_json(self) -> str:
        """The report as JSON, in the format all PASS libraries write (FORMAT.md of alps.conformance): written, not
        serialized, so that it is the same text in every library."""
        out = ["{\n", f'  "model": {_string(self._model_iri)},\n', f'  "depth": {self._depth},\n']
        v = self._validation
        if v is None:
            out.append('  "validation": null,\n')
        else:
            out.append(f'  "validation": {{"reused": {_bool(self._validation_reused)}, "errors": {len(v.errors)},'
                       f' "warnings": {len(v.warnings)}, "issues": [')
            issues = v.issues
            for n, i in enumerate(issues):
                out.append(f'\n    {{"severity": {_string(i.severity.name)}, "rule": {_string(i.rule)},'
                           f' "check": {_string(i.check.name)}, "element": {_string(i.element_iri)},'
                           f' "message": {_string(i.message)}}}' + ("," if n < len(issues) - 1 else "\n  "))
            out.append("]},\n")
        out.append(f'  "simulated": {_bool(self._simulated)},\n')
        out.append(f'  "counts": {{"construction": {len(self.construction_problems)}, "additional":'
                   f' {len(self.additional_problems)}, "runtimeChance": {len(self.runtime_chance_problems)}}},\n')
        out.append(f'  "advice": {_string(self.advice)},\n')
        out.append('  "findings": [')
        for n, f in enumerate(self._findings):
            out.append(f'\n    {{"section": {_string(f.section.name)}, "severity": {_string(f.severity.name)},'
                       f' "subject": {_string(f.subject)}, "element": {_string(f.element_iri)},'
                       f' "message": {_string(f.message)}}}' + ("," if n < len(self._findings) - 1 else "\n  "))
        out.append("]\n}\n")
        return "".join(out)


def model_check(model: ProcessModel | ProcessSnapshot, options: ModelCheckOptions | None = None) -> ModelCheckReport:
    """The model check: SiSi run with the settings of the Visio add-in's Model Check button (recursion depth 2),
    reporting only its findings, sorted into the add-in's sections. Optionally the library's ontology validation
    runs first.

    ::

        check = sisi.model_check(model)                       # SiSi's findings, depth 2
        check.construction_problems                           # fix these first
        check.findings_of(Section.RUNTIME_CHANCE)             # one section, or check.findings for all
        sisi.model_check(model, ModelCheckOptions().with_validation())   # validation (or its current result) + SiSi
        print(check)                                          # text for people; check.to_json() for agents

    The checks build on each other: SiSi's results are only meaningful for a model without validation errors; a
    validation made after the document's last change is reused (see ``PassDocument.current_validation``). A
    snapshot is checked by SiSi only: it cannot be validated (ValueError if the options ask for it).
    """
    from . import run

    options = options or ModelCheckOptions()
    settings = SiSiSettings.model_check().with_max_recursion_depth(options.depth)
    if isinstance(model, ProcessSnapshot):
        if options.validation:
            raise ValueError("A snapshot cannot be validated: check the process model instead")
        return ModelCheckReport(model.iri, options.depth, None, False, True, run(model, settings).findings)
    validation = None
    reused = False
    if options.validation:
        doc = model.document
        validation = doc.current_validation
        reused = validation is not None
        if validation is None:
            validation = doc.validate()
        log.info("Model check of %s: validation %s: %d error(s), %d warning(s)", model.iri,
                 "reused (the document has not changed since)" if reused else "run", len(validation.errors),
                 len(validation.warnings))
        if not validation.conforms and not options.simulate_despite_validation_errors:
            log.info("Model check of %s: SiSi not run because of the validation errors", model.iri)
            return ModelCheckReport(model.iri, options.depth, validation, reused, False, None)
    return ModelCheckReport(model.iri, options.depth, validation, reused, True, run(model, settings).findings)


def _string(s: str) -> str:
    """A JSON string escaped as JavaScript's JSON.stringify and Java's port escape it: quote, backslash, \\b \\f \\n
    \\r \\t, other characters below U+0020 as \\u00xx (lowercase); everything else as it is."""
    return json.dumps(s, ensure_ascii=False)


def _bool(b: bool) -> str:
    return "true" if b else "false"
