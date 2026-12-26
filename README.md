# CloudOps Monitor: streaming anomaly detection on Azure

An event-driven observability pipeline on Azure Event Hubs, Functions and Table
Storage. It learns each service's daily baseline and flags anomalies as data
streams in. Every claim below comes from a benchmark in `benchmarks/` that
anyone can re-run.

```
producers ──POST /api/telemetry──▶ Event Hubs ──batched trigger──▶ Consumer Function ──▶ Table Storage ──▶ Dashboard
          (function key, ≤500/req)  (4 partitions,                 (Seasonal+CUSUM per      (inverted-ts      (GET /api/events,
                                     keyed by service)              series, incident         RowKeys, state    /api/incidents)
                                                                    grouping, state/batch)   per service)
```

## Results

### Detection: 50 held-out scenarios, 400 injected faults, 8.64M samples

| Detector | Precision | Recall | F1 | Median time to detect | False incidents / service-day |
|---|---|---|---|---|---|
| Static thresholds (original rules) | 0.209 | 0.242 | 0.224 | 0s | 1.127 |
| EWMA z-score (tuned) | 0.995 | 0.905 | 0.948 | 60s | 0.005 |
| **Seasonal profile + CUSUM (tuned)** | **0.993** | **0.995** | **0.994** | **30s** | **0.007** |

| Recall by fault | CPU spike | Error burst | Latency degradation | Memory leak | Traffic drop |
|---|---|---|---|---|---|
| Static thresholds | 0.41 | 0.48 | 0.05 | 0.20 | 0.06 |
| EWMA z-score | 0.99 | 1.00 | 1.00 | 0.66 | 0.87 |
| Seasonal + CUSUM | 0.98 | 1.00 | 1.00 | **1.00** | **1.00** |

- Grouping alarms into incidents turned **38,018 per-sample alarms into 401
  incidents (98.9% fewer pages)**. The original pipeline raised one alert per
  flagged event.
- The detector handles **~1.1M metric updates/s on one core**, so a single
  consumer is not the bottleneck.
- The mean time to detect for Seasonal + CUSUM is 331s. Memory leaks dominate
  that figure because they are slow by design. EWMA's mean is lower only
  because it misses 34% of leaks entirely.

**Why the comparison is fair.** Both adaptive detectors were grid-searched with
the same budget on tuning seeds 0–19 (`benchmarks/tune_detector.py`). Results
are reported on unseen seeds 1000–1049. A fault counts as detected only if an
incident *opens* during it, so a threshold that was already tripping at the daily
peak gets no credit. Full output: [`results/detection.md`](results/detection.md).

### Storage: original blob-per-event layout vs indexed Table storage (Azurite)

| Stored events | Original read (list + download every blob) | Table read, all services | Table read, one service |
|---|---|---|---|
| 1,000 | 2.0 s | 14.7 ms | 3.1 ms |
| 5,000 | 10.0 s | 14.2 ms | 3.6 ms |
| 20,000 | **39.6 s** | **22.6 ms** | 5.2 ms |

With 5,000 or more events, the original read takes longer than the dashboard's
12-second poll interval. The Table layout stays flat as data grows. Batched Table
writes are **13.8× faster** than one blob per event (0.34s vs 4.71s per 1,000
events). Full output: [`results/query.json`](results/query.json).

### Ingestion: per-request client vs batched, reused producer (Event Hubs emulator)

| Send path | Throughput | Latency |
|---|---|---|
| Original: new Event Hub client per event | 2.0 events/s | p50 504 ms, p95 513 ms per event |
| Now: one reused producer, batches partitioned by service | **218.8 events/s** | 0.11 ms per event (amortized) |

That is a **≥109× throughput gain**. The batched path was still capped by the
emulator's ingress throttle (it backed off twice). Without the cap, its
per-event cost works out to roughly 9,000 events/s, so real Azure would be
limited by throughput units, not by the client. These numbers come from the
local emulator, which has no network round-trip. On Azure every new connection
also pays a TLS handshake and an auth exchange, so the gap would likely be wider.
Full output: [`results/ingest.json`](results/ingest.json).

## How it works

**Telemetry and ground truth** (`functions/cloudops/simulator.py`). Four services
emit CPU, memory, p95 latency, error rate and request rate every 30s. Load
follows a daily cycle, memory has a GC sawtooth and a daily deploy reset, and
latency and errors have benign one-sample blips. Five fault types are injected
with labels: CPU spike, memory leak, latency degradation, error burst and
traffic drop. Day 1 contains no faults, so baselines can warm up.

**Detectors** (`functions/cloudops/detectors.py`). All three are streaming
(`update(ts, value) -> bool`) and serialize their state as JSON:

- *Static thresholds*: the original rules (CPU > 85, memory > 85, error rate > 0.10).
- *EWMA z-score*: compares each point with an exponentially weighted mean and
  variance.
- *Seasonal + CUSUM*: learns a 15-minute time-of-day profile on day 1 and scores
  each residual against a robust noise scale. Large residuals alarm
  immediately. A CUSUM accumulates small persistent drift, which is how it
  catches memory leaks and traffic drops that look normal point by point. The
  profile only learns from normal-looking points, so a fault never gets absorbed
  into the baseline.

**Consumer** (`functions/cloudops/pipeline.py`). Ingest sets the Event Hub
partition key to the service name. One consumer therefore owns each service's
detector state, so no locking is needed. State is loaded and saved once per
batch. Event Hubs delivers at least once, so samples at or before the last
processed timestamp are stored but not re-fed to the detectors. A test checks
that splitting a stream into batches, including a redelivered batch, gives
identical incidents.

**Security.** Writes require a function key. Input is validated at the boundary:
service-name pattern, known metrics, finite non-negative values, at most 500
events per request. Poison messages are dropped without stalling a partition.
The Bicep template uses separate send-only and listen-only Event Hub keys.

## Run it

```bash
python3.12 -m venv .venv && .venv/bin/pip install -r functions/requirements.txt azure-storage-blob pytest
.venv/bin/pytest -q                                          # 22 tests; the Table test runs if Azurite is up
PYTHONPATH=functions .venv/bin/python -m benchmarks.detection_eval   # ~6s on 10 cores
PYTHONPATH=functions .venv/bin/python -m benchmarks.tune_detector    # re-derive the detector defaults
npx azurite --location .azurite &                              # or: docker compose up azurite
PYTHONPATH=functions .venv/bin/python -m benchmarks.query_bench      # ~4 min
```

Dashboard (it replays a held-out scenario unless `VITE_API_BASE` is set):

```bash
cd frontend && npm ci && npm run dev
```

Full local stack (Event Hubs emulator + Azurite, needs Docker):

```bash
docker compose up -d
cp functions/local.settings.example.json functions/local.settings.json
cd functions && func start
```

Deploy to Azure:

```bash
az group create -n cloudops-rg -l eastus
az deployment group create -g cloudops-rg -f infra/main.bicep -p dashboardOrigin=https://<your-dashboard>
cd functions && func azure functionapp publish <functionAppName output>
```

## Layout

```
functions/            Azure Functions app (deployable unit)
  function_app.py     HTTP ingest/read endpoints + batched Event Hub consumer
  cloudops/           simulator, detectors, alerting, pipeline, store, evaluate
benchmarks/           detection_eval, tune_detector, query_bench, ingest_bench
results/              committed benchmark output (the dashboard reads these)
infra/                Bicep template + Event Hubs emulator config
frontend/             React dashboard
tests/                unit, handler and Azurite integration tests
```
