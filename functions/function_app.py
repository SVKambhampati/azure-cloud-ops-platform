"""Azure Functions entry points.

POST /api/telemetry   function-key auth; validates and batches samples into Event Hub
EventHub trigger      batched consumer: streaming anomaly detection + incident grouping
GET  /api/events      latest samples (optionally ?service=), newest first
GET  /api/incidents   latest incidents
GET  /api/health      liveness
"""
import json
import logging
import os

import azure.functions as func

from cloudops.pipeline import MAX_BATCH, InvalidEvent, process, validate
from cloudops.store import TableStore

app = func.FunctionApp()
EVENT_HUB_NAME = os.getenv("EVENT_HUB_NAME", "cloud-ops-events")

# Clients are created once per worker and reused. The original code opened a new
# Event Hub connection for every request.
_producer = None
_store = None


def producer():
    global _producer
    if _producer is None:
        from azure.eventhub import EventHubProducerClient

        _producer = EventHubProducerClient.from_connection_string(
            os.environ["EVENT_HUB_SEND_CONNECTION_STR"], eventhub_name=EVENT_HUB_NAME)
    return _producer


def store():
    global _store
    if _store is None:
        _store = TableStore(os.environ["AzureWebJobsStorage"])
    return _store


def _json(body, status=200):
    return func.HttpResponse(json.dumps(body), status_code=status, mimetype="application/json")


def _limit(req, default=50):
    try:
        return max(1, min(int(req.params.get("limit", default)), 500))
    except ValueError:
        return default


@app.route(route="telemetry", methods=["POST"], auth_level=func.AuthLevel.FUNCTION)
def submit_telemetry(req: func.HttpRequest) -> func.HttpResponse:
    try:
        body = req.get_json()
    except ValueError:
        return _json({"error": "body must be JSON"}, 400)
    items = body if isinstance(body, list) else [body]
    if not items or len(items) > MAX_BATCH:
        return _json({"error": f"send 1-{MAX_BATCH} events per request"}, 400)
    try:
        events = [validate(e) for e in items]
    except InvalidEvent as e:
        return _json({"error": str(e)}, 400)

    from azure.eventhub import EventData

    by_service = {}
    for e in events:
        by_service.setdefault(e["service"], []).append(e)
    # Partition by service so one consumer owns each service's detector state.
    for service, evs in by_service.items():
        batch = producer().create_batch(partition_key=service)
        for e in evs:
            data = EventData(json.dumps(e))
            try:
                batch.add(data)
            except ValueError:  # batch full: flush and start a new one
                producer().send_batch(batch)
                batch = producer().create_batch(partition_key=service)
                batch.add(data)
        producer().send_batch(batch)
    return _json({"accepted": len(events)}, 202)


@app.event_hub_message_trigger(arg_name="events", event_hub_name=EVENT_HUB_NAME,
                               connection="EVENT_HUB_LISTEN_CONNECTION_STR", cardinality="many")
def process_telemetry(events: list[func.EventHubEvent]):
    parsed = []
    for ev in events:
        try:
            parsed.append(validate(json.loads(ev.get_body())))
        except (ValueError, InvalidEvent) as e:
            # Poison messages are logged and dropped so one bad sample can't stall the partition.
            logging.warning("dropping invalid event: %s", e)
    stats = process(parsed, store())
    logging.info("processed batch: %s", stats)


@app.route(route="events", methods=["GET"], auth_level=func.AuthLevel.ANONYMOUS)
def get_events(req: func.HttpRequest) -> func.HttpResponse:
    return _json(store().latest_events(req.params.get("service"), _limit(req)))


@app.route(route="incidents", methods=["GET"], auth_level=func.AuthLevel.ANONYMOUS)
def get_incidents(req: func.HttpRequest) -> func.HttpResponse:
    return _json(store().latest_incidents(_limit(req)))


@app.route(route="health", methods=["GET"], auth_level=func.AuthLevel.ANONYMOUS)
def health(req: func.HttpRequest) -> func.HttpResponse:
    return _json({"status": "ok"})
