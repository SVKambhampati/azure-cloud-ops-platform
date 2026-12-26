"""Consumer-side processing shared by the Azure Function and local replay.

Ingest partitions Event Hub by service, so a single consumer owns each service's
detector state and no locking is needed. State is reloaded and saved once per
batch, not per event.
"""
import math
import re
from datetime import datetime, timezone

from .alerting import IncidentTracker
from .detectors import SeasonalCUSUM, _Base
from .simulator import METRICS

SERVICE_RE = re.compile(r"^[a-z0-9][a-z0-9-]{0,62}$")
MAX_BATCH = 500


class InvalidEvent(ValueError):
    pass


def validate(e):
    """Validate one telemetry sample at the trust boundary. Returns a normalized copy."""
    if not isinstance(e, dict):
        raise InvalidEvent("event must be an object")
    service = e.get("service")
    if not isinstance(service, str) or not SERVICE_RE.match(service):
        raise InvalidEvent("service must match ^[a-z0-9][a-z0-9-]{0,62}$")
    metrics = e.get("metrics")
    if not isinstance(metrics, dict) or not metrics:
        raise InvalidEvent("metrics must be a non-empty object")
    clean = {}
    for k, v in metrics.items():
        if k not in METRICS:
            raise InvalidEvent(f"unknown metric {k!r}; allowed: {', '.join(METRICS)}")
        if isinstance(v, bool) or not isinstance(v, (int, float)) or not math.isfinite(v) or v < 0:
            raise InvalidEvent(f"metric {k!r} must be a finite non-negative number")
        clean[k] = float(v)
    ts = e.get("timestamp")
    if ts is None:
        ts = datetime.now(timezone.utc).timestamp()
    elif isinstance(ts, str):
        try:
            ts = datetime.fromisoformat(ts.replace("Z", "+00:00")).timestamp()
        except ValueError:
            raise InvalidEvent("timestamp must be ISO-8601 or epoch seconds") from None
    elif isinstance(ts, bool) or not isinstance(ts, (int, float)):
        raise InvalidEvent("timestamp must be ISO-8601 or epoch seconds")
    return {"service": service, "timestamp": float(ts), "metrics": clean}


def process(events, store):
    """Run detection over a batch of validated events. Returns counts for logging."""
    by_service = {}
    for e in events:
        by_service.setdefault(e["service"], []).append(e)

    stats = {"events": 0, "anomalous_events": 0, "incidents_opened": 0, "skipped_replays": 0}
    for service, evs in by_service.items():
        evs.sort(key=lambda e: e["timestamp"])
        state = store.load_state(service) or {}
        dets = {m: _Base.from_state(s) for m, s in state.get("detectors", {}).items()}
        tracker = IncidentTracker.from_state(state["tracker"]) if "tracker" in state else IncidentTracker()
        last_ts = state.get("last_ts", float("-inf"))

        rows, touched = [], {}
        for e in evs:
            ts = e["timestamp"]
            anomalies = []
            # Event Hubs is at-least-once: replays and late samples are stored but not re-fed
            # to the detectors, so a redelivered batch can't double-count.
            if ts > last_ts:
                for m, v in e["metrics"].items():
                    det = dets.setdefault(m, SeasonalCUSUM(m))
                    if det.update(ts, v):
                        anomalies.append(m)
                        inc, new = tracker.observe(service, m, ts)
                        touched[inc["id"]] = inc
                        stats["incidents_opened"] += new
                last_ts = ts
            else:
                stats["skipped_replays"] += 1
            rows.append({**e, "anomalies": anomalies})
            stats["anomalous_events"] += bool(anomalies)
        stats["events"] += len(evs)

        store.save_events(service, rows)
        if touched:
            store.upsert_incidents(list(touched.values()))
        store.save_state(service, {"detectors": {m: d.to_state() for m, d in dets.items()},
                                   "tracker": tracker.to_state(), "last_ts": last_ts})
    return stats
