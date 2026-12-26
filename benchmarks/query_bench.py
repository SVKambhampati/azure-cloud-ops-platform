"""Storage benchmark: original blob-per-event layout vs the indexed Table layout.

Write: one blob upload per event (original consumer) vs Table entity-group
transactions (100 rows each).
Read: the dashboard's "latest 50 events" poll. The original getProcessedEvents
listed and downloaded EVERY blob, then sorted. TableStore does a single-partition
range read on inverted-timestamp RowKeys.

Needs Azurite (`npx azurite`) or a real storage account:
    STORAGE_CONN=... PYTHONPATH=functions python -m benchmarks.query_bench
"""
import json
import os
import statistics
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from azure.storage.blob import BlobServiceClient

from cloudops.store import TableStore

AZURITE = ("DefaultEndpointsProtocol=http;AccountName=devstoreaccount1;"
           "AccountKey=Eby8vdM02xNOcqFlqUwJPLlmEtlCDXJ1OUzFT50uSRZ6IFsuFq2UVErCz4I6tq/K1SZFPTOtr/KBHBeksoGMGw==;"
           "BlobEndpoint=http://127.0.0.1:10000/devstoreaccount1;TableEndpoint=http://127.0.0.1:10002/devstoreaccount1;")
ROOT = Path(__file__).resolve().parent.parent
SIZES = [1_000, 5_000, 20_000]
SERVICES = ["checkout-api", "auth-service", "inventory-db", "payment-worker"]


def make(i):
    return {"service": SERVICES[i % 4], "timestamp": 1.7e9 + i * 7.5,
            "metrics": {"cpu_percent": 40.0, "memory_percent": 50.0, "latency_p95_ms": 120.0,
                        "error_rate": 0.004, "request_rate": 220.0}, "anomalies": []}


def blob_name(e, i):  # original layout: <classification>/<event_type>/event-<ts>.json
    return f"normal/metrics/event-{int(e['timestamp'] * 1e6)}-{i}.json"


def old_read(container):
    """Exactly what the original getProcessedEvents did on every dashboard poll."""
    events = []
    for b in container.list_blobs():
        if b.name.endswith(".json"):
            events.append(json.loads(container.get_blob_client(b.name).download_blob().readall()))
    events.sort(key=lambda x: x.get("timestamp", 0), reverse=True)
    return events[:50]


def timed(fn, reps):
    ts = []
    for _ in range(reps):
        t = time.perf_counter()
        fn()
        ts.append(time.perf_counter() - t)
    return statistics.median(ts) * 1000


def main():
    conn = os.getenv("STORAGE_CONN", AZURITE)
    run = str(int(time.time()))
    container = BlobServiceClient.from_connection_string(conn).create_container(f"bench{run}")
    store = TableStore(conn, prefix=f"bench{run}")
    for s in SERVICES:  # latest_events() discovers services from the state table
        store.save_state(s, {"detectors": {}, "tracker": {"gap_s": 600, "open": {}}, "last_ts": 0})

    # Write cost for the first 1,000 events, measured serially.
    first = [make(i) for i in range(1000)]
    t = time.perf_counter()
    for i, e in enumerate(first):
        container.upload_blob(blob_name(e, i), json.dumps(e))
    blob_write = time.perf_counter() - t
    t = time.perf_counter()
    for s in SERVICES:
        store.save_events(s, [e for e in first if e["service"] == s])
    table_write = time.perf_counter() - t

    rows, written = [], 1000
    for n in SIZES:
        new = [make(i) for i in range(written, n)]
        with ThreadPoolExecutor(16) as ex:  # setup only, not measured
            list(ex.map(lambda ie: container.upload_blob(blob_name(ie[1], ie[0]), json.dumps(ie[1])),
                        enumerate(new, start=written)))
        for s in SERVICES:
            store.save_events(s, [e for e in new if e["service"] == s])
        written = n
        reps = 3 if n >= 20_000 else 5
        old_ms = timed(lambda: old_read(container), reps)
        new_ms = timed(lambda: store.latest_events("checkout-api", 50), 20)
        all_ms = timed(lambda: store.latest_events(None, 50), 20)
        rows.append({"events": n, "blob_scan_ms": round(old_ms, 1), "table_service_ms": round(new_ms, 2),
                     "table_all_services_ms": round(all_ms, 2), "speedup": round(old_ms / new_ms)})
        print(rows[-1], flush=True)

    out = {"write_1000_events_s": {"blob_per_event": round(blob_write, 2), "table_batched": round(table_write, 2),
                                   "speedup": round(blob_write / table_write, 1)},
           "latest_50_read": rows, "backend": "azurite" if conn == AZURITE else "azure"}
    (ROOT / "results").mkdir(exist_ok=True)
    (ROOT / "results/query.json").write_text(json.dumps(out, indent=2) + "\n")
    print(json.dumps(out, indent=2))
    container.delete_container()


if __name__ == "__main__":
    main()
