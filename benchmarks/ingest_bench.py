"""Ingestion benchmark: original send path vs batched, connection-reusing producer.

- per_event: the original code opened a new EventHubProducerClient and sent a
  one-event batch for every request.
- batched: one long-lived producer, events packed into batches partitioned by service.

Needs an Event Hub (the Event Hubs emulator in docker-compose, or Azure):
    EVENTHUB_CONN="Endpoint=...;EntityPath=cloud-ops-events" \
    PYTHONPATH=functions python -m benchmarks.ingest_bench [--events 2000]
"""
import argparse
import json
import os
import statistics
import time
from pathlib import Path

from azure.eventhub import EventData, EventHubProducerClient
from azure.eventhub.exceptions import EventDataSendError

from cloudops.simulator import METRICS, STEP_S, generate

ROOT = Path(__file__).resolve().parent.parent


def samples(n):
    series, _ = generate(1000, days=2)
    out = []
    for i in range(n):
        svc = list(series)[i % len(series)]
        j = (i // len(series)) % len(series[svc]["cpu_percent"])
        out.append({"service": svc, "timestamp": 1.7e9 + j * STEP_S,
                    "metrics": {m: series[svc][m][j] for m in METRICS}})
    return out


THROTTLES = {"per_event": 0, "batched": 0}


def send(p, batch, path):
    """Send, backing off when the namespace throttles (ingress quota ~1,000 events/s per unit)."""
    while True:
        try:
            return p.send_batch(batch)
        except EventDataSendError as e:
            if "throttled" not in str(e):
                raise
            THROTTLES[path] += 1
            time.sleep(1)


def per_event(conn, events):
    lat = []
    t0 = time.perf_counter()
    for e in events:
        t = time.perf_counter()
        p = EventHubProducerClient.from_connection_string(conn)
        with p:
            b = p.create_batch()
            b.add(EventData(json.dumps(e)))
            send(p, b, "per_event")
        lat.append(time.perf_counter() - t)
    return time.perf_counter() - t0, lat


def batched(conn, events, batch_size=500):
    lat = []
    p = EventHubProducerClient.from_connection_string(conn)
    t0 = time.perf_counter()
    with p:
        for i in range(0, len(events), batch_size):
            chunk = events[i:i + batch_size]
            t = time.perf_counter()
            by_service = {}
            for e in chunk:
                by_service.setdefault(e["service"], []).append(e)
            for svc, evs in by_service.items():
                b = p.create_batch(partition_key=svc)
                for e in evs:
                    d = EventData(json.dumps(e))
                    try:
                        b.add(d)
                    except ValueError:
                        send(p, b, "batched")
                        b = p.create_batch(partition_key=svc)
                        b.add(d)
                send(p, b, "batched")
            lat.append((time.perf_counter() - t) / len(chunk))  # amortized per event
    return time.perf_counter() - t0, lat


def pct(xs, q):
    xs = sorted(xs)
    return xs[min(len(xs) - 1, int(q * len(xs)))] * 1000


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--events", type=int, default=2000)
    ap.add_argument("--per-event-sample", type=int, default=200,
                    help="the slow path is timed on fewer events; throughput is per-event so it extrapolates")
    args = ap.parse_args()
    conn = os.environ["EVENTHUB_CONN"]
    evs = samples(args.events)

    # Batched first: the per-event path opens one connection per send, and its
    # leftover connections can trip the namespace connection quota for whatever runs next.
    fast_s, fast_lat = batched(conn, evs)
    time.sleep(15)
    slow_s, slow_lat = per_event(conn, evs[:args.per_event_sample])
    out = {
        "per_event": {"events": len(slow_lat), "events_per_s": round(len(slow_lat) / slow_s, 1),
                      "p50_ms": round(statistics.median(slow_lat) * 1000, 1), "p95_ms": round(pct(slow_lat, .95), 1)},
        "batched": {"events": len(evs), "events_per_s": round(len(evs) / fast_s, 1),
                    "p50_ms_per_event": round(statistics.median(fast_lat) * 1000, 3)},
    }
    out["throttle_backoffs"] = THROTTLES
    out["throughput_gain"] = round(out["batched"]["events_per_s"] / out["per_event"]["events_per_s"], 1)
    out["target"] = "emulator" if "UseDevelopmentEmulator=true" in conn else "azure"
    (ROOT / "results").mkdir(exist_ok=True)
    (ROOT / "results/ingest.json").write_text(json.dumps(out, indent=2) + "\n")
    print(json.dumps(out, indent=2))
