"""Durations and costs as SiSi describes them (port of Distribution and CostDistribution of the Java SiSi).

Durations are in fractions of a day, as in the Visio add-in (1.0 = 24 hours). Mutable: the simulation builds
results by adding to them.
"""

from __future__ import annotations

import math

from ._java import jmax


class Distribution:
    __slots__ = ("mean", "standard_deviation", "max", "min", "known", "_base_variance", "_weighted_mean",
                 "_weighted_second_moment")

    def __init__(self) -> None:
        self.mean = 0.0
        self.standard_deviation = 0.0
        self.max = 0.0
        self.min = 0.0
        self.known = False
        self._base_variance = 0.0
        self._weighted_mean = 0.0
        self._weighted_second_moment = 0.0

    @staticmethod
    def known_zero() -> Distribution:
        d = Distribution()
        d.known = True
        return d

    @staticmethod
    def exactly(days: float) -> Distribution:
        d = Distribution.known_zero()
        d.mean = days
        d.min = days
        d.max = days
        return d

    def add(self, other: Distribution) -> None:
        """Sequence: this, then other."""
        self.mean += other.mean
        self.standard_deviation = math.sqrt(self.standard_deviation * self.standard_deviation
                                            + other.standard_deviation * other.standard_deviation)
        self.max += other.max
        self.min += other.min
        if self.known:
            self.known = other.known

    def add_weighted(self, other: Distribution, weight: float) -> None:
        """Adds weight times other (e.g. the usable share of a waiting time)."""
        self.mean += other.mean * weight
        self.standard_deviation = math.sqrt(self.standard_deviation * self.standard_deviation
                                            + other.standard_deviation * weight * other.standard_deviation * weight)
        self.max += other.max * weight
        self.min += other.min * weight
        if self.known:
            self.known = other.known

    def minus(self, other: Distribution) -> Distribution:
        """Subtracts a duration; no value becomes negative. The deviation stays 0, the result is not known."""
        result = Distribution()
        result.mean = jmax(0, self.mean - other.mean)
        result.min = jmax(0, self.min - other.min)
        result.max = jmax(0, self.max - other.max)
        return result

    def subtract(self, other: Distribution) -> None:
        self.mean = jmax(0, self.mean - other.mean)
        self.min = jmax(0, self.min - other.min)
        self.max = jmax(0, self.max - other.max)

    def begin_alternatives(self) -> None:
        """Starts combining alternatives (the child paths of a state); the current deviation is kept as base."""
        self._base_variance = self.standard_deviation * self.standard_deviation
        self._weighted_mean = 0.0
        self._weighted_second_moment = 0.0

    def add_alternative(self, other: Distribution, chance: float) -> None:
        """Adds one alternative with its chance (mixture)."""
        self.mean += other.mean * chance
        self.max += other.max * chance
        self.min += other.min * chance
        self._weighted_mean += chance * other.mean
        self._weighted_second_moment += chance * (other.standard_deviation * other.standard_deviation
                                                  + other.mean * other.mean)
        mixture_variance = jmax(0, self._weighted_second_moment - self._weighted_mean * self._weighted_mean)
        self.standard_deviation = math.sqrt(self._base_variance + mixture_variance)
        if self.known:
            self.known = other.known

    def copy(self) -> Distribution:
        d = Distribution()
        d.mean = self.mean
        d.standard_deviation = self.standard_deviation
        d.min = self.min
        d.max = self.max
        d.known = self.known
        return d

    def to_stats(self):
        from .results import TimeStats

        return TimeStats.from_days(self.mean, self.standard_deviation, self.min, self.max, self.known)


class CostDistribution:
    __slots__ = ("mean", "standard_deviation", "max", "min", "known", "_base_variance", "_weighted_mean",
                 "_weighted_second_moment")

    def __init__(self) -> None:
        self.mean = 0.0
        self.standard_deviation = 0.0
        self.max = 0.0
        self.min = 0.0
        self.known = False
        self._base_variance = 0.0
        self._weighted_mean = 0.0
        self._weighted_second_moment = 0.0

    @staticmethod
    def of(cost_per_execution: float) -> CostDistribution:
        c = CostDistribution()
        c.mean = cost_per_execution
        c.min = cost_per_execution
        c.max = cost_per_execution
        c.known = True
        return c

    def add(self, other: CostDistribution) -> None:
        self.mean += other.mean
        self.standard_deviation = math.sqrt(self.standard_deviation * self.standard_deviation
                                            + other.standard_deviation * other.standard_deviation)
        self.max += other.max
        self.min += other.min
        if self.known:
            self.known = other.known

    def begin_alternatives(self) -> None:
        self._base_variance = self.standard_deviation * self.standard_deviation
        self._weighted_mean = 0.0
        self._weighted_second_moment = 0.0

    def add_alternative(self, other: CostDistribution, chance: float) -> None:
        self.mean += other.mean * chance
        self.max += other.max * chance
        self.min += other.min * chance
        self._weighted_mean += chance * other.mean
        self._weighted_second_moment += chance * (other.standard_deviation * other.standard_deviation
                                                  + other.mean * other.mean)
        mixture_variance = jmax(0, self._weighted_second_moment - self._weighted_mean * self._weighted_mean)
        self.standard_deviation = math.sqrt(self._base_variance + mixture_variance)
        if self.known:
            self.known = other.known

    def to_stats(self):
        from .results import CostStats

        return CostStats(self.mean, self.standard_deviation, self.min, self.max)
