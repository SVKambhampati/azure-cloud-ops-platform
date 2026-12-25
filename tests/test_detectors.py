import json

from cloudops.detectors import DETECTORS, SeasonalCUSUM, StaticThreshold, _Base
from cloudops.simulator import METRICS, STEP_S, generate


def test_static_threshold_matches_original_rules():
    assert StaticThreshold("cpu_percent").update(0, 86)
    assert not StaticThreshold("cpu_percent").update(0, 85)
    assert StaticThreshold("error_rate").update(0, 0.11)
    assert not StaticThreshold("latency_p95_ms").update(0, 10_000)  # original had no latency rule


def test_state_roundtrip_is_lossless_mid_stream():
    """Splitting a stream across batches (serialize -> JSON -> restore) must not change any decision."""
    series, _ = generate(7)
    vals = series["inventory-db"]
    n = len(vals["cpu_percent"])
    for name in ("EWMAZScore", "SeasonalCUSUM"):
        for m in METRICS:
            whole = DETECTORS[name](m)
            ref = [whole.update(i * STEP_S, vals[m][i]) for i in range(n)]
            d, got = DETECTORS[name](m), []
            for i in range(n):
                if i % 997 == 0:
                    d = _Base.from_state(json.loads(json.dumps(d.to_state())))
                got.append(d.update(i * STEP_S, vals[m][i]))
            assert got == ref, (name, m)


def test_seasonal_ignores_daily_peak_but_catches_step():
    d = SeasonalCUSUM("cpu_percent")
    import math
    base = lambda t: 50 + 30 * math.sin(2 * math.pi * t / 86400)
    fired = [d.update(t, base(t)) for t in range(0, 2 * 86400, 30)]
    assert not any(fired)  # a large but repeating daily cycle is normal
    assert any(d.update(2 * 86400 + t, base(t) + 25) for t in range(0, 600, 30))
