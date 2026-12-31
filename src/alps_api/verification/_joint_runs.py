"""The runs of several subjects that work together, as a graph (rule S11; the Java module's JointRuns). A situation is
the state each of them is in and the messages between them that wait in an input pool. A node of the graph is a step that
led to a situation: one subject left a state and entered the next one."""

from __future__ import annotations

from collections.abc import Callable, Collection, Iterable
from typing import TYPE_CHECKING, NamedTuple

from ..elements import TransitionKind
from ._views import Element, State, Subject, Transition

if TYPE_CHECKING:
    from ._behavior_check import _Parts

#: More steps than this would take too long.
_MAX_NODES = 150_000
#: So many equal messages may wait; see ``unbounded``.
_MAX_WAITING = 2
#: More news than this are not followed; then everything may come from outside at any time.
_MAX_NEWS = 31


class Node(NamedTuple):
    """A step. ``left`` and ``by`` are missing (-1, None) for the start, where every part enters its first state."""

    situation: int
    entered: tuple[int, ...]
    left: int
    by: Transition | None


#: The number of a node and what the run remembers there
Step = tuple[int, int]
#: The steps found, each with the one before it
Steps = dict[Step, "Step | None"]
#: The memory after a step, from the step and the memory before
Memory = Callable[[Node, int], int]
Test = Callable[[int, int], bool]


def nothing(_node: Node, _memory: int) -> int:
    return 0


def never(_node: int, _memory: int) -> bool:
    return False


class _Channel(NamedTuple):
    """Messages of one kind from one part to another."""

    origin: int
    to: int
    message: Element | None


class _News(NamedTuple):
    """That a part tells something to a subject outside."""

    origin: int
    outsider: str


class JointRuns:
    def __init__(self, parts: _Parts, unbounded: bool, after_news: bool):
        """``unbounded``: whether two waiting messages stand for two or more. This allows all possible runs and maybe
        others. ``after_news``: whether what comes from outside may have to wait until another part has sent something
        there."""
        self._parts = parts
        self._count = len(parts.subjects)
        self._unbounded = unbounded
        self._after_news = after_news
        self._channels: dict[_Channel, int] = {}
        self._news: dict[_News, int] = {}
        self._conditions: dict[Transition, int] = {}
        self._partners_of: dict[tuple[Transition, int], dict[int, None]] = {}
        self._aside: dict[int, bool] = {}
        self.informed: dict[Subject, None] = {}
        """Subjects outside through which one part may have to wait for another."""
        self._numbers: dict[tuple[int, ...], int] = {}
        self._situations: list[tuple[int, ...]] = []
        self._next: list[list[int]] = []
        self._ends: list[bool] = []
        self.nodes: list[Node] = []
        self._node_numbers: dict[tuple[int, Transition], int] = {}
        # the nodes that enter a state, and those that leave one by a transition
        self._entering: dict[int, list[int]] = {}
        self._leaving: dict[tuple[int, Transition | None], list[int]] = {}
        self._before: Steps = {}
        self.incomplete = False
        """Whether runs were left out, because too many messages were waiting."""
        self.too_large = False
        self._read_messages()
        first = tuple(parts.initial(p) for p in range(self._count))
        start = first + (0,) * (len(self._channels) + 1)
        self._add_node(Node(self._situation(start), first, -1, None))
        s = 0
        while s < len(self._situations) and not self.too_large:
            self._expand(s)
            s += 1
        if not self.too_large:
            self._before = self.explore([0], nothing, never)

    # ---------------------------------------------------------------- messages

    def _partners(self, t: Transition, own: int) -> dict[int, None]:
        """The parts a transition can exchange its message with; -1 stands for everybody outside."""
        known = self._partners_of.get((t, own))
        if known is None:
            known = self._partners_of[t, own] = self._find_partners(t, own)
        return known

    def _find_partners(self, t: Transition, own: int) -> dict[int, None]:
        result: dict[int, None] = {}
        if t.partner is None:
            result[-1] = None
            if t.kind is TransitionKind.RECEIVE:
                result.update(dict.fromkeys(range(self._count)))
        else:
            subjects = self._parts.subjects
            for s in t.partner.content or (t.partner,):
                if not s.is_group or not s.members:
                    result[subjects.index(s) if s in subjects else -1] = None
        if own in result:
            del result[own]
            result[-1] = None
        return result

    def _read_messages(self) -> None:
        parts = self._parts
        receives: list[tuple[Transition, int]] = []
        seen = {parts.initial(p) for p in range(self._count)}
        todo = [parts.initial(p) for p in range(self._count)]
        for state in todo:  # grows meanwhile
            own = parts.part(state)
            for t in parts.exits(state):
                target = parts.target(t)
                if target not in seen:
                    seen.add(target)
                    todo.append(target)
                if t.kind is TransitionKind.SEND:
                    for p in self._partners(t, own):
                        if p >= 0:
                            self._channels.setdefault(_Channel(own, p, t.message_type), len(self._channels))
                        else:
                            for outsider in self._outsiders(t):
                                self._news.setdefault(_News(own, outsider), len(self._news))
                elif t.kind is TransitionKind.RECEIVE and -1 in self._partners(t, own):
                    receives.append((t, own))
        if len(self._news) > _MAX_NEWS:
            return
        for t, receiver in receives:
            if t.partner is None or parts.is_in_specification(t):
                continue
            needed = 0
            for news, n in self._news.items():
                if news.origin == receiver:
                    continue
                reached = self._reached_from(news.outsider)
                if any(o in reached for o in self._outsiders(t)):
                    needed |= 1 << n
            if needed:
                self._conditions[t] = needed
                self.informed[t.partner] = None

    def _outsiders(self, t: Transition) -> dict[str, None]:
        if t.partner is None:
            return {}
        return {s.iri: None for s in (t.partner, *t.partner.content) if s not in self._parts.subjects}

    def _reached_from(self, outsider: str) -> set[str]:
        """Everybody outside who may learn of something this subject was told."""
        result = {outsider}
        more = True
        while more:
            more = False
            for e in self._parts.exchanges:
                assert e.sender is not None and e.receiver is not None
                if (e.sender.iri in result and e.receiver not in self._parts.subjects
                        and e.receiver.iri not in result):
                    result.add(e.receiver.iri)
                    more = True
        return result

    # ---------------------------------------------------------------- building

    def _situation(self, values: tuple[int, ...]) -> int:
        known = self._numbers.get(values)
        if known is None:
            known = self._numbers[values] = len(self._situations)
            self._situations.append(values)
        return known

    def _expand(self, number: int) -> None:
        parts, count = self._parts, self._count
        now = self._situations[number]
        for p in range(count):
            if self._is_aside(now[p]):
                t = parts.exits(now[p])[0]
                self._next.append([self._node(self._moved(now, p, t), now[p], t)])
                self._ends.append(False)
                self.too_large |= len(self.nodes) > _MAX_NODES
                return
        steps: dict[int, None] = {}
        end = True
        for p in range(count):
            state = now[p]
            some = False
            must_go_on = False  # a message for it is waiting
            is_open = False  # what it waits for may still come, or was left out
            for t in parts.exits(state):
                if t.kind is TransitionKind.SEND:
                    for partner in self._partners(t, p):
                        then = self._moved(now, p, t)
                        if partner >= 0:
                            c = count + self._channels[_Channel(p, partner, t.message_type)]
                            if then[c] < _MAX_WAITING:
                                then[c] += 1
                            elif not self._unbounded:
                                self.incomplete = True
                                is_open = True
                                continue
                        elif self._after_news and len(self._news) <= _MAX_NEWS:
                            for outsider in self._outsiders(t):
                                then[-1] |= 1 << self._news[_News(p, outsider)]
                        steps[self._node(then, state, t)] = None
                        some = True
                elif t.kind is TransitionKind.RECEIVE:
                    partners = self._partners(t, p)
                    for channel, i in self._channels.items():
                        c = count + i
                        if (channel.to != p or now[c] == 0 or channel.origin not in partners
                                or not parts.fits(channel.message, t.message_type)):
                            continue
                        must_go_on = True
                        then = self._moved(now, p, t)
                        then[c] -= 1
                        steps[self._node(then, state, t)] = None
                        some = True
                        if self._unbounded and now[c] == _MAX_WAITING:
                            steps[self._node(self._moved(now, p, t), state, t)] = None
                    if -1 in partners:
                        needed = self._conditions.get(t, 0) if self._after_news else 0
                        if needed == 0 or now[-1] & needed:
                            steps[self._node(self._moved(now, p, t), state, t)] = None
                            some = True
                        else:
                            is_open = True
                else:
                    steps[self._node(self._moved(now, p, t), state, t)] = None
                    some = True
            stuck = not some and not is_open
            end = end and (stuck or parts.state(state).is_end_state and not must_go_on)
        self._next.append(list(steps))
        self._ends.append(end)
        self.too_large |= len(self.nodes) > _MAX_NODES

    def _is_aside(self, state: int) -> bool:
        """Whether a part is in a state where only one thing can happen, which matters neither to X nor to the other
        parts. Then it makes no difference when it happens, and only the runs where it happens at once are followed."""
        known = self._aside.get(state)
        if known is None:
            known = self._aside[state] = self._find_aside(state)
        return known

    def _find_aside(self, state: int) -> bool:
        # Not in a circle of such states: the others would never get their turn.
        seen: set[int] = set()
        now = state
        while self._is_aside_alone(now):
            if now in seen:
                return False
            seen.add(now)
            now = self._parts.target(self._parts.exits(now)[0])
        return bool(seen)

    def _is_aside_alone(self, state: int) -> bool:
        parts = self._parts
        exits = parts.exits(state)
        if (len(exits) != 1 or parts.state(state).is_end_state or parts.matters(state)
                or parts.matters(parts.target(exits[0]))):
            return False
        t = exits[0]
        if t.kind not in (TransitionKind.SEND, TransitionKind.RECEIVE):
            return True
        # What is told outside, or awaited from there, matters if others may depend on it.
        return (list(self._partners(t, parts.part(state))) == [-1]
                and not (self._after_news and (t.kind is TransitionKind.SEND or t in self._conditions)))

    def _moved(self, now: tuple[int, ...], part: int, t: Transition) -> list[int]:
        then = list(now)
        then[part] = self._parts.target(t)
        return then

    def _node(self, then: list[int], left: int, by: Transition) -> int:
        s = self._situation(tuple(then))
        known = self._node_numbers.get((s, by))
        if known is None:
            known = self._node_numbers[s, by] = self._add_node(Node(s, (self._parts.target(by),), left, by))
        return known

    def _add_node(self, node: Node) -> int:
        number = len(self.nodes)
        self.nodes.append(node)
        for state in dict.fromkeys(node.entered):
            self._entering.setdefault(state, []).append(number)
        self._leaving.setdefault((node.left, node.by), []).append(number)
        return number

    # ---------------------------------------------------------------- searching

    def next(self, node: int) -> list[int]:
        return self._next[self.nodes[node].situation]

    def can_end(self, node: int) -> bool:
        """Whether everything can stop here: every part is in an end state or waits for a message that never comes."""
        return self._ends[self.nodes[node].situation]

    def unfinished(self, node: int) -> list[State]:
        """The states of the parts that are not in an end state after a step."""
        states = map(self._parts.state, self._situations[self.nodes[node].situation][:self._count])
        return [s for s in states if not s.is_end_state]

    def entering(self, state: int) -> list[int]:
        """The nodes that enter a state."""
        return self._entering.get(state, [])

    def leaving(self, state: int, by: Transition) -> list[int]:
        """The nodes that leave a state by this transition."""
        return self._leaving.get((state, by), [])

    def explore(self, start: Iterable[int], memory: Memory, stop: Test) -> Steps:
        """All steps from these on, each with the one before it. The memory of the first ones starts with 0."""
        nodes = self.nodes
        result: Steps = {}
        for n in start:
            result.setdefault((n, memory(nodes[n], 0)), None)
        todo = list(result)
        for s in todo:  # grows meanwhile
            node, m = s
            if stop(node, m):
                continue
            for n in self.next(node):
                t = (n, memory(nodes[n], m))
                if t not in result:
                    result[t] = s
                    todo.append(t)
        return result

    def hopeful(self, steps: Collection[Step], memory: Memory, owing: Test, stop: Test) -> set[Step]:
        """The steps from which a step can be reached that owes nothing."""
        back: dict[Step, list[Step]] = {}
        good: set[Step] = set()
        for s in steps:
            node, m = s
            if not owing(node, m):
                good.add(s)
            if stop(node, m):
                continue
            for n in self.next(node):
                back.setdefault((n, memory(self.nodes[n], m)), []).append(s)
        todo = list(good)
        while todo:
            for s in back.get(todo.pop(), ()):
                if s not in good:
                    good.add(s)
                    todo.append(s)
        return good

    def run(self, steps: Steps, end: Step) -> list[int]:
        """The run from the very start to a step found by ``explore``."""
        run = []
        s: Step | None = end
        while s is not None:
            run.append(s[0])
            s = steps[s]
        s = self._before.get((run[-1], 0))
        while s is not None:
            run.append(s[0])
            s = self._before[s]
        run.reverse()
        return run
