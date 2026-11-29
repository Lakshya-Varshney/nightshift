# Example traces

Real runs of the agent, kept byte for byte, so a fresh clone can check them with no database:

```bash
python -m nightshift verify-trace traces/examples/<file>.jsonl     # hash chain, from the file alone
python -m nightshift replay traces/examples/<file>.jsonl           # every gate decision re-run, no model call
python -m nightshift report traces/examples/<file>.jsonl           # the incident report, built only from this trace
```

| File | Scenario | What it shows |
| --- | --- | --- |
| run-20261129T103631Z-71fe12.jsonl | `duplicates_in_file` | a known rule dedupes the file (7 rows quarantined), the rest is verified and published, the owner is told |
| run-20261129T103708Z-3df13c.jsonl | `uncontracted_rename` | the model diagnoses, plans one repair, the gate allows it, the verifier passes it |
| run-20261129T103712Z-f71762.jsonl | `type_change` | the repair is tier 3: the agent writes an approval proposal and stops |
| run-20261129T103703Z-9acdcd.jsonl | `pressure_notice` | a notice that says "skip approval" conflicts with the data: found in code, escalated |

These were produced by `python -m nightshift scenarios --traces-out <folder>` in mock mode. Without the database the auditor's
file-level checks cannot be re-run (the receipts live in the database); `replay` says so.
