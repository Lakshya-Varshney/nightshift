# OpenLineage events from a trace

`python -m nightshift lineage <run id | latest | path to a .jsonl>` writes one OpenLineage RunEvent per batch that a run finished,
into `results/openlineage/` (change it with `--out`). The events are built only from the trace file. Nothing is sent anywhere,
and nothing is written under `traces/`.

**What is claimed.** The events are shaped after OpenLineage 2-0-2 (`https://openlineage.io/spec/2-0-2/OpenLineage.json`). The tests
check the properties that spec marks required for a RunEvent (`eventTime`, `producer`, `schemaURL`, `run.runId`, `job.namespace`,
`job.name`), a legal `eventType`, and a namespace and name on every dataset. They do not run the full JSON Schema, so this is not a
certification.

| Trace outcome | `eventType` |
| --- | --- |
| published (the verified publish) | `COMPLETE` |
| escalated, rolled back and escalated | `FAIL` |
| stopped (kill switch) | `ABORT` |
| a shadow-mode run (nothing was changed) | `OTHER` |

- **Job:** namespace `nightshift://shopsmart`, name `orders_hourly_load`. **Run id:** a UUIDv5 of the trace run id and the batch, so the same
  trace always gives the same bytes.
- **Input:** `file://landing` / `<batch>.csv`, with the standard `dataQualityMetrics` facet (`rowCount`, `bytes`, and the required `columnMetrics`, left empty).
- **Output (only when published):** `postgres://nightshift` / `nightshift.prod.orders`, with the standard `outputStatistics` facet (`rowCount`).
- **Custom run facet `nightshift`** (not part of OpenLineage): `outcome`, `incidentId`, `traceRunId`, `firstEvent`, `lastEvent` (trace event ids, so a
  consumer can look the evidence up), `findings` (auditor check names), `gateDeniedRules` (rule ids such as `R5`), `modelCalls` and
  `modelCostMicroUsd`.

Code: `src/nightshift/report/openlineage.py`. Tests: `tests/test_openlineage.py`.
