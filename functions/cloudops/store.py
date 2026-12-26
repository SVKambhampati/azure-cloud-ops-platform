"""Storage for events, incidents and detector state.

TableStore keys every table for the queries the dashboard makes: events use
PartitionKey=service and RowKey=inverted timestamp, so "latest N for a service"
is a single-partition range read that returns newest first. The original design
wrote one blob per event and re-downloaded all of them on every poll.
MemoryStore has the same interface for tests and local replay.
"""
import json

_MAX_TS_MS = 10**13  # inverted-timestamp RowKeys sort newest first (valid until year 2286)


def _rk(ts, suffix=""):
    return f"{_MAX_TS_MS - 1 - int(ts * 1000):013d}{suffix}"


class MemoryStore:
    def __init__(self):
        self.events, self.incidents, self.state = {}, {}, {}

    def load_state(self, service):
        return self.state.get(service)

    def save_state(self, service, state):
        self.state[service] = json.loads(json.dumps(state))  # same round-trip as Table storage

    def save_events(self, service, rows):
        self.events.setdefault(service, []).extend(rows)

    def upsert_incidents(self, incidents):
        for inc in incidents:
            self.incidents[inc["id"]] = dict(inc)

    def latest_events(self, service=None, limit=50):
        rows = self.events.get(service, []) if service else [r for v in self.events.values() for r in v]
        return sorted(rows, key=lambda r: r["timestamp"], reverse=True)[:limit]

    def latest_incidents(self, limit=50):
        return sorted(self.incidents.values(), key=lambda i: i["start"], reverse=True)[:limit]


class TableStore:
    def __init__(self, conn_str, prefix="cloudops"):
        from azure.data.tables import TableServiceClient

        svc = TableServiceClient.from_connection_string(conn_str)
        self.events = svc.create_table_if_not_exists(f"{prefix}events")
        self.incidents = svc.create_table_if_not_exists(f"{prefix}incidents")
        self.state = svc.create_table_if_not_exists(f"{prefix}state")

    def load_state(self, service):
        from azure.core.exceptions import ResourceNotFoundError

        try:
            e = self.state.get_entity(service, "state")
        except ResourceNotFoundError:
            return None
        # Detector state is split one property per metric to stay under the 64 KiB property limit.
        return {"detectors": {k[4:]: json.loads(v) for k, v in e.items() if k.startswith("det_")},
                "tracker": json.loads(e["tracker"]), "last_ts": e["last_ts"]}

    def save_state(self, service, state):
        entity = {"PartitionKey": service, "RowKey": "state", "tracker": json.dumps(state["tracker"]),
                  "last_ts": float(state["last_ts"])}
        for m, s in state["detectors"].items():
            entity[f"det_{m}"] = json.dumps(s)
        self.state.upsert_entity(entity)

    def save_events(self, service, rows):
        ops = []
        for i, r in enumerate(rows):
            ops.append(("upsert", {"PartitionKey": service, "RowKey": _rk(r["timestamp"], f"-{i:03d}"),
                                   "timestamp_s": r["timestamp"], "metrics": json.dumps(r["metrics"]),
                                   "anomalies": ",".join(r["anomalies"])}))
        for i in range(0, len(ops), 100):  # entity-group transactions cap at 100 ops per partition
            self.events.submit_transaction(ops[i:i + 100])

    def upsert_incidents(self, incidents):
        for inc in incidents:
            self.incidents.upsert_entity({"PartitionKey": "incident", "RowKey": _rk(inc["start"], f"-{inc['service']}"),
                                          "body": json.dumps(inc)})

    def latest_events(self, service=None, limit=50):
        services = [service] if service else [e["PartitionKey"] for e in self.state.list_entities(select=["PartitionKey"])]
        rows = []
        for s in services:
            pages = self.events.query_entities("PartitionKey eq @pk", parameters={"pk": s},
                                               results_per_page=limit).by_page()
            for e in next(pages, []):
                rows.append({"service": s, "timestamp": e["timestamp_s"], "metrics": json.loads(e["metrics"]),
                             "anomalies": [a for a in e["anomalies"].split(",") if a]})
        return sorted(rows, key=lambda r: r["timestamp"], reverse=True)[:limit]

    def latest_incidents(self, limit=50):
        pages = self.incidents.query_entities("PartitionKey eq 'incident'", results_per_page=limit).by_page()
        return [json.loads(e["body"]) for e in next(pages, [])]
