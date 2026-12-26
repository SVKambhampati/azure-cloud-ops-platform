"""Realistic service telemetry with labeled fault injection.

Each service emits five metrics every STEP_S seconds. Load follows a daily
cycle, so CPU and latency peak in the afternoon. Memory drifts in a GC sawtooth
and resets on a daily deploy, and latency/error rate have benign one-point blips.
Faults are injected on top of that and returned as ground-truth labels, which is
what lets the detectors be scored instead of eyeballed.
"""
import math
import random
from dataclasses import dataclass, asdict

STEP_S = 30
DAY_S = 86_400
POINTS_PER_DAY = DAY_S // STEP_S
METRICS = ("cpu_percent", "memory_percent", "latency_p95_ms", "error_rate", "request_rate")

# cpu = idle + span * load / 1.6, so checkout-api brushes 85% CPU at its daily peak.
SERVICES = {
    "checkout-api":   dict(rps=220, cpu_idle=15, cpu_span=70, mem=50, lat=120),
    "auth-service":   dict(rps=400, cpu_idle=8,  cpu_span=45, mem=35, lat=45),
    "inventory-db":   dict(rps=150, cpu_idle=15, cpu_span=50, mem=62, lat=18),
    "payment-worker": dict(rps=60,  cpu_idle=10, cpu_span=55, mem=40, lat=300),
}

FAULT_KINDS = ("cpu_spike", "memory_leak", "latency_degradation", "error_burst", "traffic_drop")
FAULT_MINUTES = {  # (min, max) duration
    "cpu_spike": (5, 20),
    "memory_leak": (60, 180),
    "latency_degradation": (10, 40),
    "error_burst": (3, 15),
    "traffic_drop": (5, 20),
}


@dataclass
class Fault:
    service: str
    kind: str
    start: int  # index into the series, inclusive
    end: int    # exclusive

    def to_dict(self):
        return asdict(self)


def _baseline(rng, p, n):
    """Fault-free series for one service: dict metric -> list[float]."""
    phase = rng.uniform(-1.5, 1.5)  # services peak at slightly different hours
    deploy_hour = rng.uniform(1, 5)
    drift = 0.0
    saw = rng.uniform(0, 1)
    out = {m: [0.0] * n for m in METRICS}
    for i in range(n):
        hour = (i * STEP_S / 3600) % 24
        drift = 0.995 * drift + rng.gauss(0, 0.004)  # slow AR(1) wander in load
        load = (1 + 0.6 * math.sin(2 * math.pi * (hour - 9 + phase) / 24)) * (1 + drift)
        load *= math.exp(rng.gauss(0, 0.04))

        out["request_rate"][i] = p["rps"] * load
        out["cpu_percent"][i] = min(100.0, max(0.0, p["cpu_idle"] + p["cpu_span"] * load / 1.6 + rng.gauss(0, 2.5)))

        # GC sawtooth: memory creeps up ~3 points over ~2h then drops; daily deploy resets it.
        saw += STEP_S / 7200
        if saw >= 1 or abs(hour - deploy_hour) < STEP_S / 3600 / 2:
            saw = 0.0
        out["memory_percent"][i] = p["mem"] + 4 * (load - 1) + 3 * saw + rng.gauss(0, 0.8)

        lat = p["lat"] * (1 + 0.5 * max(0.0, load - 1) ** 2) * math.exp(rng.gauss(0, 0.07))
        if rng.random() < 0.002:  # benign single-point latency blip
            lat *= 2.5
        out["latency_p95_ms"][i] = lat

        err = 0.002 + 0.003 * load + abs(rng.gauss(0, 0.0015))
        if rng.random() < 0.001:  # benign single-point error blip
            err += 0.02
        out["error_rate"][i] = err
    return out


def _inject(rng, s, f):
    """Mutate series s in place with fault f."""
    a, b = f.start, f.end
    if f.kind == "cpu_spike":
        bump = rng.uniform(25, 45)
        for i in range(a, b):
            s["cpu_percent"][i] = min(100.0, s["cpu_percent"][i] + bump)
            s["latency_p95_ms"][i] *= 1.3
    elif f.kind == "memory_leak":
        total = rng.uniform(15, 30)
        for i in range(a, b):
            s["memory_percent"][i] += total * (i - a) / (b - a)
    elif f.kind == "latency_degradation":
        mult = rng.uniform(1.8, 3.5)
        for i in range(a, b):
            s["latency_p95_ms"][i] *= mult
            s["error_rate"][i] += 0.01
    elif f.kind == "error_burst":
        add = rng.uniform(0.03, 0.15)
        for i in range(a, b):
            s["error_rate"][i] += add
    elif f.kind == "traffic_drop":
        mult = rng.uniform(0.15, 0.5)
        for i in range(a, b):
            s["request_rate"][i] *= mult
            s["cpu_percent"][i] *= 0.5 + 0.5 * mult


def generate(seed, days=3, warmup_days=1, faults_per_service=2):
    """Return (series, faults): series[service][metric] -> list, faults -> list[Fault].

    No faults land in the warmup days, so seasonal detectors can learn a baseline
    and every detector is scored on the same post-warmup window.
    """
    rng = random.Random(seed)
    n = days * POINTS_PER_DAY
    series, faults = {}, []
    for name, p in SERVICES.items():
        s = _baseline(rng, p, n)
        lo = warmup_days * POINTS_PER_DAY
        placed = []
        for _ in range(faults_per_service * 10):  # rejection-sample non-overlapping windows
            if len(placed) == faults_per_service:
                break
            kind = rng.choice(FAULT_KINDS)
            dur = int(rng.uniform(*FAULT_MINUTES[kind]) * 60 / STEP_S)
            start = rng.randrange(lo, n - dur - 1)
            gap = 3600 // STEP_S
            if all(start + dur + gap < f.start or start > f.end + gap for f in placed):
                placed.append(Fault(name, kind, start, start + dur))
        for f in placed:
            _inject(rng, s, f)
        series[name] = s
        faults.extend(placed)
    return series, faults
