"""IRIs split into namespace and local name exactly as Jena does (the expected values come from Jena 5)."""

import pytest

from alps_api._iri_split import last_segment, split


@pytest.mark.parametrize(("iri", "namespace", "local"), [
    ("http://www.i2pm.net/standard-pass-ont#Subject", "http://www.i2pm.net/standard-pass-ont#", "Subject"),
    ("http://www.i2pm.net/standard-pass-ont#1Subject", "http://www.i2pm.net/standard-pass-ont#1", "Subject"),
    ("http://x/ns#Fully%20Specified", "http://x/ns#Fully%20", "Specified"),
    ("http://x/ns#Sub-ject.v2", "http://x/ns#", "Sub-ject.v2"),
    ("http://x/ns#_9", "http://x/ns#", "_9"),
    ("http://x/Über", "http://x/", "Über"),
    ("http://x/%41b", "http://x/%41", "b"),
    ("http://x/a%2", "http://x/a%2", ""),
    ("http://x/a#", "http://x/a#", ""),
    ("urn:x:a.b-c", "urn:x:", "a.b-c"),
    ("mailto:me", "mailto:m", "e"),
    ("http://x/a\U0001F600b", "http://x/a\U0001F600", "b"),
])
def test_split_like_jena(iri: str, namespace: str, local: str) -> None:
    assert split(iri) == (namespace, local)


def test_last_segment() -> None:
    assert last_segment("http://x/ns#1Subject") == "1Subject"
    assert last_segment("http://x/ns/") == "http://x/ns/"
    assert last_segment("plain") == "plain"
