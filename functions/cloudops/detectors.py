"""Streaming anomaly detectors: one instance per (service, metric) series.

All detectors share the interface update(ts_seconds, value) -> bool, and their
state is plain JSON (to_state / from_state), so the Azure consumer can persist
it between Event Hub batches.

- StaticThreshold: the original project's rules (cpu>85, memory>85, error_rate>0.10).
- EWMAZScore: the usual "smarter" baseline, a z-score against an exponentially
  weighted mean and variance.
- SeasonalCUSUM: compares each point to a time-of-day profile learned from
  previous days (robust scale), and runs a CUSUM on the residual so slow drifts
  such as memory leaks accumulate into an alarm instead of being absorbed.
"""
import math

# Defaults below come from benchmarks/tune_detector.py (tuning seeds 0-19).

DAY_S = 86_400

# Which direction is bad, and whether to model the metric in log space
# (latency, traffic and error rate have multiplicative noise).
METRIC_CFG = {
    "cpu_percent":    dict(direction=1,  log=False),
    "memory_percent": dict(direction=1,  log=False),
    "latency_p95_ms": dict(direction=1,  log=True),
    "error_rate":     dict(direction=1,  log=True),
    "request_rate":   dict(direction=-1, log=True),
}


def _transform(metric, x):
    if not METRIC_CFG[metric]["log"]:
        return x
    return math.log(x + 0.01) if metric == "error_rate" else math.log(max(x, 1e-6))


class _Base:
    def __init__(self, metric):
        self.metric = metric

    def to_state(self):
        return {"cls": type(self).__name__, **self.__dict__}

    @staticmethod
    def from_state(state):
        state = dict(state)
        cls = DETECTORS[state.pop("cls")]
        obj = cls.__new__(cls)
        obj.__dict__.update(state)
        return obj


class StaticThreshold(_Base):
    RULES = {"cpu_percent": 85, "memory_percent": 85, "error_rate": 0.10}

    def update(self, ts, x):
        limit = self.RULES.get(self.metric)
        return limit is not None and x > limit


class EWMAZScore(_Base):
    def __init__(self, metric, alpha=0.005, z=3.0, consecutive=3, warmup=120):
        super().__init__(metric)
        self.alpha, self.z, self.consecutive, self.warmup = alpha, z, consecutive, warmup
        self.mean = None
        self.var = 0.0
        self.n = 0
        self.run = 0

    def update(self, ts, x):
        x = _transform(self.metric, x)
        self.n += 1
        if self.mean is None:
            self.mean = x
            return False
        sd = math.sqrt(self.var) or 1e-9
        score = METRIC_CFG[self.metric]["direction"] * (x - self.mean) / sd
        anomalous = self.n > self.warmup and score > self.z
        if not anomalous:  # don't let anomalies drag the baseline
            d = x - self.mean
            self.mean += self.alpha * d
            self.var = (1 - self.alpha) * (self.var + self.alpha * d * d)
        self.run = self.run + 1 if anomalous else 0
        return self.run >= self.consecutive


class SeasonalCUSUM(_Base):
    def __init__(self, metric, bucket_s=900, warmup_days=1, z_spike=5.0, consecutive=2,
                 cusum_k=1.5, cusum_h=30.0, profile_rate=0.01, scale_alpha=0.01):
        super().__init__(metric)
        self.bucket_s, self.warmup_s = bucket_s, warmup_days * DAY_S
        self.z_spike, self.consecutive = z_spike, consecutive
        self.cusum_k, self.cusum_h = cusum_k, cusum_h
        self.profile_rate, self.scale_alpha = profile_rate, scale_alpha
        nb = DAY_S // bucket_s
        self.sum = [0.0] * nb    # warmup accumulators
        self.cnt = [0] * nb
        self.prof = None         # per-bucket expected value, set after warmup
        self.scale = None        # EWMA of |residual| (mean absolute deviation)
        self.t0 = None
        self.sumsq = [0.0] * nb
        self.cusum = 0.0
        self.run = 0

    def _expected(self, ts):
        # Linear interpolation between bucket centres keeps the profile smooth.
        pos = (ts % DAY_S) / self.bucket_s - 0.5
        i = math.floor(pos)
        w = pos - i
        nb = len(self.prof)
        return (1 - w) * self.prof[i % nb] + w * self.prof[(i + 1) % nb]

    def _finish_warmup(self, ts):
        nb = len(self.sum)
        self.prof = [self.sum[i] / self.cnt[i] if self.cnt[i] else None for i in range(nb)]
        known = [v for v in self.prof if v is not None]
        fill = sum(known) / len(known)
        self.prof = [fill if v is None else v for v in self.prof]
        # Pooled within-bucket variance seeds the noise scale (mean |dev| = 0.798 sigma).
        var = [self.sumsq[i] / self.cnt[i] - (self.sum[i] / self.cnt[i]) ** 2
               for i in range(nb) if self.cnt[i] > 1]
        self.scale = max(0.798 * math.sqrt(max(sum(var) / len(var), 0.0)), 1e-6)
        self.sum = self.cnt = self.sumsq = None

    def update(self, ts, x):
        x = _transform(self.metric, x)
        if self.t0 is None:
            self.t0 = ts
        if self.prof is None:
            if ts - self.t0 < self.warmup_s:
                b = int(ts % DAY_S) // self.bucket_s
                self.sum[b] += x
                self.cnt[b] += 1
                self.sumsq[b] += x * x
                return False
            self._finish_warmup(ts)

        r = x - self._expected(ts)
        z = METRIC_CFG[self.metric]["direction"] * r / (1.25 * self.scale + 1e-9)

        # Capped so a long fault doesn't keep the alarm latched for hours after recovery.
        self.cusum = min(2 * self.cusum_h, max(0.0, self.cusum + z - self.cusum_k))
        spike = z > self.z_spike
        self.run = self.run + 1 if spike else 0
        alarm = self.run >= self.consecutive or self.cusum > self.cusum_h

        if abs(z) < 3 and not alarm:  # learn only from normal-looking points
            b = int(ts % DAY_S) // self.bucket_s
            self.prof[b] += self.profile_rate * (x - self.prof[b])
            self.scale += self.scale_alpha * (abs(r) - self.scale)
        return alarm


DETECTORS = {c.__name__: c for c in (StaticThreshold, EWMAZScore, SeasonalCUSUM)}
