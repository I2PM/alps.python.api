"""Three-way merge of PASS documents: two edits (``ours``, ``theirs``) of a common earlier version (``base``) are
combined into one document, and the places where both edits collide are reported as conflicts. The rules are those
of alps.conformance's FORMAT.md, the same in every PASS library:

- What either side removed is removed, what either side added is added. The documents are compared by the
  statements of their canonical form, so the direction in which a tool wrote a link does not matter.
- ``VALUE``: both sides changed a value that can only have one (a label in one language, a transition's target, a
  behavior's initial state, a duration, ...) differently. The merged document then has both values.
- ``DELETED``: one side deleted an element that the other side changed.
- ``INVALID``: the merged document has a validation error that neither side had.

::

    result = PassMerge.three_way(base, ours, theirs)
    result.merged.save("model.ttl", RdfFormat.CANONICAL_TURTLE)
    for conflict in result.conflicts:
        print(conflict)
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import Enum

from . import _canonical
from .document import PassDocument
from .elements import utf16_key
from .issues import RdfFormat
from .validation import ValidationIssue, ValidationOptions

Terms = tuple[str, str, str]

# the properties the validation shapes allow at most once per element
_SINGLE_VALUED = frozenset(
    [_canonical.iri_term("http://www.i2pm.net/standard-pass-ont#" + name) for name in (
        "hasModelComponentID", "hasPriorityNumber", "hasInitialState", "hasSourceState", "hasTargetState",
        "hasTransitionCondition", "hasMessageType", "hasSender", "hasReceiver", "containsPayloadDescription",
        "hasFunctionSpecification", "hasMaximumSubjectInstanceRestriction", "references",
        "referencesMacroBehavior", "requiresMessageSentFrom", "requiresMessageSentTo",
        "requiresPerformedMessageExchange", "requiresReceptionOfMessage", "requiresSendingOfMessage")]
    + [_canonical.iri_term("http://www.imi.kit.edu/abstract-pass-ont#extends")])


class PassMerge:
    """The three-way merge; see the module's description and ``three_way``."""

    class Kind(Enum):
        """The kind of a conflict."""

        VALUE = "VALUE"
        """Both sides changed a single-valued property differently."""
        DELETED = "DELETED"
        """One side deleted an element the other side changed."""
        INVALID = "INVALID"
        """The merge produced a validation error neither side had."""

    @dataclass(frozen=True)
    class Conflict:
        """A conflict; ``text`` is its line in the conformance suite's ``conflicts.txt``."""

        kind: PassMerge.Kind
        text: str

        def __str__(self) -> str:
            return self.text

    @dataclass(frozen=True)
    class Result:
        """The merged document and the conflicts, sorted by their text."""

        merged: PassDocument
        conflicts: tuple[PassMerge.Conflict, ...]

        @property
        def clean(self) -> bool:
            """Whether the merge needs no decision."""
            return not self.conflicts

    @staticmethod
    def three_way(base: PassDocument, ours: PassDocument, theirs: PassDocument) -> PassMerge.Result:
        """Merges ``ours`` and ``theirs``, two edits of ``base``. The documents are not changed; the merged document
        has ours' base IRI.

        Raises ValueError if the canonical form refuses one of the documents (see ``RdfFormat.CANONICAL_TURTLE``).
        """
        b, o, t = base._canonical_terms(), ours._canonical_terms(), theirs._canonical_terms()
        b_lines, o_lines, t_lines = _lines(b), _lines(o), _lines(t)

        # (B - ((B - O) u (B - T))) u (O - B) u (T - B)
        merged = (b_lines & o_lines & t_lines) | (o_lines - b_lines) | (t_lines - b_lines)
        text = "\n".join(sorted(merged, key=utf16_key)) + "\n"
        result = PassDocument._load_quietly(text.encode("utf-8"), RdfFormat.N_TRIPLES, ours.base_iri)

        conflicts: list[PassMerge.Conflict] = []
        _value_conflicts(b, o, t, conflicts)
        _delete_conflicts(b, o, t, b_lines, conflicts)
        _invalid_conflicts(result, ours, theirs, conflicts)
        conflicts.sort(key=lambda c: utf16_key(c.text))
        return PassMerge.Result(result, tuple(conflicts))


def _line(s: Terms) -> str:
    return f"{s[0]} {s[1]} {s[2]} ."


def _lines(statements: list[Terms]) -> set[str]:
    return {_line(s) for s in statements}


# ---------------------------------------------------------------- VALUE

def _value_conflicts(b: list[Terms], o: list[Terms], t: list[Terms], conflicts: list[PassMerge.Conflict]) -> None:
    vb, vo, vt = _by_key(b), _by_key(o), _by_key(t)
    for key in set(vb) | set(vo) | set(vt):
        sb, so, st = vb.get(key, set()), vo.get(key, set()), vt.get(key, set())
        if so == sb or st == sb or so == st:
            continue
        predicate = key.split(" ", 2)[1]
        single = predicate in _SINGLE_VALUED or all(v.startswith('"') for v in sb | so | st)
        if single:
            conflicts.append(PassMerge.Conflict(
                PassMerge.Kind.VALUE,
                f"VALUE {key} | base: {_values(sb)} | ours: {_values(so)} | theirs: {_values(st)}"))


def _by_key(statements: list[Terms]) -> dict[str, set[str]]:
    """Objects by key: subject, predicate and, for a literal with a language tag, " @tag"."""
    result: dict[str, set[str]] = {}
    for s, p, o in statements:
        key = f"{s} {p}"
        language = _language(o)
        if language is not None:
            key += " @" + language
        result.setdefault(key, set()).add(o)
    return result


def _language(term: str) -> str | None:
    """The language tag of a literal term, or None."""
    if not term.startswith('"'):
        return None
    close = term.rfind('"')
    return term[close + 2:] if term[close + 1:close + 2] == "@" else None


def _values(values: set[str]) -> str:
    return " ".join(sorted(values, key=utf16_key)) if values else "-"


# ---------------------------------------------------------------- DELETED

def _delete_conflicts(b: list[Terms], o: list[Terms], t: list[Terms], b_lines: set[str],
                      conflicts: list[PassMerge.Conflict]) -> None:
    o_subjects, t_subjects = _subjects(o), _subjects(t)
    o_changed, t_changed = _mentioned_in_added(o, b_lines), _mentioned_in_added(t, b_lines)
    for s in _subjects(b):
        if not s.startswith("<"):
            continue  # blank nodes get new names when they change
        if s not in o_subjects and s in t_changed:
            conflicts.append(PassMerge.Conflict(PassMerge.Kind.DELETED,
                                                f"DELETED {s} | deleted in ours, changed in theirs"))
        if s not in t_subjects and s in o_changed:
            conflicts.append(PassMerge.Conflict(PassMerge.Kind.DELETED,
                                                f"DELETED {s} | deleted in theirs, changed in ours"))


def _subjects(statements: list[Terms]) -> set[str]:
    return {s for s, _, _ in statements}


def _mentioned_in_added(side: list[Terms], b_lines: set[str]) -> set[str]:
    result: set[str] = set()
    for statement in side:
        if _line(statement) not in b_lines:
            result.add(statement[0])
            result.add(statement[2])
    return result


# ---------------------------------------------------------------- INVALID

def _invalid_conflicts(merged: PassDocument, ours: PassDocument, theirs: PassDocument,
                       conflicts: list[PassMerge.Conflict]) -> None:
    defaults = ValidationOptions()
    known = {_key(i) for side in (ours, theirs) for i in side.validate(defaults).issues}
    for i in merged.validate(defaults).errors:
        if _key(i) not in known:
            message = i.message.replace("\r\n", " ").replace("\n", " ").replace("\r", " ")
            conflicts.append(PassMerge.Conflict(PassMerge.Kind.INVALID,
                                                f"INVALID {i.rule} {i.element_iri} | {message}"))


def _key(i: ValidationIssue) -> tuple[str, str, str]:
    return (i.rule, i.element_iri, i.message)
