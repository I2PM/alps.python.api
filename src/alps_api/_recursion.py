"""Runs a task that recurses deeply (SiSi along its paths, rdflib's Turtle parser along nested brackets), whatever
the caller has used of its own stack and recursion limit."""

from __future__ import annotations

import sys
import threading
from collections.abc import Callable
from typing import TypeVar

T = TypeVar("T")

_LIMIT = 10_000
"""Frames; three times what the limits of documents (_limits) and of SiSi's paths allow to need."""
_STACK_SIZE = 128 * 1024 * 1024
"""Bytes; only reserved, used as needed. Up to Python 3.10 every Python call takes a part of it."""

_lock = threading.Lock()
_running = 0
_limit_before = 0


def with_deep_recursion(task: Callable[[], T]) -> T:
    """The result (or exception) of the task, run in a thread of its own with a large stack. Python has one recursion
    limit for all threads: it is raised while such tasks run, and set back after the last of them."""
    result: list[T] = []
    error: list[BaseException] = []

    def work() -> None:
        try:
            result.append(task())
        except BaseException as e:  # noqa: BLE001 - re-raised in the calling thread
            error.append(e)

    _raise_limit()
    try:
        _start(work).join()
    finally:
        _restore_limit()
    if error:
        raise error[0]
    return result[0]


def _start(work: Callable[[], None]) -> threading.Thread:
    with _lock:  # the stack size is a setting for all new threads
        previous = threading.stack_size()
        try:
            threading.stack_size(_STACK_SIZE)
            thread = threading.Thread(target=work, name="alps-deep-recursion")
            thread.start()
        finally:
            threading.stack_size(previous)
    return thread


def _raise_limit() -> None:
    global _running, _limit_before
    with _lock:
        if _running == 0:
            _limit_before = sys.getrecursionlimit()
            sys.setrecursionlimit(max(_limit_before, _LIMIT))
        _running += 1


def _restore_limit() -> None:
    global _running
    with _lock:
        _running -= 1
        if _running == 0:
            sys.setrecursionlimit(_limit_before)
