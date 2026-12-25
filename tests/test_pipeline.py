import pytest

from cloudops.pipeline import InvalidEvent, process, validate
from cloudops.simulator import METRICS, STEP_S, generate
from cloudops.store import MemoryStore


def _events(seed=11, service="checkout-api"):
    series, faults = generate(seed)
    s = series[service]
    return [{"service": service, "timestamp": i * STEP_S, "metrics": {m: s[m][i] for m in METRICS}}
            for i in range(len(s["cpu_percent"]))], faults


@pytest.mark.parametrize("bad", [
    None, [], {"service": "Bad Name", "metrics": {"cpu_percent": 1}},
    {"service": "a", "metrics": {}}, {"service": "a", "metrics": {"gpu": 1}},
    {"service": "a", "metrics": {"cpu_percent": float("nan")}},
    {"service": "a", "metrics": {"cpu_percent": True}},
    {"service": "a", "metrics": {"cpu_percent": 1}, "timestamp": "yesterday"},
])
def test_validate_rejects(bad):
    with pytest.raises(InvalidEvent):
        validate(bad)


def test_validate_normalizes_iso_timestamp():
    e = validate({"service": "a", "metrics": {"cpu_percent": 5}, "timestamp": "1970-01-01T00:01:00Z"})
    assert e["timestamp"] == 60.0 and e["metrics"] == {"cpu_percent": 5.0}


def test_batched_processing_equals_single_pass_and_ignores_replays():
    events, faults = _events()
    one = MemoryStore()
    process(events, one)

    many = MemoryStore()
    for i in range(0, len(events), 250):
        process(events[i:i + 250], many)
    stats = process(events[1000:1250], many)  # redelivered batch
    assert stats["skipped_replays"] == 250 and stats["incidents_opened"] == 0
    assert many.incidents == one.incidents
    assert one.incidents, "scenario has faults, expected incidents"
    mine = [f for f in faults if f.service == "checkout-api"]
    for f in mine:  # every injected fault on this service opened an incident
        assert any(i["start"] <= f.end * STEP_S + 300 and i["end"] >= f.start * STEP_S
                   for i in one.incidents.values())
