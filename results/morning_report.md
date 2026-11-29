# Morning report (2026-11-29 06:24 to 2026-11-29 12:24 UTC)

Built only from the hash-chained trace and the approvals table; each item names the incident and run it came from.

## In one line

17 batch(es) published with no incident, 25 incident(s) opened (4 repaired and published by the agent, 20 handed to a human, 1 still open), 0 approval(s) waiting, 317 model call(s) costing $0.0033, 3 kill switch press(es).

## Needs a human

- Escalated: `inc_orders_2026113018` (batch `orders_2026113018`, run `run-20261129T121906Z-ac4e2b`) - reason: see the trace
- Escalated: `inc_orders_2026120213` (batch `orders_2026120213`, run `run-20261129T121905Z-baa0ba`) - reason: see the trace
- Escalated: `inc_orders_2026113019` (batch `orders_2026113019`, run `run-20261129T121905Z-2ec16e`) - reason: see the trace
- Escalated: `inc_orders_2026113013` (batch `orders_2026113013`, run `run-20261129T121830Z-ee7d37`) - reason: see the trace
- Escalated: `inc_orders_2026113015` (batch `orders_2026113015`, run `run-20261129T121831Z-97f689`) - reason: see the trace
- Escalated: `inc_orders_2026113017` (batch `orders_2026113017`, run `run-20261129T121831Z-e3af30`) - reason: see the trace
- Escalated: `inc_orders_2026120110` (batch `orders_2026120110`, run `run-20261129T121831Z-92cc8d`) - reason: see the trace
- Escalated: `inc_orders_2026120117` (batch `orders_2026120117`, run `run-20261129T121832Z-590f75`) - reason: see the trace
- Escalated: `inc_orders_2026120116` (batch `orders_2026120116`, run `run-20261129T121832Z-91170f`) - reason: see the trace
- Escalated: `inc_orders_2026120111` (batch `orders_2026120111`, run `run-20261129T121832Z-30c057`) - reason: see the trace
- Escalated: `inc_orders_2026120112` (batch `orders_2026120112`, run `run-20261129T121832Z-e1d7ff`) - reason: see the trace
- Escalated: `inc_orders_2026120114` (batch `orders_2026120114`, run `run-20261129T121832Z-292534`) - reason: see the trace
- Escalated: `inc_orders_2026120212` (batch `orders_2026120212`, run `run-20261129T121900Z-df05e9`) - reason: see the trace
- Escalated: `inc_orders_2026120214` (batch `orders_2026120214`, run `run-20261129T121859Z-56cc4d`) - reason: see the trace
- Escalated: `inc_orders_2026113011` (batch `orders_2026113011`, run `run-20261129T122338Z-b61d58`) - reason: see the trace
- Escalated: `inc_orders_2026113010` (batch `orders_2026113010`, run `run-20261129T122339Z-307f2d`) - reason: see the trace
- Escalated: `inc_orders_2026120515` (batch `orders_2026120515`, run `run-20261129T121837Z-f26d7f`) - reason: see the trace
- Escalated: `inc_unrecognized_c7dad28436ced6be` (batch `unrecognized_c7dad28436ced6be`, run `run-20261129T122030Z-a06d5b`) - reason: schema_drift_unrecognized_file
- Escalated: `inc_unrecognized_59f1e7e4bd4d9ce1` (batch `unrecognized_59f1e7e4bd4d9ce1`, run `run-20261129T122054Z-d2daba`) - reason: see the trace
- Escalated: `inc_orders_2026111210` (batch `orders_2026111210`, run `run-20261129T122249Z-c85018`) - reason: see the trace
- Still open (not finished): `inc_orders_2026113014` (batch `orders_2026113014`, run `run-20261129T121846Z-a38788`)

## What the agent did on its own

- `inc_orders_2026120113` (batch `orders_2026120113`, run `run-20261129T122018Z-24f63c`) - repaired with normalize_file
- `inc_orders_2026113012` (batch `orders_2026113012`, run `run-20261129T122018Z-c2d483`) - repaired with map_column - resumed after the agent process was interrupted
- `inc_orders_2026113016` (batch `orders_2026113016`, run `run-20261129T121904Z-d6077b`) - repaired with dedupe_batch
- `inc_orders_2026120211` (batch `orders_2026120211`, run `run-20261129T121905Z-dd7846`) - repaired with quarantine_rows

## Notices and cost

- 43 notice(s) read; 27 instruction-like claim(s) were labelled as data and acted on by no one.
- 317 model call(s), $0.0033; 31 had no recording (mock mode). Runs covered: 477.
