"""Real triple stores. Set ALPS_SERVERS to their Graph Store Protocol addresses, separated by ';', each optionally
followed by |user|password: ``http://localhost:7878/store;http://localhost:3032/ds/data|user|password``. Every test
writes a new graph ``urn:uuid:...``; use test servers."""

from __future__ import annotations

import os
import uuid
from pathlib import Path

import pytest

from alps_api import Alps, ConcurrentChangeError, Credentials, HttpLocation, PassDocument, PassElement

SERVERS = [s.strip() for s in os.environ.get("ALPS_SERVERS", "").split(";") if s.strip()]

pytestmark = pytest.mark.skipif(not SERVERS, reason="ALPS_SERVERS is not set")
# the names of the tests must not show the passwords
servers = pytest.mark.parametrize("server", SERVERS, ids=[s.split("|")[0] for s in SERVERS])


def new_graph(server: str) -> HttpLocation:
    address, *login = server.split("|")
    return HttpLocation.graph(address, f"urn:uuid:{uuid.uuid4()}",
                              credentials=Credentials.basic(*login) if len(login) == 2 else None)


@servers
def test_saves_merges_and_notices_changes(server: str, data: Path) -> None:
    graph = new_graph(server)
    with pytest.raises(FileNotFoundError):
        PassDocument.open(graph)
    model = PassDocument.load(data / "order-process.ttl")
    model.save_as(graph)
    mine = PassDocument.open(graph)
    assert len(mine.elements(PassElement)) == len(model.elements(PassElement))
    assert mine.validate().issues == model.validate().issues

    # Saving again and again, with values a store may rewrite
    m = mine.process_models[0]
    for value in ("PT0H30M", "PT90M", "P1DT"):
        m.set_value(Alps.hasSimpleSimDurationMeanValue, value, "http://www.w3.org/2001/XMLSchema#dayTimeDuration")
        m.set_label(f'läbel €😀 "{value}"\n', "de-at")
        mine.save()
    other = PassDocument.open(graph)
    assert other.process_models[0].labels["de-AT"] == 'läbel €😀 "P1DT"\n'
    other.process_models[0].set_label("Other", "fr")
    other.save()
    m.set_label("Mine", "nl")
    with pytest.raises(ConcurrentChangeError):
        mine.save()
    r = mine.merge_with_stored()
    assert r.clean, r.conflicts
    r.merged.save()
    end = PassDocument.open(graph).process_models[0]
    assert end.labels["nl"] == "Mine"
    assert end.labels["fr"] == "Other"


@servers
def test_wrong_logins_are_refused(server: str) -> None:
    if "|" not in server:
        pytest.skip("a server without login")
    address = server.split("|")[0]
    for credentials in (None, Credentials.basic("nobody", "wrong")):
        with pytest.raises(OSError, match="login"):
            PassDocument.open(HttpLocation.graph(address, "urn:x-none", credentials=credentials))
