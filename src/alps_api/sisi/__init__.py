"""SiSi (SimpleSim) for Python: the model check and time/chance simulation of the ALPS Visio add-in, working on
alps-python-api models instead of Visio drawings. Experimental (0.x), like the Java port it follows.

::

    from alps_api import PassDocument
    from alps_api import sisi

    doc = PassDocument.load("model.owl")
    result = sisi.run(doc.process_models[0])
    print(result.report())

It computes, for each subject, the time of one run of its behavior (including waiting for messages from others),
its waiting and billed times, costs, the chances to end in each end state, value stream (VSM) times and the times
per element category; and it reports modelling problems it finds while building the paths. The results are
identical to the Java port (alps-sisi), which ports the Visio add-in's VBA.
"""

from __future__ import annotations

import sys
import threading

from ..elements import ProcessModel
from ..snapshot import ProcessSnapshot
from . import reports
from .results import (
    CategoryTime,
    CostStats,
    Finding,
    MessageCategoryTime,
    Severity,
    SimulationResult,
    SiSiSettings,
    SubjectResult,
    TimeStats,
    ValueStreamSummary,
)

__all__ = ["run", "SiSiSettings", "SimulationResult", "SubjectResult", "TimeStats", "CostStats", "CategoryTime",
           "Finding", "Severity", "ValueStreamSummary", "MessageCategoryTime", "reports"]


def run(model: ProcessModel | ProcessSnapshot, settings: SiSiSettings | None = None) -> SimulationResult:
    """Runs SiSi on a process model of a document, or on a snapshot (element categories are then named by their
    IDs, because a snapshot does not hold the labels of the category classes)."""
    from ._engine import Simulation

    settings = settings or SiSiSettings()
    if isinstance(model, ProcessSnapshot):
        simulation = Simulation(model, settings)
    else:
        simulation = Simulation(model.snapshot(), settings, model.document.label_of)
    return _with_deep_recursion(simulation.run)


def _with_deep_recursion(task):
    """The path trees are walked recursively and can be deep (a state per step, loops unrolled); run with a larger
    stack and recursion limit than Python's defaults."""
    result: list = []
    error: list = []

    def work() -> None:
        limit = sys.getrecursionlimit()
        sys.setrecursionlimit(max(limit, 50_000))
        try:
            result.append(task())
        except BaseException as e:  # noqa: BLE001 - re-raised in the calling thread
            error.append(e)
        finally:
            sys.setrecursionlimit(limit)

    previous = threading.stack_size()
    for megabytes in (256, 128, 64):
        try:
            threading.stack_size(megabytes * 1024 * 1024)
            break
        except (ValueError, RuntimeError):
            continue
    try:
        thread = threading.Thread(target=work, name="sisi")
        thread.start()
    finally:
        threading.stack_size(previous)
    thread.join()
    if error:
        raise error[0]
    return result[0]
