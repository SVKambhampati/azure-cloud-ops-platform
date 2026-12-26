from cloudops.evaluate import evaluate, score
from cloudops.simulator import Fault, STEP_S, generate


def test_generate_is_deterministic_and_faults_after_warmup():
    a, fa = generate(3)
    b, fb = generate(3)
    assert a["checkout-api"]["cpu_percent"][:100] == b["checkout-api"]["cpu_percent"][:100]
    assert [f.to_dict() for f in fa] == [f.to_dict() for f in fb]
    assert all(f.start >= 2880 for f in fa)


def test_score_credits_only_incidents_opened_during_fault():
    f = Fault("svc", "cpu_spike", 100, 120)
    early = {"service": "svc", "start": 90 * STEP_S, "end": 110 * STEP_S}  # already open: overlaps, no credit
    r = score([early], [f], 0)
    assert r["true_incidents"] == 1 and r["detected"] == []
    late = {"service": "svc", "start": 104 * STEP_S, "end": 104 * STEP_S}
    r = score([late], [f], 0)
    assert r["detected"][0][1] == 4 * STEP_S
    other = {"service": "x", "start": 104 * STEP_S, "end": 104 * STEP_S}
    assert score([other], [f], 0)["true_incidents"] == 0


def test_seasonal_beats_static_baseline():
    r = evaluate([1000, 1001], ["StaticThreshold", "SeasonalCUSUM"])
    assert r["SeasonalCUSUM"]["f1"] > r["StaticThreshold"]["f1"] + 0.3
