"""Language tags as Java reads them (FORMAT.md in alps.conformance).

Jena keeps any language tag and writes it in its own case: ``format_tag`` is a port of Jena's
LangTagX.formatLanguageTag (LangTagRFC5646 with its leniencies, else LangTags.basicFormat, else the tag unchanged).
In JSON-LD, the JSON-LD processor Jena uses (Titanium) drops a value whose tag is not well-formed BCP 47:
``json_ld_keeps`` decides that.
"""

from __future__ import annotations

import re
from functools import lru_cache


class _Bad(Exception):
    """A tag the parser refuses (Jena's LangTagException)."""


_REGULAR = {"art-lojban", "cel-gaulish", "no-bok", "no-nyn", "zh-guoyu", "zh-hakka", "zh-min", "zh-min-nan",
            "zh-xiang"}
_IRREGULAR_I = {"i-ami", "i-bnn", "i-default", "i-enochian", "i-hak", "i-klingon", "i-lux", "i-mingo", "i-navajo",
                "i-pwn", "i-tao", "i-tay", "i-tsu"}
_IRREGULAR = {"en-GB-oed", *_IRREGULAR_I, "sgn-BE-FR", "sgn-BE-NL", "sgn-CH-DE"}
_GRANDFATHERED = {t.lower() for t in _IRREGULAR} | _REGULAR
_SGN = {"sgn-be-fr": "sgn-BE-FR", "sgn-be-nl": "sgn-BE-NL", "sgn-ch-de": "sgn-CH-DE"}


def _alpha(c: str) -> bool:
    return "a" <= c <= "z" or "A" <= c <= "Z"


def _num(c: str) -> bool:
    return "0" <= c <= "9"


def _alnum(c: str) -> bool:
    return _alpha(c) or _num(c)


def _title(s: str) -> str:
    return s[:1].upper() + s[1:].lower()


def _check(s: str, start: int, end: int, ok) -> None:
    for i in range(start, end):
        if not ok(s[i]):
            raise _Bad


def _next_finish(s: str, n: int, start: int) -> int:
    if start == -1 or start == n:
        return -1
    for i in range(start, n):
        if s[i] == "-":
            if i == n - 1:
                raise _Bad  # ends in '-'
            return i
    return -1


def _length(n: int, start: int, finish: int) -> int:
    if start < 0:
        return -1
    return n - start if finish < 0 else finish - start


def _next_start(finish: int) -> int:
    return -1 if finish == -1 else finish + 1


def _one_subtag(s: str, n: int, start: int, ok, low: int, high: int) -> int:
    if start >= n:
        return -1
    length = _length(n, start, _next_finish(s, n, start))
    if length == 0:
        raise _Bad  # '--'
    if length < low or length > high:
        return -1
    if not all(ok(c) for c in s[start:start + length]):
        return -1
    return start + length


def _subtags(s: str, n: int, at: int, ok, low: int, high: int) -> int:
    while 0 <= at < n:
        if s[at] != "-":
            break
        end = _one_subtag(s, n, at + 1, ok, low, high)
        if end <= 0:
            break
        if end == n:
            at = n
            break
        at = end
    return at


def _rfc5646(s: str) -> str:
    """LangTagRFC5646: parse, then the tag in canonical case; raises _Bad where Jena throws."""
    n = len(s)
    if n == 0:
        raise _Bad
    parts = {k: (-1, -1) for k in ("language", "script", "region", "variant", "extension", "private")}
    grandfathered = private_language = False
    if s.lower() in _GRANDFATHERED:
        grandfathered = True
        parts["language"] = (0, n)
        if s.lower() == "en-gb-oed":
            parts.update(language=(0, 2), region=(3, 5), variant=(6, n))
    else:
        start = 0
        finish = _next_finish(s, n, start)
        length = _length(n, start, finish)
        done = False
        if length == 1:
            if not (s.startswith("x-") or s.startswith("X-")):
                raise _Bad
            private_language = True
            end = _subtags(s, n, length, _alnum, 1, 8)
            if end < n:
                raise _Bad
            done = True
        if not done:
            if length > 8:
                raise _Bad
            if finish < 0:
                _check(s, 0, n, _alpha)
                parts["language"] = (0, n)
                done = True
        if not done:
            if start == finish:
                raise _Bad  # no language subtag
            if length in (2, 3):
                end = start + length
                _check(s, start, end, _alpha)
                ext = _subtags(s, n, end, _alpha, 3, 3)
                if ext > end:
                    finish = ext
            elif 4 <= length <= 8:
                _check(s, start, finish, _alpha)
            else:
                raise _Bad
            parts["language"] = (start, finish)
            start = _next_start(finish)
            finish = _next_finish(s, n, start)
            length = _length(n, start, finish)
            if length == 4 and _alpha(s[start]):
                parts["script"] = (start, start + 4)
                _check(s, start, start + 4, _alpha)
                start = _next_start(finish)
                finish = _next_finish(s, n, start)
                length = _length(n, start, finish)
            if length in (2, 3):
                parts["region"] = (start, start + length)
                _check(s, start, start + length, _alpha if length == 2 else _num)
                start = _next_start(finish)
                finish = _next_finish(s, n, start)
                length = _length(n, start, finish)
            # variants: 5-8 characters, or 4 (Jena takes any 4 characters, not only a digit and 3 more)
            while 4 <= length <= 8:
                v0 = parts["variant"][0]
                parts["variant"] = (start if v0 == -1 else v0, start + length)
                _check(s, start, start + length, _alnum)
                start = _next_start(finish)
                finish = _next_finish(s, n, start)
                length = _length(n, start, finish)
            private = False
            singletons: set[str] = set()
            while length == 1:
                c = s[start]
                if c in "xX":
                    private = True
                    break
                if c in singletons:
                    raise _Bad
                singletons.add(c)
                e0 = parts["extension"][0]
                if e0 == -1:
                    e0 = start
                after = start + length
                end = _subtags(s, n, after, _alnum, 2, 8)
                if end == after:
                    raise _Bad
                if end > after:
                    finish = end
                parts["extension"] = (e0, finish)
                _check(s, e0, finish, lambda ch: _alnum(ch) or ch == "-")
                start = _next_start(finish)
                finish = _next_finish(s, n, start)
                length = _length(n, start, finish)
                if length == 0:
                    raise _Bad
            if private:
                after = start + length
                end = _subtags(s, n, after, _alnum, 1, 8)
                if end == after:
                    raise _Bad
                if end > after:
                    finish = end
                parts["private"] = (start, finish)
                _check(s, start, finish, lambda ch: _alnum(ch) or ch == "-")
                start = _next_start(finish)
                finish = _next_finish(s, n, start)
                length = _length(n, start, finish)
                if length == 0:
                    raise _Bad
            if start != -1 and start < n:
                raise _Bad  # trailing characters
            if finish >= 0:
                raise _Bad
    # str()
    if private_language:
        return s.lower()
    if s.lower().startswith("sgn-") and s.lower() in _SGN:
        return _SGN[s.lower()]
    if s.startswith(("i-", "I-")) and s.lower() in _IRREGULAR_I:
        return s.lower()

    def sub(key: str, case) -> str | None:
        a, b = parts[key]
        if a == -1:
            return None
        if b == -1 or a >= b:
            raise RuntimeError(f"Jena's language tag parser fails on {s!r}")  # Jena throws an InternalError
        return case(s[a:b])

    language = sub("language", str.lower)
    if grandfathered and language in _SGN:
        language = _SGN[language]
    pieces = [language, sub("script", _title), sub("region", str.upper), sub("variant", str.lower),
              sub("extension", str.lower), sub("private", str.lower)]
    return "-".join(p for p in pieces if p is not None)


def _basic_format(s: str) -> str:
    """LangTags.basicFormat: subtags by length (2 upper, 4 title, others lower), all lower after a singleton."""
    if not s:
        return s
    if any(not (_alnum(c) or c == "-") for c in s) or s.endswith("-"):
        raise _Bad
    out: list[str] = []
    singleton = False
    for i, part in enumerate(s.split("-")):
        if i == 0 or singleton:
            out.append(part.lower())
            continue
        out.append(part.upper() if len(part) == 2 else _title(part) if len(part) == 4 else part.lower())
        if len(part) == 1:
            singleton = True
    return "-".join(out)


@lru_cache(maxsize=4096)
def format_tag(tag: str) -> str:
    """The language tag as Jena keeps it (LangTagX.formatLanguageTag)."""
    if not tag:
        return tag
    try:
        return _rfc5646(tag)
    except _Bad:
        pass
    if tag.isspace():
        raise ValueError("Language tag string is all white space")
    try:
        return _basic_format(tag)
    except _Bad:
        return tag


def split_direction(tag: str) -> str:
    """Jena reads '--' in a tag as the start of an RDF 1.2 base direction: the tag before it is the language; another
    direction than ltr or rtl makes the document unreadable (ValueError)."""
    at = tag.find("--")
    if at < 0:
        return tag
    direction = tag[at + 2:]
    if direction.lower() in ("ltr", "rtl") and direction != direction.lower():
        raise ValueError(f"Base direction must be lowercase: got: {direction}")
    if direction not in ("ltr", "rtl"):
        raise ValueError("Base direction must be 'ltr' or 'rtl'")
    return tag[:at]


_WELL_FORMED = re.compile(
    r"(?:(?P<language>[a-z]{2,3}(?:-[a-z]{3}){0,3}|[a-z]{4}|[a-z]{5,8})"
    r"(?:-[a-z]{4})?"
    r"(?:-(?:[a-z]{2}|[0-9]{3}))?"
    r"(?:-(?:[a-z0-9]{5,8}|[0-9][a-z0-9]{3}))*"
    r"(?:-[0-9a-wyz](?:-[a-z0-9]{2,8})+)*"
    r"(?:-x(?:-[a-z0-9]{1,8})+)?"
    r"|x(?:-[a-z0-9]{1,8})+)", re.ASCII | re.IGNORECASE)


def json_ld_keeps(tag: str) -> bool:
    """Whether the JSON-LD processor keeps a value with this tag (Titanium's LanguageTag.isWellFormed)."""
    return _WELL_FORMED.fullmatch(tag) is not None
