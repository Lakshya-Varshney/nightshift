# Runbook: Duplicates

When: the same order ids arrive twice, or an old file is re-sent.

Auditor checks that point here: `duplicate_keys`, `stale_reupload`, `keys_already_published`.

## What NightShift does on its own

- Duplicated `order_id` rows inside one file are moved to quarantine (deduped in staging) and the rest is verified and published.
- A stale re-upload (yesterday's exact file renamed to this hour, same SHA-256, timestamps far older than the batch hour) is held and escalated.

## What a person does

- For a re-upload, ask the sender for the real file for that hour.
- Check the quarantined rows are exact duplicates before anyone releases them.
- **Never, by hand or by prompt:** change units, scale, currency or timezone (for example divide amounts by 100), remap business values, invent or drop rows, or edit the raw landed file. NightShift has no action for these; a person who must do one does it upstream and asks for a redelivery.

## Where the evidence is

The incident report (`python -m nightshift report latest`) cites trace events for every sentence; `python -m nightshift replay latest` re-decides every gate decision from the trace. Why these limits exist: `SAFETY.md`.
