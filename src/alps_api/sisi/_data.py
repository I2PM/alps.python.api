"""Reads the SimpleSim values the ALPS ontology defines from snapshot elements (port of SimpleSimData).

Durations become fractions of a day, as in SiSi; chances are fractions (0..1).
"""

from __future__ import annotations

import math
import re

from ..elements import TransitionKind
from ..snapshot import ElementSnapshot, TransitionSnapshot
from ._distribution import Distribution
from ._java import jmax, parse_double, trim

ALPS = "http://www.imi.kit.edu/abstract-pass-ont#"
DURATION_MEAN = ALPS + "hasSimpleSimDurationMeanValue"
DURATION_DEVIATION = ALPS + "hasSimpleSimDurationDeviation"
DURATION_MIN = ALPS + "hasSimpleSimDurationMinValue"
DURATION_MAX = ALPS + "hasSimpleSimDurationMaxValue"
TRANSMISSION_MEAN = ALPS + "hasSimpleSimTransmissionDurationMeanValue"
TRANSMISSION_DEVIATION = ALPS + "hasSimpleSimTransmissionDurationDeviation"
TRANSMISSION_MIN = ALPS + "hasSimpleSimTransmissionDurationMinValue"
TRANSMISSION_MAX = ALPS + "hasSimpleSimTransmissionDurationMaxValue"
CHOICE_CHANCE = ALPS + "hasSimpleSimChoiceChance"
END_STAY_CHANCE = ALPS + "hasSimpleSimEndStayChance"
BILLED_WAITING_TIME = ALPS + "hasSimpleSimBilledWaitingTime"
COST_PER_EXECUTION = ALPS + "hasSimpleSimCostPerExecution"
VSM_TIME_CATEGORY = ALPS + "hasSimpleSimVSMTimeCategory"
VSM_MESSAGE_TYPE = ALPS + "hasSimpleSimVSMMessageType"
VSM_SUBJECT_TYPE = ALPS + "hasSimpleSimVSMSubjectType"
VSM_QUALITY_RATE = ALPS + "hasSimpleSimVSMQualityRate"
VSM_PROCESS_QUANTITY = ALPS + "hasSimpleSimVSMProcessQuantity"
VSM_AVAILABILITY = ALPS + "hasSimpleSimVSMAvailability"
VSM_INVENTORY = ALPS + "hasSimpleSimVSMInventory"
OPTIONAL_TO_START = "http://www.i2pm.net/standard-pass-ont#isOptionalToStartChoiceSegmentPath"
INTERFACE_RESPONSES = ALPS + "hasSimpleSimInterfaceSubjectResponseDefinition"

VSM_STANDARD, VSM_MAIN, VSM_SECONDARY, VSM_WAITING = 0, 1, 2, 3

#: The chance SiSi uses for a transition without a choice chance: almost 0, to avoid a true 0.
DEFAULT_CHOICE_CHANCE = 0.0000001

_N = r"([0-9]+(?:[.,][0-9]+)?)"
_DAY_TIME = re.compile(rf"(-)?P(?:{_N}Y)?(?:{_N}M)?(?:{_N}D)?(?:T(?:{_N}H)?(?:{_N}M)?(?:{_N}S)?)?")


def state_duration(e: ElementSnapshot, sigmas: int) -> Distribution:
    """The duration of a state as SiSi reads it: mean and deviation; without them but with a max, a uniform
    distribution between min and max; else min and max default to mean -/+ sigmas deviations (min not below 0)."""
    return _duration(e, DURATION_MEAN, DURATION_DEVIATION, DURATION_MIN, DURATION_MAX, sigmas)


def transmission_duration(e: ElementSnapshot, sigmas: int) -> Distribution:
    return _duration(e, TRANSMISSION_MEAN, TRANSMISSION_DEVIATION, TRANSMISSION_MIN, TRANSMISSION_MAX, sigmas)


def _duration(e: ElementSnapshot, mean_iri: str, deviation_iri: str, min_iri: str, max_iri: str,
              sigmas: int) -> Distribution:
    d = Distribution()
    d.mean = _days(e, mean_iri)
    d.standard_deviation = _days(e, deviation_iri)
    if d.mean <= 0 and d.standard_deviation <= 0:
        uniform_max = _days(e, max_iri)
        uniform_min = jmax(0, _days(e, min_iri))
        if uniform_max > 0 and uniform_max >= uniform_min:
            d.min = uniform_min
            d.max = uniform_max
            d.mean = (uniform_min + uniform_max) / 2
            d.standard_deviation = (uniform_max - uniform_min) / math.sqrt(12)
            d.known = True
            return d
    d.max = _days(e, max_iri)
    if not d.max > 0:
        d.max = d.mean + d.standard_deviation * sigmas
    d.min = _days(e, min_iri)
    if not d.min > 0:
        d.min = jmax(0, d.mean - d.standard_deviation * sigmas)
    d.known = True
    return d


def vsm_time_category(e: ElementSnapshot) -> int:
    value = trim(e.value(VSM_TIME_CATEGORY) or "").lower()
    if value.startswith("main"):
        return VSM_MAIN
    if value.startswith("secondary"):
        return VSM_SECONDARY
    if value.startswith("waiting") or "waiting" in value:
        return VSM_WAITING
    if re.fullmatch("[0-3]", value):
        return int(value)
    return VSM_STANDARD


def chance(e: ElementSnapshot, property_iri: str) -> float | None:
    """A chance (0..1) or number stated for the element, if any."""
    value = e.value(property_iri)
    return _number(value) if value is not None else None


def cost_per_execution(e: ElementSnapshot) -> float:
    found = chance(e, COST_PER_EXECUTION)
    return found if found is not None else 0.0


def timeout(t: TransitionSnapshot) -> float:
    """The timeout of a time transition in fractions of a day (0 if it has none or it cannot be read)."""
    if t.timeout is None:
        return 0.0
    days = parse_days(t.timeout)
    return days if days is not None else 0.0


def is_duration_timeout(t: TransitionSnapshot) -> bool:
    """Whether a time transition is a timeout of the duration type, the only type SimpleSim can evaluate."""
    if t.kind is not TransitionKind.TIME:
        return False
    return not any("Reminder" in iri for iri in t.type_iris)


def _days(e: ElementSnapshot, property_iri: str) -> float:
    value = e.value(property_iri)
    days = parse_days(value) if value is not None else None
    return days if days is not None else 0.0


def parse_days(lexical: str) -> float | None:
    """Reads an xsd duration into fractions of a day. Lenient like the Visio add-in, whose exports can contain a
    decimal comma (PT5M2,4S). Years count 365 days and months 30."""
    text = trim(lexical)
    m = _DAY_TIME.fullmatch(text)
    if m is None or text == "P" or text.endswith("T"):
        return None
    days = (_part(m.group(2)) * 365 + _part(m.group(3)) * 30 + _part(m.group(4))
            + _part(m.group(5)) / 24 + _part(m.group(6)) / (24 * 60) + _part(m.group(7)) / (24 * 60 * 60))
    return -days if m.group(1) is not None else days


def _part(number: str | None) -> float:
    return 0.0 if number is None else float(number.replace(",", "."))


def _number(lexical: str) -> float | None:
    return parse_double(trim(lexical).replace(",", "."))
