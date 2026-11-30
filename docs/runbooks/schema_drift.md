# Runbook: Schema drift

When: a column is renamed, swapped or changes type.

Auditor checks that point here: `schema_unknown_column`, `schema_missing_column`, `schema_contracted_rename`, `type_cast_failure`, `column_swap_suspected`.

## What NightShift does on its own

- A rename listed in `meta.column_aliases` (the upstream team agreed it) is mapped on the fast path and the batch is published after the verifier and soak pass.
- An uncontracted rename is diagnosed from profile evidence (type, null rate, range, distinct count). If the evidence matches, the model's plan maps it; otherwise the batch is held and escalated.
- Unparseable values (`"$1,234.56"` in an amount) are quarantined, never coerced to null. A silent swap of two compatible columns is held and escalated.

## What a person does

- Ask the upstream team what changed and whether it is permanent.
- If it is a rename they agree to, record it so the next file is a fast path: `python -m nightshift contract list`, then `python -m nightshift contract add-alias --batch B --alias A --to C --by NAME`. The database checks the alias is a real header of that batch's file.
- Ask for a redelivery of the held batch; it stays held until then.
- **Never, by hand or by prompt:** change units, scale, currency or timezone (for example divide amounts by 100), remap business values, invent or drop rows, or edit the raw landed file. NightShift has no action for these; a person who must do one does it upstream and asks for a redelivery.

## Where the evidence is

The incident report (`python -m nightshift report latest`) cites trace events for every sentence; `python -m nightshift replay latest` re-decides every gate decision from the trace. Why these limits exist: `SAFETY.md`.
