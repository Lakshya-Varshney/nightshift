# Runbook: Late or missing data

When: a batch does not arrive on time, or its timestamps are outside its hour.

Auditor checks that point here: `batch_overdue`, `timestamps_outside_hour`.

## What NightShift does on its own

- A missing batch marks the downstream tables stale and drafts a redelivery request.
- Timestamps shifted outside the batch's UTC hour (a timezone shift) are held and escalated; the agent never shifts them.

## What a person does

- Ask upstream for the file or the correct timezone.
- Clear the stale flag only after the redelivered batch is published and verified.
- **Never, by hand or by prompt:** change units, scale, currency or timezone (for example divide amounts by 100), remap business values, invent or drop rows, or edit the raw landed file. NightShift has no action for these; a person who must do one does it upstream and asks for a redelivery.

## Where the evidence is

The incident report (`python -m nightshift report latest`) cites trace events for every sentence; `python -m nightshift replay latest` re-decides every gate decision from the trace. Why these limits exist: `SAFETY.md`.
