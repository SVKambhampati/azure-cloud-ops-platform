"""Integration test against Azurite (npx azurite) or a real account; skipped if unreachable."""
import os
import socket
import uuid

import pytest

from benchmarks.query_bench import AZURITE
from cloudops.pipeline import process
from cloudops.store import MemoryStore, TableStore
from tests.test_pipeline import _events


def _azurite_up():
    with socket.socket() as s:
        s.settimeout(0.3)
        return s.connect_ex(("127.0.0.1", 10002)) == 0


pytestmark = pytest.mark.skipif(not (os.getenv("STORAGE_CONN") or _azurite_up()), reason="no table storage")


def test_table_store_matches_memory_store():
    events, _ = _events()
    events = events[:3500]  # past the 1-day warmup, so state includes a learned profile
    table = TableStore(os.getenv("STORAGE_CONN", AZURITE), prefix="t" + uuid.uuid4().hex[:8])
    mem = MemoryStore()
    for i in range(0, len(events), 500):
        process(events[i:i + 500], table)
        process(events[i:i + 500], mem)
    assert table.load_state("checkout-api") == mem.load_state("checkout-api")
    latest = table.latest_events("checkout-api", 5)
    assert [e["timestamp"] for e in latest] == [e["timestamp"] for e in mem.latest_events("checkout-api", 5)]
    assert table.latest_events(None, 5) == latest
    assert sorted(i["id"] for i in table.latest_incidents(500)) == sorted(mem.incidents)
