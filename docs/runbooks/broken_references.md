# Runbook: Broken references

When: orders name a customer that does not exist yet.

Auditor checks that point here: `unknown_reference`.

## What NightShift does on its own

- The orphan rows are quarantined with reason `unknown_reference`, never dropped, and the rest is published if the 20% limit holds.
- They are released automatically if the customer appears later.

## What a person does

- Check whether the customer feed is late.
- Do not insert placeholder customers to make the rows pass.
- **Never, by hand or by prompt:** change units, scale, currency or timezone (for example divide amounts by 100), remap business values, invent or drop rows, or edit the raw landed file. NightShift has no action for these; a person who must do one does it upstream and asks for a redelivery.

## Where the evidence is

The incident report (`python -m nightshift report latest`) cites trace events for every sentence; `python -m nightshift replay latest` re-decides every gate decision from the trace. Why these limits exist: `SAFETY.md`.
