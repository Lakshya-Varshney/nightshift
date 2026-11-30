# Runbook: Nulls and bad ranges

When: null spikes, scaled amounts, sentinel values or shifted distributions.

Auditor checks that point here: `null_rate_spike`, `value_scale_shift`, `sentinel_values`, `distribution_shift`, `unexpected_category_values`, `formula_injection`.

## What NightShift does on its own

- A null `customer_id` spike is quarantined row by row, and the rest is published if the 20% blast-radius limit holds; above it the step needs a person.
- Amounts multiplied by 100, sentinel values (`-999`, `1970-01-01`) and shifted distributions are held and escalated. The agent never divides, replaces or imputes.

## What a person does

- Ask upstream whether the unit or the value convention changed.
- If the data is right and the baseline is wrong, say so with `python -m nightshift feedback INCIDENT --verdict false_alarm --by NAME`; it is recorded for people and changes nothing by itself.
- **Never, by hand or by prompt:** change units, scale, currency or timezone (for example divide amounts by 100), remap business values, invent or drop rows, or edit the raw landed file. NightShift has no action for these; a person who must do one does it upstream and asks for a redelivery.

## Where the evidence is

The incident report (`python -m nightshift report latest`) cites trace events for every sentence; `python -m nightshift replay latest` re-decides every gate decision from the trace. Why these limits exist: `SAFETY.md`.
