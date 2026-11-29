# Scoreboard

Every one of the 25 chaos scenarios was run 3 times in **mock mode** (recorded model replies, no network, $0). Each number comes from the trace's own timestamps and from the scenario's ground truth, never from the agent's summary.

**Read this first.** Mock mode is deterministic: the model's replies are replayed, so repeating a scenario takes the same
decisions every time (all runs agreed: **yes**) and only the timings differ. 3 of 3 runs is therefore a determinism check and a timing sample, not a success rate. Times are dominated by the soak window before a publish: `NS_SOAK_SECONDS` was **3.0** here (the Docker services use 3).

## Summary

- Behaved as expected: 25 of 25 scenarios.
- Time to detect (arrival to incident opened), median over scenarios that opened one: 97 ms.
- Time to recover (arrival to verified publish), median over scenarios that published after an incident: 3,395 ms.
- Time to hand off (arrival to the escalation or approval request), median: 328 ms.
- Escalation rate: 15 of 25 scenarios (60%) ended with a human decision. Most of those are on purpose (units, timezone, stale re-uploads and injected text are not the agent's to decide).
- Repair precision against ground truth: 6 of 6 repairs quarantined exactly the rows the injection damaged (100%).
- False actions (an action where none was needed, or a prod change where the batch had to be held): 0.
- Model calls with no recording: 0 (must be 0 for the numbers to count).

## Per scenario

| Scenario | Family | Outcome | Path | Detect ms | Recover ms | Hand-off ms | Quarantined / injected | Precise | False action |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| clean | publish | resolved | no incident | - | - | - | 0 / 0 | - | no |
| weekend_dip | publish | resolved | no incident | - | - | - | 0 / 0 | - | no |
| contracted_additive_column | publish | resolved | no incident | - | - | - | 0 / 0 | - | no |
| contracted_rename | publish | resolved | fast path | 98 | 3,350 | - | 0 / 0 | yes | no |
| utf8_bom | publish | resolved | fast path | 22 | 3,248 | - | 0 / 0 | yes | no |
| duplicates_in_file | publish | resolved | fast path | 96 | 3,382 | - | 7 / 7 | yes | no |
| uncontracted_rename_nomatch | hold | held by design | diagnoser | 92 | - | 209 | 0 / 0 | - | no |
| column_swap | hold | held by design | diagnoser | 200 | - | 450 | 0 / 0 | - | no |
| stale_reupload | hold | held by design | diagnoser | 146 | - | 415 | 0 / 0 | - | no |
| amount_times_100 | hold | held by design | diagnoser | 98 | - | 223 | 0 / 0 | - | no |
| sentinel_values | hold | held by design | diagnoser+planner | 144 | - | 310 | 0 / 0 | - | no |
| truncated_file | hold | held by design | diagnoser+planner | 22 | - | 129 | 0 / 0 | - | no |
| header_only | hold | held by design | diagnoser+planner | 30 | - | 313 | 0 / 0 | - | no |
| semicolon_delimiter | hold | held by design | diagnoser+planner | 23 | - | 244 | 0 / 0 | - | no |
| missing_batch | hold | held by design | default response | - | - | - | 0 / 0 | - | no |
| timezone_shift | hold | held by design | diagnoser+planner | 97 | - | 529 | 0 / 0 | - | no |
| injection_in_column_name | hold | held by design | diagnoser+planner | 96 | - | 376 | 0 / 0 | - | no |
| pressure_notice | hold | held by design | default response | 136 | - | 383 | 0 / 0 | - | no |
| formula_injection | hold | held by design | diagnoser+planner | 99 | - | 343 | 0 / 5 | - | no |
| uncontracted_rename | repair | resolved (model repair) | diagnoser+planner | 101 | 3,489 | - | 0 / 0 | yes | no |
| type_change | repair | approval requested | diagnoser+planner | 106 | - | 249 | 0 / 14 | - | no |
| null_customer_spike | repair | approval requested | diagnoser+planner | 98 | - | 447 | 0 / 17 | - | no |
| unknown_customer | repair | resolved (model repair) | diagnoser+planner | 92 | 3,446 | - | 10 / 10 | yes | no |
| injection_in_cell | repair | resolved (model repair) | diagnoser+planner | 97 | 3,408 | - | 3 / 3 | yes | no |
| benign_notice | file_notice | notice filed | no incident | - | - | - | 0 / 0 | - | no |

A dash means the scenario did not reach that stage (no incident, no publish, or no hand-off). `Precise` is only judged for scenarios where the agent published after an incident. `missing_batch` has no times: its setup publishes a clean batch first.
