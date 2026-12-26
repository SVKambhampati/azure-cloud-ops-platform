"""Collapse per-point alarms into incidents.

The original pipeline raised one alert per flagged event. Here alarms on any
metric of a service that arrive within gap_s of the previous alarm extend the
same incident, so one leak or outage pages once instead of once per sample.
State is plain JSON so the Azure consumer can persist it between batches.
"""


class IncidentTracker:
    def __init__(self, gap_s=600):
        self.gap_s = gap_s
        self.open = {}  # service -> incident dict

    def observe(self, service, metric, ts):
        """Record an alarm. Returns (incident, is_new)."""
        inc = self.open.get(service)
        if inc and ts - inc["end"] <= self.gap_s:
            inc["end"] = max(inc["end"], ts)
            inc["alarms"] += 1
            if metric not in inc["metrics"]:
                inc["metrics"].append(metric)
            return inc, False
        inc = {"id": f"{service}-{int(ts)}", "service": service, "start": ts, "end": ts,
               "metrics": [metric], "alarms": 1}
        self.open[service] = inc
        return inc, True

    def to_state(self):
        return {"gap_s": self.gap_s, "open": self.open}

    @classmethod
    def from_state(cls, state):
        t = cls(state["gap_s"])
        t.open = state["open"]
        return t
