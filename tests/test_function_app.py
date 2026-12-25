import json

import azure.functions as func
import pytest

import function_app as fa
from cloudops.store import MemoryStore


def _call(fn, req):
    user_fn = fn.build().get_user_function() if hasattr(fn, "build") else fn
    return user_fn(req)


class FakeBatch(list):
    def __init__(self, pk, cap):
        super().__init__()
        self.pk, self.cap = pk, cap

    def add(self, d):
        if len(self) >= self.cap:
            raise ValueError("full")
        self.append(d)


class FakeProducer:
    def __init__(self, cap=3):
        self.sent, self.cap = [], cap

    def create_batch(self, partition_key=None):
        return FakeBatch(partition_key, self.cap)

    def send_batch(self, b):
        self.sent.append(b)


@pytest.fixture
def env(monkeypatch):
    p, s = FakeProducer(), MemoryStore()
    monkeypatch.setattr(fa, "_producer", p)
    monkeypatch.setattr(fa, "_store", s)
    return p, s


def _post(body):
    return func.HttpRequest("POST", "/api/telemetry", body=json.dumps(body).encode(), headers={})


def test_submit_partitions_by_service_and_splits_full_batches(env):
    p, _ = env
    body = [{"service": "a", "metrics": {"cpu_percent": i}} for i in range(5)] + \
           [{"service": "b", "metrics": {"cpu_percent": 1}}]
    r = _call(fa.submit_telemetry, _post(body))
    assert r.status_code == 202 and json.loads(r.get_body()) == {"accepted": 6}
    assert [(b.pk, len(b)) for b in p.sent] == [("a", 3), ("a", 2), ("b", 1)]


@pytest.mark.parametrize("body", [{"service": "a"}, [], [{"service": "a", "metrics": {"cpu_percent": 1}}] * 501])
def test_submit_rejects_bad_input_without_sending(env, body):
    p, _ = env
    assert _call(fa.submit_telemetry, _post(body)).status_code == 400
    assert p.sent == []


def test_read_endpoints(env):
    _, s = env
    s.save_events("a", [{"service": "a", "timestamp": t, "metrics": {}, "anomalies": []} for t in (1, 3, 2)])
    req = func.HttpRequest("GET", "/api/events", body=b"", params={"limit": "2"})
    assert [e["timestamp"] for e in json.loads(_call(fa.get_events, req).get_body())] == [3, 2]
