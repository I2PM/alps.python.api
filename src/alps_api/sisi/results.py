"""What a SiSi run gives: settings, times, findings and the results per subject."""

from __future__ import annotations

from dataclasses import dataclass, field, replace
from datetime import timedelta
from enum import Enum

from ._java import fixed, jround

_NANOS_PER_DAY = 24.0 * 60 * 60 * 1_000_000_000


@dataclass(frozen=True)
class SiSiSettings:
    """Settings of a SiSi run, with the defaults of the Visio add-in."""

    max_recursion_depth: int = 3
    """How often one state may occur on one path before the path is cut off (loops)."""
    sigmas_for_min_max: int = 6
    """Without min or max, they are mean -/+ this many standard deviations."""
    use_absolute_min_max: bool = True
    """Min and max of a state are those of its shortest and longest path, instead of chance-weighted averages."""
    warning_level_for_path_chances: float = 0.9
    """Report a subject whose chances to reach an end state add up to less."""
    max_path_steps: int = 200_000
    """How many steps (states as visited on one path) all paths of a run may have together. Their number can double with
    every choice, so without a limit a small model could use up the memory; a behavior beyond the limit is reported and
    not simulated. The largest real models known need about 16,000 at depth 5."""

    def with_max_recursion_depth(self, depth: int) -> SiSiSettings:
        return replace(self, max_recursion_depth=depth)

    @staticmethod
    def model_check() -> SiSiSettings:
        """The settings of the Visio add-in's Model Check button: depth 2, 1 sigma, absolute min/max, warning below
        90%. Its times are not meant to be read, only its findings (see :func:`alps_api.sisi.model_check`)."""
        return SiSiSettings(2, 1, True, 0.9)

    def with_absolute_min_max(self, absolute: bool) -> SiSiSettings:
        return replace(self, use_absolute_min_max=absolute)

    def with_max_path_steps(self, steps: int) -> SiSiSettings:
        """These settings with another limit of path steps; more need more memory and time."""
        return replace(self, max_path_steps=steps)


@dataclass(frozen=True)
class TimeStats:
    """A simulated time: mean, standard deviation, minimum and maximum, and whether SiSi could determine it fully
    (``known`` is False while a part, such as the waiting time for an answer, is still unknown).

    The values are kept in nanoseconds, as in the Java port, so both report the same numbers.
    """

    mean_nanos: int
    standard_deviation_nanos: int
    min_nanos: int
    max_nanos: int
    known: bool

    @staticmethod
    def from_days(mean: float, sd: float, min_: float, max_: float, known: bool) -> TimeStats:
        return TimeStats(_nanos(mean), _nanos(sd), _nanos(min_), _nanos(max_), known)

    @property
    def mean(self) -> timedelta:
        return _delta(self.mean_nanos)

    @property
    def standard_deviation(self) -> timedelta:
        return _delta(self.standard_deviation_nanos)

    @property
    def min(self) -> timedelta:
        return _delta(self.min_nanos)

    @property
    def max(self) -> timedelta:
        return _delta(self.max_nanos)

    @property
    def mean_hours(self) -> float:
        """The mean in hours, as a number (convenient for reports and comparisons)."""
        return self.mean_nanos / 3_600_000_000_000

    def __str__(self) -> str:
        return (f"mean {format_hours(self.mean_nanos)}, sd {format_hours(self.standard_deviation_nanos)}, min"
                f" {format_hours(self.min_nanos)}, max {format_hours(self.max_nanos)}"
                + ("" if self.known else " (not fully known)"))


TimeStats.ZERO = TimeStats(0, 0, 0, 0, True)  # type: ignore[attr-defined]


def _nanos(days: float) -> int:
    return jround(days * _NANOS_PER_DAY)


def _delta(nanos: int) -> timedelta:
    return timedelta(microseconds=nanos / 1000)


def format_hours(nanos: int) -> str:
    """Like SiSi's hour format: hours and minutes, e.g. 26:05 h."""
    minutes = jround(nanos / 60_000_000_000)
    hours = int(minutes / 60)  # Java's integer division truncates toward zero
    return f"{hours}:{abs(minutes - hours * 60):02d} h"


@dataclass(frozen=True)
class CostStats:
    """Simulated costs per execution, in the currency of the model."""

    mean: float
    standard_deviation: float
    min: float
    max: float


CostStats.ZERO = CostStats(0.0, 0.0, 0.0, 0.0)  # type: ignore[attr-defined]


@dataclass(frozen=True)
class CategoryTime:
    """The simulated time spent in states of one element category, in total and by kind of state."""

    name: str
    total: TimeStats
    do_states: TimeStats
    send_states: TimeStats
    receive_states: TimeStats


class Severity(Enum):
    NOTE = 0
    WARNING = 1
    ERROR = 2


class Section(Enum):
    """The sections of the Visio add-in's model check report, in the order of a run. Construction problems come
    first and should be fixed first: the findings of the later sections are often consequences of them."""

    CONSTRUCTION = 0
    """Found while setting up the subjects and building their paths: the structure of the model is broken."""
    ADDITIONAL = 1
    """Found while working out the communication between the subjects (responses, triggers, guards)."""
    RUNTIME_CHANCE = 2
    """Found while calculating each subject's runtime: chances of paths and end states."""


@dataclass(frozen=True)
class Finding:
    """One finding of SiSi's model check, as the Visio add-in reports it while building the paths."""

    section: Section
    """Where the Visio add-in lists it: the phase of the run in which SiSi found it."""
    severity: Severity
    subject: str
    """The subject whose behavior the finding is in (its name)."""
    element_iri: str
    """The element it is about, or empty."""
    message: str

    def __str__(self) -> str:
        return f"{self.severity.name} [{self.subject}] {self.message}"


@dataclass(frozen=True)
class SubjectResult:
    """What SiSi computed for one subject (what the add-in writes into the subject shape and its Excel report)."""

    name: str
    iri: str
    simulated: bool
    """Whether a path tree could be built (a start state exists and a path ends)."""
    active_duration: TimeStats
    """The time of one run of the subject's behavior, including waiting for messages."""
    waiting_duration: TimeStats
    """The part of it spent waiting for messages (inactive time)."""
    waiting_until_activation: TimeStats
    """For a subject that starts by receiving: the time until its first message arrives."""
    billed_duration: TimeStats
    costs: CostStats
    vsm_main_processing: TimeStats
    vsm_secondary_processing: TimeStats
    vsm_waiting: TimeStats
    category: str
    category_times: tuple[CategoryTime, ...]
    vsm_properties: dict[str, str]
    response_paths_known: bool
    first_send_paths_known: bool
    end_state_chances: dict[str, float]
    """The chance to end in each end state, by state ID."""
    sum_of_end_state_chances: float
    path_tree_size: int
    path_tree_depth: int


@dataclass(frozen=True)
class MessageCategoryTime:
    """Transmission times of the messages of one element category."""

    name: str
    messages: int
    time: TimeStats


@dataclass(frozen=True)
class ValueStreamSummary:
    """SiSi's value stream (VSM) summary of a process model."""

    message_transmission: TimeStats
    conveyance_internal: int
    """Nanoseconds; see the timedelta properties."""
    conveyance_external: int
    information_flow_internal: int
    information_flow_external: int
    main_processing: TimeStats
    secondary_processing: TimeStats
    waiting: TimeStats
    message_categories: tuple[MessageCategoryTime, ...]
    process_categories: tuple[CategoryTime, ...]


@dataclass(frozen=True)
class SimulationResult:
    """The result of a SiSi run: the times and chances per subject and the findings of the model check."""

    subjects: tuple[SubjectResult, ...]
    findings: tuple[Finding, ...]
    value_stream: ValueStreamSummary | None
    settings: SiSiSettings = field(default_factory=SiSiSettings)

    def subject(self, name: str) -> SubjectResult | None:
        """The result for a subject, by label or ID."""
        return next((s for s in self.subjects if s.name == name), None)

    def findings_of(self, kind: Severity | Section) -> list[Finding]:
        """The findings of one severity, or of one section of the model check (such as the construction
        problems)."""
        if isinstance(kind, Section):
            return [f for f in self.findings if f.section is kind]
        return [f for f in self.findings if f.severity is kind]

    def report(self) -> str:
        """A plain-text report like SiSi's: results per subject, then the model check."""
        lines: list[str] = []
        for s in self.subjects:
            lines.append(f"#### {s.name}")
            if not s.simulated:
                lines.append("  not simulated")
                continue
            lines.append(f"  active duration:  {s.active_duration}")
            lines.append(f"  waiting:          {s.waiting_duration}")
            lines.append(f"  until activation: {s.waiting_until_activation}")
            lines.append(f"  billed:           {s.billed_duration}")
            lines.append(f"  costs:            mean {fixed(s.costs.mean, 2)}, min {fixed(s.costs.min, 2)}, max"
                         f" {fixed(s.costs.max, 2)}")
            lines.append(f"  VSM main/secondary/waiting: {format_hours(s.vsm_main_processing.mean_nanos)} /"
                         f" {format_hours(s.vsm_secondary_processing.mean_nanos)} /"
                         f" {format_hours(s.vsm_waiting.mean_nanos)}")
            for c in s.category_times:
                lines.append(f"  category {c.name}: {format_hours(c.total.mean_nanos)}")
            for state, chance in s.end_state_chances.items():
                lines.append(f"  end state {state}: {fixed(chance * 100, 2)}%")
            lines.append(f"  sum of end state chances: {fixed(s.sum_of_end_state_chances * 100, 2)}%")
        v = self.value_stream
        if v is not None:
            lines.append(f"#### Value stream: messages {format_hours(v.message_transmission.mean_nanos)}, main"
                         f" processing {format_hours(v.main_processing.mean_nanos)}, secondary"
                         f" {format_hours(v.secondary_processing.mean_nanos)}, waiting"
                         f" {format_hours(v.waiting.mean_nanos)}")
        lines.append(f"#### Model check: {len(self.findings)} finding(s)")
        return "\n".join(lines) + "\n" + "\n".join(f"  {f}" for f in self.findings)
