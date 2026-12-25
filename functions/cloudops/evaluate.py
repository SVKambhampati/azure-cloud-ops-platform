"""Score detectors against injected faults.

- Recall: share of faults with an incident that opens inside [start, end + grace].
- Precision: share of incidents that overlap some fault on the same service.
- MTTD: time from fault start to the first overlapping incident (detected faults only).
"""
from statistics import mean, median

from .alerting import IncidentTracker
from .detectors import DETECTORS
from .simulator import METRICS, POINTS_PER_DAY, STEP_S, generate

GRACE_S = 300


def run_detector(series, cls_name, params=None, gap_s=600):
    """Stream every series through fresh detectors. Returns (incidents, raw_alarm_count)."""
    cls = DETECTORS[cls_name]
    dets = {(s, m): cls(m, **(params or {}).get(m, {})) for s in series for m in METRICS}
    tracker = IncidentTracker(gap_s)
    incidents, raw = [], 0
    n = len(next(iter(series.values()))["cpu_percent"])
    for i in range(n):
        ts = i * STEP_S
        for s, ms in series.items():
            for m in METRICS:
                if dets[(s, m)].update(ts, ms[m][i]):
                    raw += 1
                    inc, new = tracker.observe(s, m, ts)
                    if new:
                        incidents.append(inc)
    return incidents, raw


def score(incidents, faults, eval_start_s):
    incidents = [x for x in incidents if x["end"] >= eval_start_s]
    windows = [(f, f.start * STEP_S, f.end * STEP_S + GRACE_S) for f in faults]

    def hits(inc, w):
        f, a, b = w
        return inc["service"] == f.service and inc["start"] <= b and inc["end"] >= a

    tp = sum(any(hits(x, w) for w in windows) for x in incidents)
    detected = []
    for w in windows:
        # Only an incident that opens during the fault detects it; one already open
        # (e.g. a threshold tripping at daily peak) gets no credit.
        starts = [x["start"] for x in incidents if hits(x, w) and x["start"] >= w[1]]
        if starts:
            detected.append((w[0], min(starts) - w[1]))
    return {"incidents": len(incidents), "true_incidents": tp, "faults": len(faults),
            "detected": detected}


def accumulate(seed, detectors, params=None, days=3):
    """Raw counts for one scenario (picklable, so benchmarks can fan out over seeds)."""
    eval_start = POINTS_PER_DAY * STEP_S  # day 1 is warmup for everyone
    series, faults = generate(seed, days=days)
    acc = {}
    for d in detectors:
        incs, raw = run_detector(series, d, (params or {}).get(d))
        r = score(incs, faults, eval_start)
        hit = {id(f) for f, _ in r["detected"]}
        by_kind = {}
        for f in faults:
            k = by_kind.setdefault(f.kind, [0, 0])
            k[0] += id(f) in hit
            k[1] += 1
        acc[d] = {"incidents": r["incidents"], "tp": r["true_incidents"], "faults": len(faults),
                  "raw": raw, "ttd": [t for _, t in r["detected"]], "by_kind": by_kind}
    return acc


def summarize(accs, days=3):
    """Merge accumulate() outputs into precision/recall/F1/MTTD per detector."""
    service_days = len(accs) * 4 * (days - 1)
    out = {}
    for d in accs[0]:
        a = {"incidents": 0, "tp": 0, "faults": 0, "raw": 0, "ttd": [], "by_kind": {}}
        for acc in accs:
            x = acc[d]
            for k in ("incidents", "tp", "faults", "raw"):
                a[k] += x[k]
            a["ttd"] += x["ttd"]
            for kind, (h, n) in x["by_kind"].items():
                kk = a["by_kind"].setdefault(kind, [0, 0])
                kk[0] += h
                kk[1] += n
        p = a["tp"] / a["incidents"] if a["incidents"] else 0.0
        r = len(a["ttd"]) / a["faults"]
        out[d] = {
            "precision": round(p, 3),
            "recall": round(r, 3),
            "f1": round(2 * p * r / (p + r), 3) if p + r else 0.0,
            "mttd_s": round(mean(a["ttd"]), 1) if a["ttd"] else None,
            "median_ttd_s": round(median(a["ttd"]), 1) if a["ttd"] else None,
            "false_incidents_per_service_day": round((a["incidents"] - a["tp"]) / service_days, 3),
            "raw_alarms": a["raw"],
            "incidents": a["incidents"],
            "faults": a["faults"],
            "recall_by_fault": {k: round(v[0] / v[1], 3) for k, v in sorted(a["by_kind"].items())},
        }
    return out


def evaluate(seeds, detectors, params=None, days=3):
    return summarize([accumulate(s, detectors, params, days) for s in seeds], days)
