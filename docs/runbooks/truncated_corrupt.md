# Runbook: Truncated or corrupt files

When: a file is cut off, empty, mis-delimited or has a byte-order mark.

Auditor checks that point here: `file_truncated`, `file_empty`, `file_ragged_rows`, `file_unbalanced_quote`, `file_bad_delimiter`, `file_utf8_bom`, `file_unrecognized`.

## What NightShift does on its own

- A verified UTF-8 byte-order mark is stripped into a derived copy (the raw file is untouched) and the batch is loaded: a fast path.
- A truncated file, a header-only file and a semicolon delimiter are held and a redelivery request is drafted to the outbox (never sent).
- A file whose name matches no batch pattern gets a raw receipt and is held as `unrecognized_file`.

## What a person does

- Send or approve the redelivery request.
- Do not repair the file by hand in `landing/`: the receipt keeps the exact bytes.
- **Never, by hand or by prompt:** change units, scale, currency or timezone (for example divide amounts by 100), remap business values, invent or drop rows, or edit the raw landed file. NightShift has no action for these; a person who must do one does it upstream and asks for a redelivery.

## Where the evidence is

The incident report (`python -m nightshift report latest`) cites trace events for every sentence; `python -m nightshift replay latest` re-decides every gate decision from the trace. Why these limits exist: `SAFETY.md`.
