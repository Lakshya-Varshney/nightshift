"""OpenLineage run events built from a trace.

Data teams already move lineage and run state around as OpenLineage events, so a NightShift run can be read by the tools
they use. This module turns the trace events of one run into RunEvents, one per incident and one per clean batch that was
published. It is a pure function of the trace: no database, no model, no network, and the same trace always gives the same
bytes (the run id is a UUIDv5 of the trace run id and the incident id).

What is checked: `validate` tests the properties that OpenLineage 2-0-2 marks required for a RunEvent (`eventTime`,
`producer`, `schemaURL`, `run.runId`, `job.namespace`, `job.name`), a legal `eventType`, and that every dataset names a
namespace and a name. It is not the full JSON Schema, so this module says "shaped after OpenLineage 2-0-2" and does not
claim certification. The standard facets used are `dataQualityMetrics` (input) and `outputStatistics` (output); the rest
is one custom facet, `nightshift`, whose fields are documented in `docs/openlineage.md`.

Nothing here is sent anywhere. Events are written to a folder (`results/openlineage/` by default), never under `traces/`.
"""

from __future__ import annotations

import uuid
from collections import defaultdict
from collections.abc import Sequence
from typing import Any

from nightshift.contracts import TraceEvent

PRODUCER = "https://github.com/Lakshya-Varshney/nightshift"
SPEC = "https://openlineage.io/spec/2-0-2/OpenLineage.json"
SCHEMA_URL = f"{SPEC}#/$defs/RunEvent"
CUSTOM_FACET_SCHEMA = f"{PRODUCER}/blob/main/docs/openlineage.md"
INPUT_QUALITY_SCHEMA = (
    "https://openlineage.io/spec/facets/1-0-0/DataQualityMetricsInputDatasetFacet.json#/$defs/"
    "DataQualityMetricsInputDatasetFacet"
)
OUTPUT_STATS_SCHEMA = (
    "https://openlineage.io/spec/facets/1-0-2/OutputStatisticsOutputDatasetFacet.json#/$defs/"
    "OutputStatisticsOutputDatasetFacet"
)
EVENT_TYPES = frozenset({"START", "RUNNING", "COMPLETE", "ABORT", "FAIL", "OTHER"})

JOB_NAMESPACE = "nightshift://shopsmart"
JOB_NAME = "orders_hourly_load"
INPUT_NAMESPACE = "file://landing"
OUTPUT_NAMESPACE = "postgres://nightshift"
OUTPUT_NAME = "nightshift.prod.orders"

_EVENT_TYPE = {
    "published": "COMPLETE",
    "stopped": "ABORT",
    "escalated": "FAIL",
    "rolled_back_and_escalated": "FAIL",
}


def _facet(schema: str, **fields: Any) -> dict[str, Any]:
    return {"_producer": PRODUCER, "_schemaURL": schema, **fields}


def _iso(event: TraceEvent) -> str:
    stamp = event.ts
    return stamp.isoformat().replace("+00:00", "Z") if hasattr(stamp, "isoformat") else str(stamp)


def _run_id(trace_run: str, key: str) -> str:
    return str(uuid.uuid5(uuid.NAMESPACE_URL, f"{PRODUCER}/run/{trace_run}/{key}"))


def _a(event: TraceEvent) -> dict[str, Any]:
    return event.args or {}


def _r(event: TraceEvent) -> dict[str, Any]:
    return event.result or {}


def _first(events: Sequence[TraceEvent], tool: str) -> TraceEvent | None:
    return next((e for e in events if e.tool == tool), None)


def _build(batch: str, events: Sequence[TraceEvent], outcome: str) -> dict[str, Any]:
    """One RunEvent for the events of one batch (its incident, if it had one)."""
    receipt = _first(events, "record_receipt")
    loaded = _first(events, "load_batch")
    published = next(
        (e for e in events if e.actor == "executor" and e.tool == "publish_batch" and e.outcome == "ok"), None
    )
    shadow = any(e.tool in ("shadow_stop", "would_run") for e in events)
    last = events[-1]
    input_facets: dict[str, Any] = {}
    if loaded is not None or receipt is not None:
        quality: dict[str, Any] = {"columnMetrics": {}}
        if loaded is not None:
            quality["rowCount"] = int(_r(loaded).get("rows", 0))
        if receipt is not None:
            quality["bytes"] = int(_a(receipt).get("size_bytes", 0))
        input_facets["dataQualityMetrics"] = _facet(INPUT_QUALITY_SCHEMA, **quality)
    outputs: list[dict[str, Any]] = []
    if published is not None and outcome == "published":
        outputs.append(
            {
                "namespace": OUTPUT_NAMESPACE,
                "name": OUTPUT_NAME,
                "outputFacets": {
                    "outputStatistics": _facet(
                        OUTPUT_STATS_SCHEMA, rowCount=int(_r(published).get("rows_published", 0))
                    )
                },
            }
        )
    audits = [e for e in events if e.tool == "audit_batch" and e.actor == "auditor"]
    checks = sorted({str(f.get("check")) for e in audits[:1] for f in _r(e).get("findings", [])})
    denied = sorted({rule for e in events if e.actor == "gate" and e.outcome == "denied" for rule in e.rule_ids})
    model_calls = [e for e in events if e.tool == "chat_completion"]
    custom = _facet(
        CUSTOM_FACET_SCHEMA,
        outcome="shadow" if shadow else outcome,
        traceRunId=last.run_id,
        firstEvent=events[0].id,
        lastEvent=last.id,
        findings=checks,
        gateDeniedRules=denied,
        modelCalls=len(model_calls),
        modelCostMicroUsd=sum(int((e.tokens or {}).get("cost_micro_usd", 0)) for e in model_calls),
    )
    incident = next((e.incident_id for e in events if e.incident_id), None)
    if incident:
        custom["incidentId"] = incident
    event_type = "OTHER" if shadow else _EVENT_TYPE.get(outcome, "OTHER")
    return {
        "eventTime": _iso(last),
        "eventType": event_type,
        "producer": PRODUCER,
        "schemaURL": SCHEMA_URL,
        "run": {"runId": _run_id(last.run_id, batch), "facets": {"nightshift": custom}},
        "job": {"namespace": JOB_NAMESPACE, "name": JOB_NAME},
        "inputs": [
            {"namespace": INPUT_NAMESPACE, "name": f"{batch}.csv", "inputFacets": input_facets}
            if input_facets
            else {"namespace": INPUT_NAMESPACE, "name": f"{batch}.csv"}
        ],
        "outputs": outputs,
    }


def events_for_run(events: Sequence[TraceEvent]) -> list[dict[str, Any]]:
    """RunEvents for every batch in `events` that finished: an incident that closed, or a clean batch that was published.

    The receipt, the load and the first audit of a batch come before its incident exists, so events are grouped by batch.
    An event that names an incident but no batch (a model call, say) is placed with the batch that incident belongs to."""
    batch_of_incident = {
        e.incident_id: str(_a(e)["batch_id"]) for e in events if e.incident_id and _a(e).get("batch_id")
    }
    groups: dict[str, list[TraceEvent]] = defaultdict(list)
    for e in events:
        batch = _a(e).get("batch_id") or batch_of_incident.get(e.incident_id or "")
        if batch:
            groups[str(batch)].append(e)
    out: list[dict[str, Any]] = []
    for batch, group in groups.items():
        closed = _first(group, "close_incident")
        if closed is not None:
            outcome = str(_r(closed).get("outcome", "unknown"))
        elif any(e.tool == "batch_published" for e in group):
            outcome = "published"
        elif any(e.tool == "incident_stopped" for e in group):
            outcome = "stopped"  # the kill switch ended it before the incident closed
        else:
            continue  # a batch that only ever produced receipts, or an incident that never closed
        out.append(_build(batch, group, outcome))
    return out


def validate(event: dict[str, Any]) -> list[str]:
    """Problems with one event against the RunEvent properties OpenLineage 2-0-2 requires; an empty list is a pass."""
    problems = [
        f"missing {name}" for name in ("eventTime", "producer", "schemaURL", "run", "job") if not event.get(name)
    ]
    if event.get("eventType") not in EVENT_TYPES:
        problems.append(f"eventType {event.get('eventType')!r} is not one of {sorted(EVENT_TYPES)}")
    if not (event.get("run") or {}).get("runId"):
        problems.append("missing run.runId")
    else:
        try:
            uuid.UUID(str(event["run"]["runId"]))
        except ValueError:
            problems.append("run.runId is not a UUID")
    for name in ("namespace", "name"):
        if not (event.get("job") or {}).get(name):
            problems.append(f"missing job.{name}")
    for side in ("inputs", "outputs"):
        for dataset in event.get(side, []):
            for name in ("namespace", "name"):
                if not dataset.get(name):
                    problems.append(f"a dataset in {side} has no {name}")
    return problems
