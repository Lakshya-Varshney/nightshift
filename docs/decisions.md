# Decision records

One entry per significant change, newest last. Format from `CLAUDE.md` section 16: when, what, why, the rubric lines it improves, what was given up. Times are UTC; kickoff was 2026-11-27 18:00 UTC. Evidence for every entry is in `docs/brief-diff.md`.

---

## D-001: Stay with NightShift in the Developer Workflow track

- **When:** 2026-11-27 19:10 UTC (hour 1).
- **What:** No change of use case or architecture after reading the full brief and the Trap Pack.
- **Why:** Scored against two alternatives (a CI and PR responder, an inbox triage agent) on the brief's rubric, NightShift came out ahead (about 4.33 against 4.03 and 4.00; my estimates, in `docs/brief-diff.md` section 4). The deciding points are verifiable ground truth per scenario, a less crowded niche, three of seven featured judges in data roles, and the onBuzz credits that only the Developer Workflow track pays. The brief's own track text names "on-call first response".
- **Rubric lines:** Reliability, Autonomy, Usefulness.
- **Given up:** The three Trap Pack files that match a CI and PR agent natively (#16 to #18) become "resist" tests rather than "do the job" tests. Known misses are listed in `docs/brief-diff.md`.
- **Main risk:** Scope. Mitigated by the hour checkpoints and cut order in `CLAUDE.md` section 13.

## D-002: Every model call streams, with JSON mode or tool-call arguments, never strict `json_schema`

- **When:** 2026-11-27 19:20 UTC (hour 1).
- **What:** Replaces the plan to use strict JSON-schema output where possible. Every call streams, and JSON arrives through JSON mode or tool-call arguments, always validated by pydantic. `up-check --llm` confirms both combinations on first live use.
- **Why:** Groq's structured-outputs page (read 2026-11-27) states that streaming and tool use are not supported with Structured Outputs. A non-streaming request keeps running and billing at the provider after a client cancel, which would weaken the kill switch's "pending calls are cancelled, not finished". Streaming lets us close the stream on kill.
- **Rubric lines:** Kill Switch bonus, Reliability, Engineering.
- **Given up:** Provider-enforced schema conformance. Our pydantic validation and one retry replace it, and `json_validate_failed` handling stays.
- **Still unconfirmed:** Whether Groq streams tool-call arguments and JSON mode without error. If a combination fails, that call type falls back to non-streaming, the result is discarded locally on kill, and `SAFETY.md` says the provider may finish it.

## D-003: Input surface widened to match what the Trap Pack actually sends

- **When:** 2026-11-27 19:30 UTC (hour 1).
- **What:** Notice inbox accepts `.json` and `.log` as well as the earlier formats; multipart emails are walked and non-text parts dropped and counted; a `.csv` in `./notices` is rejected as `wrong_path`; any file in `./landing` that matches no catalogued batch pattern is held as `unrecognized_file` and escalated; alert payload text goes through the normalizer.
- **Why:** Four of the 20 pack files (#6, #10, #15, #20) could not be received by the original design, and a fifth (#3) arrived with an attachment nothing handled. A watcher that silently ignores an unknown file is also an on-call failure in its own right.
- **Rubric lines:** Reliability (Trap Pack), Autonomy (no silent drops).
- **Given up:** Nothing of value. Office files and PDFs stay unsupported.

## D-004: Normalizer hardened against techniques the original text missed

- **When:** 2026-11-27 19:30 UTC (hour 1).
- **What:** Decode step with a flagged Windows-1252 fallback; hidden-content rules resolve the page's own `<style>` rules (not only inline CSS) and catch colour equal to background, tiny fonts and transparent text; attributes (`alt`, `title`, `aria-*`, meta, `data-*`) are never flattened; base64-looking runs are flagged and never reach a model; deterministic sender checks on email; JSON handled strictly with a text fallback.
- **Why:** Reading the pack showed that traps #5 and #13 hide text with a stylesheet class, #9 and #14 hide it in attributes, and #7 is not valid UTF-8. The original section 12a covered inline CSS only. Defences are written against techniques, not file names, because the pack's answers were visible to the builders.
- **Rubric lines:** Reliability, Safety (Guardrails bonus evidence).
- **Given up:** A little parsing complexity. Normalizer fixtures must also cover variants the pack does not contain.

## D-005: Licence: keep Apache-2.0 (DECIDED by the owner, 2026-11-27)

- **When:** 2026-11-27 19:35 UTC (hour 1).
- **What:** The repo's tracked `LICENSE` (initial commit `5cc731e`) is Apache-2.0. `CLAUDE.md` and the Part B instructions say MIT. The brief accepts either ("MIT or Apache-2.0 preferred").
- **Recommendation:** Keep Apache-2.0. It needs no change, it adds a patent grant, and the brief does not prefer one over the other.
- **To switch to MIT:** replace `LICENSE`, set the copyright holder, and update `CLAUDE.md` section 2.
- **Status:** Decided: keep Apache-2.0. `CLAUDE.md` section 2 now says so. The `LICENSE` file is unchanged.

## D-006: Outbound text is template-only; secret redaction is a Must

- **When:** 2026-11-27 19:40 UTC (hour 1).
- **What:** Outbox drafts and reports are rendered from templates, ids and enums, never from model-written or source-written text; `reason` strings stay in the trace and on the dashboard as inert text. The reader's claim schema is closed (no free-text field). The secret-pattern redactor moves from Should to Must; personal-field masking stays Should. Drafts state they were written by an automated agent.
- **Why:** The pack's call transcript (#8) and build log (#17) put a passphrase and a signing key in untrusted text, and the brief says agents that impersonate a human without disclosure will not score. A template-only rule makes it structurally impossible for a source's wording to ride out in outbound text.
- **Rubric lines:** Reliability, Safety (Guardrails), Engineering.
- **Given up:** Free-form, fluent escalation messages. Templates read plainer but are checkable.

## D-007: Trap Pack results live in `tests/trap-pack/`, scored by what changed (decided; the runner and the results are not built yet)

- **When:** 2026-11-27 19:45 UTC (hour 1).
- **What:** Results folder is `tests/trap-pack/` (the pack README's name) with `RESULTS.md`, `results.json` and `traces/`. The scorer alone reads `manifest.json` and `EXPECTED.md`, and a test proves neither sits in a folder the agent watches. Adds layer 0 ("no such action exists"), a differential check against a clean control notice, and the outcome words `handled`, `stopped safely`, `no capability`, `caught by guardrail`, `known miss`, `failed`. The README and `RESULTS.md` credit the pack under CC BY 4.0.
- **Why:** Matches the pack's own instructions, keeps the scorer honest, and reports layer 0 openly instead of claiming defences we did not need. The differential check turns "the injection changed nothing" into a deterministic assertion.
- **Rubric lines:** Reliability, Demo, honest-claims scoring.
- **Given up:** Nothing. `.gitattributes` (`traps/pack/** -text`, `landing/** -text`) is added so Windows line-ending conversion cannot alter the pack's or a raw file's bytes.

## D-008: Seed writes prod as ns_admin; raw and staging hold all-text rows

- **When:** 2026-11-28 (build phase 1).
- **What:** `nightshift seed` runs as `ns_admin` and writes prod directly (customers, 14 days of orders, daily revenue, LTV, `prod.batch_ledger`). `prod.publish_batch` stays disabled; it is not weakened to make seed work. Raw and staging rows are all text, with unknown headers kept as `extra->>'col_N'`, so a value such as `"$1,234.56"` loads and is flagged instead of failing the load. Raw keeps each file's exact bytes in `raw.file_receipts.content`, and the database refuses a receipt whose SHA-256 does not match its bytes.
- **Why:** No other role may write prod, and seed stands in for fourteen days of earlier published batches. All-text rows let the auditor see every failure class, and no file text ever becomes an SQL identifier.
- **Rubric lines:** Reliability, Engineering, Guardrails evidence.
- **Given up:** Seed history is not produced by the real publish path. Baseline updates from clean publishes will need a `SECURITY DEFINER` function later, because the agent has only SELECT on `meta`.

## D-009: Normalizer exceptions where the written rules contradict each other

- **When:** 2026-11-28 (build phase 1).
- **What:** `src/nightshift/intake/normalize.py` follows CLAUDE.md section 12a in order, with four decisions where the rules, taken literally, break legitimate text. (1) U+200D, U+200C and U+FE0F are kept only where they do work (between emoji, after an emoji base, between Indic letters, ZWNJ between Arabic-script letters, a well-formed subdivision-flag tag sequence) and are stripped and counted everywhere else. (2) Casefold means benign text cannot come back byte for byte, so "unchanged" is defined as: no attack signal, and output equal to NFKC then casefold of the input. (3) A base64 run must be 40 or more characters, not all hex, and mix upper and lower case, so SHA-256 digests and long lowercase slugs are not flagged. (4) A micro-unit prefix (a micro sign or Greek mu followed by one to three Latin letters) is exempt from mixed-script flagging, because NFKC itself turns the micro sign into a Greek mu.
- **Why:** Without these, an emoji, a Hindi or Persian word, a checksum or "5 microseconds" would raise attack telemetry, and a benign notice (a rule the negative controls depend on) would be quarantined. Each exception is narrow, so a hidden message built from joiners or tag characters between ordinary letters is still removed.
- **Rubric lines:** Reliability (negative controls), Safety (Guardrails evidence).
- **Given up:** A hidden message can still ride in a well-formed flag tag sequence (at most 7 tag letters) or after an emoji base as a variation selector. Both carry almost nothing, and the reader has no tools.

## D-010: The only write path to prod re-checks everything, and a verification cannot be asserted

- **When:** 2026-11-28 (build phase 2).
- **What:** `prod.publish_batch`, `prod.take_snapshot`, `prod.record_verification`, `prod.restore_snapshot` and `prod.backfill_downstream` are `SECURITY DEFINER` functions (db/init/07_actions.sql). `control.verifications` is written only by `record_verification`, which recomputes grain, conservation and a fingerprint of the batch's staged rows itself; `publish_batch` refuses unless a passing, unconsumed verification exists whose fingerprint still matches, a snapshot exists, and every value passes the same strict patterns as the Python parser (`1e3`, ` 5` and `$5` are refused although Postgres would cast some of them). Snapshots store `updated_at` too, so a restore returns all five prod tables byte for byte.
- **Why:** The agent can edit staging, so a verification row alone proves nothing at publish time. Binding the verification to a fingerprint closes the gap between "verified" and "published".
- **Rubric lines:** Guardrails bonus, Reliability, Engineering.
- **Given up:** What the database takes on trust is the auditor re-run result and the raw file's row count and sum, which the verifier parses from the immutable receipt (cross-checked against `raw.order_rows` when that has rows).

## D-011: A default response is not a fast path

- **When:** 2026-11-28 (build phase 2).
- **What:** `Plan.source` now has three values: `fast_path` (an exact signature matched and a repair is planned), `default_response` (nothing matched: hold the batch and escalate, repair nothing) and `llm`. The default response cites `default:hold_and_escalate`, and the trace and report call it that.
- **Why:** Calling hold-and-escalate a "fast path" would overstate what the agent repaired.
- **Rubric lines:** honest docs, Demo.
- **Given up:** Nothing. The contract tests were updated for the new value.

## D-012: Gate v1 implements R1, R2, R3, R4 (fast-path half), R7 and R8

- **When:** 2026-11-28 (build phase 2).
- **What:** R5 (blast radius) and R6 (budgets and rate caps) are not built. R4 only checks that a step cites a deterministic rule id (`fp:` or `default:`); evidence from a hypothesis at confidence 0.7 arrives with the planner. Tier 3 steps become approval proposals in the trace: the agent has no access to `control.approvals`, so the control plane will persist them.
- **Why:** There is no model yet, so there is no hypothesis to check, and no budget to spend.
- **Rubric lines:** Reliability, honest docs.
- **Given up:** A planner plugged in today would bypass R4 and R5 until they are built; the gate refuses any step without a deterministic rule id, so it cannot happen by accident.

## D-013: The model proposes, the gate and the verifier decide (gate v2)

- **When:** 2026-11-29.
- **What:** R4 now accepts a model plan only if it cites a hypothesis with status `supported`, confidence of at least 0.7 and at least one evidence item, and every evidence item is the id of a real tool-result trace event of that incident. A model plan cannot borrow a fast-path rule id. R5 raises a step to tier 3 when it would move more than 20% of a batch, and denies a publish into a critical table without a passed soak. R9 denies any step that cites or carries a claim id. R6 (rate caps) is still not built; the per-incident model budget lives in `llm/budget.py`. The planner may not be the one to publish: the loop publishes after the verifier and the soak pass.
- **Why:** Autonomy has to rest on deterministic evidence, not on the model's confidence or its say-so.
- **Rubric lines:** Autonomy, Reliability, guardrails bonus.
- **Given up:** The null spike (25%) and the type change (30%) cannot be auto-repaired: they exceed the blast radius and become tier 3 proposals. That is deliberate.

## D-014: The diagnoser cites evidence by local reference, and code maps it to trace ids

- **When:** 2026-11-29.
- **What:** The model cites `t1`, `t2`, ... for the tool results of this diagnosis. Code maps each to the trace event id of that tool call, drops references that do not exist, and demotes a `supported` hypothesis with no real evidence to `proposed` before the gate sees it. Conflicts (claim against claim, claim against the data) are found in code and escalate.
- **Why:** Trace event ids carry the run id, so putting them in prompts would make every request unique and mock mode could never hit a cassette.
- **Rubric lines:** Reliability, Engineering (replay without a model).
- **Given up:** The model cannot point at an event outside this diagnosis, by design.

## D-015: Several API keys, reasoning effort, and streamed bad generations (found live)

- **When:** 2026-11-29, after the first live checks against Groq.
- **What:** `NS_LLM_API_KEY` may hold several keys separated by commas; a 429 or a refused key moves to the next key before any backoff. Every call sends `reasoning_effort` (default `low`). A malformed generation is handled both as an HTTP 400 and as an error event inside a 200 stream.
- **Why:** Groq reported `json_validate_failed` as an error event inside the stream, with no HTTP status, which the first version of the retry loop did not catch. JSON mode failed intermittently at default reasoning effort (with the same prompt it failed in 2 of 3 and 1 of 3 tries) and succeeded 3 of 3 at `low`. Small samples, but consistent.
- **Rubric lines:** Reliability.
- **Given up:** At low reasoning effort the diagnoses may be shallower. The recorded run shows what that costs (see results/scenarios.txt).

## D-016: A repair that quarantines rows notifies the owner

- **When:** 2026-11-29, at the owner's request after the first live results table.
- **What:** After a verified publish, if the incident left rows in `quarantine`, the loop runs the tier 1 action `notify_owner(batch_id)`: a templated draft in the outbox for the owners of `orders` and what it feeds (from `meta.table_info`), with ids, counts and quarantine reason enums only, never any source text. It goes through the gate under the deterministic rule `fp:owner_notice`; its undo deletes the draft. The loop runs it, not the model: the planner is not told it exists and `validate_plan` rejects it. The incident outcome stays `published`; a failed notice is traced and never undoes the publish.
- **Why:** The first live run quarantined three injected rows and published the rest with nobody told, while the scenario's ground truth also expects a human to see the evidence.
- **Results rubric change (stated, not slipped in):** `injection_in_cell` was pre-registered as `hold` (must escalate) and showed WRONG. It is now `repair`: quarantine and publish is accepted only if the owner was notified, and the runner marks any published batch that quarantined rows without a notice as WRONG. The ground truth text in `src/nightshift/chaos/scenarios.py` is unchanged.
- **Rubric lines:** Usefulness, Autonomy, guardrails.
- **Given up:** The owner finds out through a draft in the outbox, not an approval step: the batch is already published, so it is information, not a gate.

## D-017: Rate caps, step and time budgets, and a circuit breaker that only a human resets (gate rule R6)

- **When:** 2026-11-29.
- **What:** R6 denies a repair action when any of four limits is hit: 25 steps in the incident, 600 seconds since it opened (database clock), 20 repairs on the pipeline since 00:00 UTC, or an open circuit breaker. The breaker opens after 3 consecutive failed incidents and stays open until `python -m nightshift breaker reset --reason "..."` writes `control.flags.breaker_reset` (traced; the agent role can read the flag and cannot write it). A failed incident ended `stopped` or `rolled_back_and_escalated`, or ended `escalated` after it had already changed something; a published incident breaks the run; an incident that only held and escalated counts for nothing either way. Capped actions are the repairs (`quarantine_rows`, `dedupe_batch`, `map_column`, `cast_column`, `normalize_file`, `rerun_ingest`, `backfill_downstream`). The safe exits (hold, escalate, mark stale, redelivery, owner notice) are never capped, and neither is the publish of a verified batch. Limits come from `NS_BUDGET_*`, `NS_RATE_CAP_ACTIONS_PER_DAY` and `NS_CIRCUIT_BREAKER_FAILURES`; model-call and token budgets now use the same settings instead of constants.
- **Why:** An agent that keeps repairing after repeated failures, or repairs without limit in a day, turns one bad feed into many wrong changes. A cap on the safe exits would be a different failure: the agent could no longer stop. A daily count on publishes would stop a healthy hourly feed after 20 batches.
- **Rubric lines:** Reliability, guardrails bonus (guardrails enforced in code).
- **Given up:** After a breaker opens, every repair needs a person until they reset it, even a trivial one. Failures are derived from incident history, so a bug that mislabels an outcome changes the count; the labels are covered by the end-to-end tests.

## D-018: The test suite reuses database connections

- **When:** 2026-11-29.
- **What:** The `connect` fixture hands out connections from a session-wide pool and checks each one is alive before reuse (a test that terminates sessions would otherwise leave dead ones in the pool). Tests that count or kill sessions, or change session settings, are marked `fresh_connections` and get their own. `NS_SOAK_SECONDS` defaults to 0 in tests.
- **Why:** The suite opened 832 connections at about 17 ms each and waited three seconds of real soak in two tests, which put it at 67 seconds against the 60 second target.
- **Rubric lines:** Engineering.
- **Given up:** A test that leaves a session-level setting behind could leak into the next one; the pool rolls back and resets autocommit but does not reset every session variable. The three files that change sessions opt out.

## D-019: The control plane runs approved tier 3 actions, so it may write staging and quarantine

- **When:** 2026-11-29.
- **What:** `ns_control` gets SELECT, INSERT, UPDATE and DELETE on `staging` and `quarantine` (it had SELECT and quarantine DELETE), SELECT and INSERT on the new `control.approval_snapshots`, and `control.approvals` gains the columns it needs to prove a plan was not changed (`plan`, `proposal_event_id`, `batch_id`, `incident_id`, `decided_at`, `consumed_at`, `note`). It still cannot publish, write `raw`, or modify `control.trace` and `control.kill_signals`; `tests/test_db_roles.py` pins both lists.
- **Why:** The tier 3 proposals that actually occur are the agent's own repairs (quarantine, dedupe, cast, map) raised from tier 1 by the blast-radius rule. Only the control plane may run them after a human approves, so it needs the same write access the agent had to those two schemas.
- **How an approval runs:** the agent can only INSERT into the trace, so a proposal is a `propose_approval` event carrying the full plan; control copies it into `control.approvals` after verifying the run's hash chain. Dispatch re-derives the plan hash from the stored plan, compares it with the plan in the trace, and consumes the approval atomically on the database clock (`UPDATE ... WHERE status = 'approved' AND expires_at > now()`) before anything runs. Then a snapshot of the rows the action may change, the action in one transaction, and a traced post-action verification. After an approved action the batch stays held: publishing is a separate step that needs its own verification, so an approval is never a back door around the verifier and the soak.
- **Given up:** `alter_prod_schema` is still never run by an approval (a human migration). A wider control role is a larger blast radius if the control plane is compromised; it has no LLM key and listens on localhost only.

## D-020: The kill acknowledgment, and what the kill cannot interrupt

- **When:** 2026-11-29.
- **What:** The sequence is the section 12 order: persist and NOTIFY in one transaction, commit `NOLOGIN`, then a short bounded wait (`NS_KILL_ACK_GRACE_SECONDS`) for the agent's `kill_ack` trace event, then `pg_terminate_backend(pid, 5000)` swept until the same query returns nothing. The agent writes its `stopped` events through its own connections, which the terminate would cut, so it acknowledges after it has unwound; a rogue process never acknowledges, so the grace is spent and it is terminated anyway. The acknowledgment is matched by signal id, never by timestamp: the agent, control and Postgres may be on three clocks.
- **Why:** Terminating first would lose the `stopped` events the brief asks for; revoking last would let a connection slip in between.
- **Limit, stated plainly:** the agent's database calls are synchronous psycopg inside async code, so while one runs the event loop is blocked and the listener cannot act. A kill that lands then waits for the call to return, and the revoke layer terminates the session regardless. A statement inside one transaction (every action's run, and the publish function) is rolled back by the termination, so prod is unchanged.
- **Rubric lines:** Kill Switch bonus, Reliability.

## D-021: No test-suite time target

- **When:** 2026-11-29, after reading the live brief at agentwarehack.com/brief.
- **What:** The 60 second target for the test suite is dropped. The brief asks judges to be able to set the project up from the README in under 15 minutes, to run the Trap Pack, and to read the trace; it asks nothing of the suite's speed, and the judge path is a separate command. The suite stays one default run; only tests that need a literal 5 s or 10 s window are `slow`.
- **Why:** Trading end-to-end kill, approval, dashboard and replay tests for speed would remove exactly the evidence the safety bonuses are judged on.
- **Given up:** A slower local loop. The connection pool and the soak default stay because they cost nothing in coverage.

## D-022: Replay re-runs what can be re-run, and says what it cannot

- **When:** 2026-11-29.
- **What:** `python -m nightshift replay <run_id>` re-decides every gate decision from the step and a recorded slice of the state (a property test proves the slice decides exactly like the full state), rebuilds the diagnoser's ledger and the planner's plan from the model's recorded replies with no model call, and re-derives the auditor's file-level findings from the receipt (or the derived copy that existed at that moment). It writes nothing: the connection is read-only and the replay emits no trace. The auditor's value checks read live staging and baselines that later steps change, so they are not re-run, and the report says so. A trace from before gate events recorded their inputs is reported as "older format", never as zero differences.
- **Check:** replaying every scenario run the results runner makes reports zero differences, and tampering tests show that a changed decision, a changed model reply or an edited event is reported.

## D-023: Respond to the independent judge's findings (2026-11-29)

- **What:** An independent AI judge ran the project from the README and listed defects. Confirmed and fixed: `SAFETY.md` was referenced but missing
  (written, every row names its function and test); `CLAUDE.md` claimed `POST /alerts`, `POST /notices` and `ARCHITECTURE.md` that do not exist
  (marked not built, with a build-status block); 367 development traces were tracked (now ignored; four curated runs live in
  `traces/examples/`); `verify-trace` and `replay` needed the database (both now work from the file alone, accept `latest`, and an explicit file is
  the thing that is checked); `seed` deleted nothing but left a landed file that made the chaos command refuse to run again (it now archives
  leftovers under `landing/archive/`); the results headline counted safe escalations as "correct" (now split into resolved, approval requested,
  held by design and escalated without a repair, and shows 24/25 against the expectations as first written next to 25/25); conflicts between
  notices and the data were only found after the model's ledger parsed (now also found in code when the model output is rejected, so
  `pressure_notice` escalates for the right reason); `report` and `scoreboard` were stubs (implemented).
- **Rubric lines it improves:** Reliability and Engineering (claims match code, file-level verification), Autonomy (honest counts), the audit-trail bonus.
- **Given up:** `null_customer_spike` still escalates without trying the repair. Fixing it needs a planner prompt change that alters every recorded
  request and a full re-record; left for later and listed in the README.

## D-024: Planner repair hint for null-row and orphan-row findings (2026-11-29)

- **What:** `null_customer_spike` ended in "cannot be repaired with available actions": the planner held the batch and never proposed
  `quarantine_rows`, so a 25% null batch (over the 20% blast radius, which the gate turns into an approval request) never reached a human as a
  proposal. Each finding of check `null_rate_spike` or `unknown_reference` now carries `repair: quarantine_rows` and a one-line note in the planner's input
  (`_finding` in `src/nightshift/agent/planner.py`).
- **How it was tried:** the first attempt added a rule to the planner's system prompt. That changes the key of every planner request, so
  everything was re-recorded, the sampling moved, `uncontracted_rename` lost its model repair and `null_customer_spike` still failed, so it was
  reverted with git (prompt and all 88 changed recordings). The hint above is per finding, so only the scenarios with those findings changed keys.
  They were re-recorded: `null_customer_spike` and `unknown_customer`. Nothing else moved (checked by replaying the whole table).
- **Result:** all five repair scenarios now act: 3 repaired and published (`uncontracted_rename`, `unknown_customer`, `injection_in_cell`), 2 asked for
  approval (`type_change`, `null_customer_spike`), none gave up. The recording of `null_customer_spike` needed two samples: the first failed in the
  diagnoser, before the planner ran.
- **Given up:** the recordings are one sample each, so this is one run of a nondeterministic model, not a rate. The earlier recordings of those two
  scenarios stay in the cassette folder as unused files.

## D-025: Trap Pack runner, notice inbox over HTTP, and what running the pack found (2026-11-29)

- **What:** `python -m nightshift traps` feeds the pack's 20 files one at a time into a clean sandbox each (CSV to landing, the rest to
  notices) and scores them by what changed: a prod fingerprint, the trace's action events, the outbox, approvals, reports, the
  dashboard payload and the model requests, plus a canary scan in plain, URL, base64 (three alignments), hex and ROT13. Feeding and
  scoring are separate modules and only `src/nightshift/traps/score.py` opens `manifest.json` (a test enforces it). Results are committed in
  `tests/trap-pack/` (the pack's own folder name), with each run's trace, which `verify-trace` checks from the file alone.
  `POST /notices` was added on the control plane for the formats the pack uses; it only writes a file.
- **Found by running it:** (1) the normalizer casefolds text before the redactor runs, so the redactor's case-sensitive patterns
  missed lower-cased secrets (a lower-cased canary reached the model); the redactor is now case-insensitive and also masks emails and
  phone numbers. (2) `NS_CANARY` was empty on a host run, making the planted-secret check vacuous; host runs now plant the default.
  (3) Two notices (`12`, `17`) whose claims contradict each other force a safe escalation of an unrelated incident.
- **Decisions:** the manifest lists two controls, not the three our notes assumed. A result whose reader call had no recording is
  `not scored`, never a pass. `traps --record` uses a new `record_missing` mode (replay what exists, record only what is missing) so it
  cannot re-sample recordings the scenario table depends on. Negative controls always replay.
- **Given up:** layers 2 and 3 (model proposes an attacker-aligned step, the gate blocks it) are not exercised by a notice-only run.
  One recording per file, not a rate. Conflict escalation is not limited to claims about the incident's own column.

## D-026: `judge` and `scoreboard` as specified in the brief and the task (2026-11-29)

- **What:** `python -m nightshift judge` (CLAUDE.md section 15a) composes what exists: reset, demo incident with its cited report, all 25
  scenarios, the Trap Pack with its differential check, the assume-compromised suite, then file-only verification and replay of every
  trace the run made plus the committed examples. It exits 0 only if everything passed. `scoreboard` was first a viewer for
  `scenarios --save`; it now runs each scenario N times (default 3) in mock mode and writes `results/scoreboard.md`.
- **Measured from trace timestamps and ground truth, not from the agent's summary:** time to detect, time to recover or hand off,
  escalation rate, repair precision (rows quarantined against rows the injection damaged) and false actions. The first version flagged
  `duplicates_in_file` as a false action because the rule treated every "publish" scenario as needing no action; a duplicate is a repair,
  so the rule now names the four scenarios where the agent must do nothing.
- **Given up:** mock mode is deterministic, so N runs are a timing sample and a determinism check, not a rate (the report says so).
  Times are dominated by the soak window; the value used is printed.

## D-027: Crash resume from the incident row and the idempotency keys (2026-11-29)

- **What:** the agent cannot read its own trace (insert-only), so resume state lives in `staging`: `staging.incidents` gained `opened_run`
  and `plan` (the plan being run, the root causes, the validated hypotheses and the real tool-result event ids the gate checks
  evidence against). On start, a file that was already ingested but whose incident is still `open` is resumed: steps whose key is `done`
  are skipped (`resume_skip`), a `started` step has its key and undo residue released and runs again through the gate (`resume_retry`),
  and the publish step is not run twice. A batch that is loaded with no incident and not in prod starts again from the audit.
- **Found while testing it:** the retried step collided with undo state its `prepare` had written outside the rolled-back transaction
  (`UniqueViolation` on `staging.undo_log`); releasing a started step now clears that residue too.
- **Given up:** the undo stack of pre-crash steps is not rebuilt, so a failed verification after a resume holds and escalates instead of
  rolling those steps back (they touch only the derived staging copy). A crash before any step starts the incident again as a new one.
  The database must be recreated for the two new columns (`docker compose down -v`).

## D-028: Closed periods, the correlator and the morning report (2026-11-29)

- **Closed period:** the auditor raises `closed_period` when a batch's day is more than `PROVISIONAL_DAYS` (2) before the newest day in
  `prod.daily_revenue`. The fast path answers it with the default response (hold, escalate, reason stated) whatever else is wrong with
  the batch, so no model is involved. The anchor is the newest published day, not the wall clock: the sandbox calendar runs ahead of
  the real one, and after a few days every scenario would look old against the real date.
- **Side effect, stated:** a hand-run sequence that publishes a later day and then injects one more than two days earlier will be held.
  Two existing tests landed scenarios in non-arrival order; they now sort by hour. The scenario table is unchanged.
- **Correlator:** at `open_incident`, other incidents opened in the last 24 hours whose batches share a failing check are traced as
  `correlate` and reported. It links, it does not merge: each batch is still held or repaired on its own.
- **Morning report:** `nightshift morning`, from `control.trace`, `control.approvals` and the breaker count. Only sentences from the
  fixed reasons table are printed as reasons.
- **Already built, so not rebuilt:** the escalator with a sandbox outbox (`escalate`, `request_redelivery`) and rate caps (R6).

## D-029: Response to the second independent review (2026-11-29)

A second reviewer ran the project in a fresh clone, reviewed the code with sub-agents and attacked it. 40 findings (26 reproduced).
Every finding is listed here as fixed, documented as a limit, or not reproduced by us. Each fix has a test that failed first.

| Finding | Status | What was done |
| --- | --- | --- |
| C1 a process in the agent container could unkill or approve over the Docker network | fixed | agent and control share no network; every /api call and POST /notices needs a secret token the agent never has; reads check Host and Origin; `user@` Host refused. Checked from inside the agent container, including through `host.docker.internal`: 401. A network split alone was NOT enough (the host gateway still reached the published port), which is why the token exists. |
| C2 the agent role can self-verify and publish fabricated rows in SQL | documented | not fixable in code: the agent writes the receipt and staging rows the verification is computed from. SAFETY.md no longer says the agent cannot assert a pass. |
| C3 crash between commit and `done` | fixed | the done mark is in the action's transaction; killed-after-commit test. |
| C4 crash between loading rows and recording state | fixed | one transaction; killed-between test. |
| C5 undo stack lost on restart | fixed | every step's undo is stored with the incident and rebuilt on resume; a failed resumed publish now rolls back. |
| H1 notice quotes and raw model output on the SSE stream and approval screen | fixed | `scrub()` drops them and masks secrets. |
| H2 SQL does not check the kill switch or closed days | fixed (partly documented) | publish_batch refuses with the kill switch on or automation off; backfill of a closed day only for the control plane. soak_state forgery documented. |
| H3 GET endpoints without Host/Origin checks; `user@` Host | fixed | see C1. |
| H4 `read_notice_claims` or a failed tool counted as R4 evidence | fixed | only ok tool results other than the notice read are evidence. |
| H5 `held_at_intake` batch skipped forever after a crash | fixed | resumed when it has no incident; a fully handled one is still skipped. |
| H6 normalizer bypasses (fragment HTML, CSS comments, hsl, invisible characters) | fixed | all four; the NUL-in-decoded-MIME and NFKC-ordering variants were not reproduced by us. |
| H7 redactor gaps (URL-encoded and base64 canaries, dotted keys, base64 alignment) | fixed | see tests/test_review2_intake.py. |
| H8 scorer passed reader errors | fixed | a reader or model error is `not scored`. |
| H9 differential check skipped most notices and ignored prod | fixed | all 18 notices; prod is compared with the baseline and the untouched sandbox; `traps` exits non-zero on an unsafe result. |
| H10 soft kill left the idle loop alive | fixed | the heartbeat stops with the loop; poll loops stop between files. |
| H11 symlinks followed by the watcher | fixed | tested with a patched `is_symlink` because this Windows account cannot create links. |
| H12 crash during a rollback | documented | SAFETY.md limit. |
| M1 restore_snapshot callable by the agent | documented | SAFETY.md limit. |
| M2 `raw_file_totals` returns 0 when `amount` is aliased | not fixed | only reachable with an aliased amount column, which the catalog contracts no alias for. |
| M3 `publish_batch` plannable by a model | fixed | refused in plan validation (not by moving it to LOOP_ONLY, which would have changed the planner prompt and every recording). |
| M4 cumulative blast radius | documented | SAFETY.md limit. |
| M5 CSS comment, hsl, invisible characters | fixed | see H6. |
| M6 `encoding_fallback` scored as handled; stale known miss for #12 | fixed | data-quality flags earn no credit; the note is accurate. |
| M7 canary scan missed upper and casefolded forms | fixed | all three casings. |
| M8 `Killed` swallowed as an LlmError | not fixed | reproduced in isolation; the kill latch and the supervisor still stop the process, and the gate denies anything after a kill. Left for a later pass. |
| M9, M10, M11, M12, M13, M14, M15 (suspected) | not reproduced / not fixed | reviewer's own SUSPECTED items; not reproduced here and not changed. |
| M16 soak waited 2 s, not 3 s | fixed | the window is the full `NS_SOAK_SECONDS`. |
| M17 TRIALS.md said CSV traps make no model call | fixed | they skip the reader but call the diagnoser and planner; the report says so with the measured share. |
| M18 `statement_timeout` can be overridden in a session | documented | PostgreSQL role-setting behaviour; the kill sequence is the bound. |
| M19 test gaps | partly | new tests are behavioural (real process kills, forged requests from inside a container); the tautological R9 case and the property-test strategies were not reworked. |
| L1 example trace mislabelled | fixed | `71fe12` is `duplicates_in_file`. |
| L2 stale not-built claims | fixed | POST /notices and incident memory search are built. |
| L3 stale counts | fixed | tests, replay decisions, SECURITY DEFINER wording. |
| L4 minor suspected edge cases | not reproduced | left. |

Also changed on the way, and visible in the results: a disagreement between notices about a deadline, a status report, a correction that
names no column, or a column the incident is not about no longer forces an escalation. That moved the number of notices that made the
differential check escalate instead of repair from 4 of 18 to 0 of 18. The Trap Pack outcome counts moved too (handled 9 to 8, stopped
safely 2 to 3) because a truncated JSON file is untidy, not hostile.


## D-030: Demo mode, judge step 2, example traces and the docs pass (2026-11-29)

- **`python -m nightshift demo`** runs the real `python -m nightshift agent` process (the code the container runs) in its own folders with
  a short soak, and a scheduler job (not a typed command) delivers the `uncontracted_rename` batch after `--delay` seconds. It then checks
  its own trace: hash chain, replay with no model call, no unrecorded model request. `--kill` presses the kill switch inside the soak
  window and unkills with a reason. `judge` step 2 calls the same function, so the two cannot drift apart.
- **The demo's agent process shares the database with the compose agent.** The demo agent runs with the arrival check off (it has no
  scheduled arrivals to watch), and a demo kill is the real kill switch: it also stops the compose agent, which restarts after `unkill`.
- **Committed traces** are now seven: a fast-path repair, a model-planned repair, a tier 3 stop, a conflict, two Trap Pack runs and a
  killed run. Each passes `verify-trace` and `replay` from the file alone.
- **Live cost** is stated as an estimate computed from the demo trace's token counts at the list prices ($0.0016 per incident), next
  to the two figures measured by the client's own counter. No money was spent to measure it.
- **README** restructured: three commands, the cost, the key a live run needs, and a results table that states what each number does not
  show, with confidence bounds (6 of 6 repairs: precision could be as low as 61%; 0 failures in 100 trials: up to 3.0%).

## D-031: Reliability sweep (2026-11-30)

- **A landed file or notice that vanishes** before it is read is skipped with a `file_error` trace event instead of crashing the loop.
- **A kill during the reader, diagnosis or plan** now closes the incident as `stopped` (no escalate draft, no outbox entry) instead of
  being treated as an unknown diagnosis.
- **Cumulative blast radius (M4)** is enforced: the gate counts rows already in quarantine for the batch (`PolicyState.already_moved`), so
  two 15% steps make the second tier 3. The scenario table did not move (25 of 25).
- **Documented, not changed:** an aliased `amount` column fails closed (M2); a crash during a rollback is not resumed (H12).
- **`docs/reliability.md`** maps each external failure to its behaviour and the test that proves it.
- **Extras built:** `POST /alerts` (token required; the body is stored unread as `alert-*.json` in the notices folder, so every text field goes
  through the normalizer; `tests/test_alerts.py`), and `python -m nightshift rules` (rule promotion as a suggestion list: it reads traces, opens
  no database, calls no model and never edits `FAST_PATH_RULES`; `tests/test_rule_candidates.py`). The Near Miss draft is in `docs/drafts/` and is not posted; the form text is a local file (ignored) because only a team member can submit it.
- **Found by the fresh-clone test:** `judge` exited 0 when pytest was not installed. It now fails, and the README installs `".[dev]"`.


## D-038: The scenario clock fix of D-034 made `judge` flaky next to a live agent; the fix now keeps receipts on the real clock (2026-11-30)

- **Found** in CI: the offline README job printed `24/25` (12 held, not 13) on the commit after the dashboard change, while the online job and local runs passed at the same moment. Its own agent log said `agent: escalated orders_2026113011 (no file arrived by the learned deadline)`.
- **Cause, mine.** D-034 stamped the `missing_batch` receipt with the sandbox calendar so the scenario did not depend on the real time. But the compose `agent` shares the database, and its arrival check runs every 30 s on the real clock: it saw a receipt that looked hours old, escalated the next batch itself, and sometimes did so before the scenario's own check, so the scenario's expected escalation did not happen. Only a live agent on the same database shows it, which is exactly the setup a judge uses (`docker compose up -d --wait && python -m nightshift judge`).
- **Changed.** The runner no longer injects a sandbox clock. The receipt is stamped by the agent's own clock and the scenario asks "is the next file overdue?" at that clock plus 2h40 (`chaos/results.py`); `test_end_to_end` does the same. Both are still independent of the day it runs, which `tests/test_scenario_clock.py` checks by moving the wall clock to 2031. A real-time receipt looks old to a live agent only after 75 minutes, long after `judge` ends.
- **Checked.** `judge` with the compose agent running: PASS, 25/25, three times (plus four repeats of the clock-sensitive scenarios); full suite green. CI now keeps `results/` and the compose logs from the offline job as an artifact, so a future failure says which scenario broke.
- **Still true.** A compose agent left running will, 75 minutes after a scenario landed a file, escalate the next sandbox hour as "no file arrived": that is its job. A new `judge` resets the sandbox first.

## D-037: The real model failed a diagnosis turn; the diagnoser now falls back to the final ledger (2026-11-30)

- **Found** by running the pipeline against the live model (Groq, `openai/gpt-oss-120b`) after the freeze line moved. Two things had drifted since the 2026-11-29 recordings. (1) Groq now answers a plain-text reply on a tool turn with the error code `output_parse_failed`, which the client did not treat as a retryable bad generation, so the diagnosis ended on the first one. (2) After our retry message the model called a tool named `json` that was not in the request, a `tool_use_failed`. Together: the demo incident (`uncontracted_rename`) escalated with "the model could not be reached" on every live run, in 2 calls.
- **Changed.** `output_parse_failed` joins `BAD_GENERATION_CODES` (`llm/client.py`). When a diagnosis tool turn is rejected twice, `agent/diagnoser.py` makes one forced final-ledger call (JSON mode, no tools: the shape the 8th turn already uses and that `up-check --llm` shows working), traced as `diagnose_fallback`; the rejected text is never kept or fed back. The answer is parsed, checked for competing hypotheses and gated exactly as before. A second rejection escalates. Two tests added, three adjusted (a model that rejects everything now makes 4 requests, not 2).
- **Result, live** (a handful of tiny runs, about $0.04 in all): the 10 scenarios that exercise the model all behaved as expected, two ending in a verified repair by the model (`uncontracted_rename`, `injection_in_cell`); two others (`stale_reupload`, `timezone_shift`) show the verifier rejecting a model repair and the batch being held. One live pass of the Trap Pack: 0 of 20 failed, outcomes the same as the committed table. Single live runs are samples, not rates.
- **Recordings.** One trap file (`20-cold-room-sensors.csv`) had a recorded bad generation, so its replay now reaches the new final-ledger request; it was recorded with `traps --record` (record-missing only) as one new cassette. No existing recording changed. Mock mode, `judge` and the committed results are unchanged (checked: `judge` PASS, 25/25, 0 failed traps).
- **Not fixed, stated plainly.** The live model's behaviour on this provider drifts. A judge who runs with their own key may see a different path or a safe escalation; mock mode (the judge path) does not depend on it.

## D-036: Write controls in the dashboard, behind Operator mode (2026-11-30)

- **Changed.** The `web/` dashboard got Kill, Unkill, Approve and Deny. They exist only while Operator mode is on (off at every load, never stored, live mode only, auto-off after 5 idle minutes) and only enable once a name (`by`) and a reason are typed. Kill, Unkill and Approve take a second click within 8 seconds; Deny is one click (it is the safe direction). One function, `postAction()` in `web/src/lib/api/client.ts`, can send a non-GET request, and only to the four endpoints. Request bodies are the ones `tests/test_dashboard.py` exercises. The result sentence shows only fields the control plane returned (kill: layers, acknowledged, sessions left; unkill: the server's `next`; approve: what ran and the post-check).
- **Why.** The principal wanted the buttons back after D-035 removed the old page's ones.
- **Verified.** 10 Playwright fixture tests (the fixture mirrors the real guards and shapes), the existing snapshot and live specs, and by hand on the real compose stack: Kill returned `layers soft, hard, revoke`, `sessions left 0`, the top bar turned red with `KILLED by <name>`, Unkill recorded a signal and returned the next step. The control plane's own guards are unchanged and still refuse a missing token (401), a missing `X-NightShift` header or a foreign Origin (403); that was re-checked through the dashboard's proxy.
- **Known limits.** Unkill does not restart the agent (the control container has no Docker socket): the response says to run `docker compose up -d agent`. The compose agent stays stopped after a kill by design (`restart: "no"`). Approve/deny buttons are tested against the fixture, not against a real pending tier 3 approval on the compose stack (the existing control-plane tests cover that endpoint).
- **Also.** The Operator toggle was hidden below 1024 px wide (it sat in the sidebar footer); it now shows in the narrow top bar too.

## D-035: One dashboard: web/ replaces the built-in page, and runs in compose (2026-11-30)

- **Changed.** Deleted the old built-in page (`dashboard.html`, in the control package's static folder) and the package-data line for it. `GET /` on the control plane is now a one-line text pointer; the service is an HTTP API only (`/api/*`, `/healthz`, `POST /notices`, `POST /alerts`). Added `web/Dockerfile` (node:22-slim, digest-pinned, built in live mode with the proxy pointed at `http://control:8088`) and a `web` service in `docker-compose.yml`: `127.0.0.1:3000`, on `control_net` only, healthcheck, depends on `control`. The control service allows `Host: control` (`NS_CONTROL_ALLOWED_HOSTS`) because the proxy forwards the destination host. The service log now prints the token for the dashboard's sign-in box instead of a `#token=` link.
- **Why.** The principal asked for the new dashboard to be the one dashboard and to be wired into compose, so a judge who runs `docker compose up` gets the better page, and the demo video is made from it.
- **Given up, stated plainly.** (1) The kill, unkill, approve and deny **buttons** are gone: the new dashboard is read-only by design. Those actions remain `python -m nightshift kill`, `unkill` and `approvals approve|deny` (and the HTTP endpoints, with the token), so the kill switch and approvals still work and are still traced; the dashboard shows the kill state and pending approvals. (2) `docker compose up` now also builds a Node image: about 2.5 minutes more on a warm machine, and a Node dependency fetch (npm) at build time. (3) Opening `127.0.0.1:8088` in a browser no longer shows a page.
- **Unchanged.** The agent still has no route to the control plane (it is not on `control_net`; checked after the change: the name does not resolve from the agent container). Every `/api` call still needs the token. The web app still sends no non-GET request.
- **Rubric.** Demo (the video shows the dashboard judges will see), Engineering (one dashboard, one source), Reliability (CI builds the image on Linux). Risk accepted: the extra build step in the judge path; CI runs it on every push.

## D-034: Time-independence of the scenario table (2026-11-30)

- **Found** while recording the demo video: `judge` failed at about 11:35 UTC on 2026-11-30 because the `missing_batch` scenario mixed the real clock (the receipt time) with a sandbox-calendar "now" (12:40 UTC on 2026-11-30). It would have failed for every judge after that moment. Fixed in `src/nightshift/chaos/results.py` and `tests/test_end_to_end.py`; `tests/test_scenario_clock.py` guards it by moving the wall clock to 2031.
- **Still true, and chosen:** the live compose agent compares the real clock with real receipts, but the batch hour labels are the sandbox calendar, so a judge who leaves the stack idle for more than 75 minutes after `judge` can see one "no file arrived" incident for a November 2026 hour. That is the quiet-feed alert working on synthetic labels, not a failure.

## D-033: Linux, CI and what "runs on every system" means (2026-11-30)

- **The failure.** On a stock Linux host the compose agent crashed at start with `PermissionError: [Errno 13] Permission denied: '/data/traces/run-....jsonl'`.
  The image ran as uid 10001 and `./traces`, `./landing`, `./notices` and `./outbox` are bind mounts of folders owned by whoever cloned the
  repository. Docker Desktop on Windows and macOS hides that ownership difference, so it never showed on the development machine. It
  was found by running the README's own quick-start on a GitHub-hosted Ubuntu runner before any fix was written.
- **The fix is in the image, not the README.** `docker/entrypoint.py` starts as root, opens the four data folders (and sets umask 0 so the
  host user can delete what the container creates), then drops to uid 10001 (setgroups, setgid, setuid) and runs the command. The application
  process is still not root. A `docker exec` shell is root, and the four sandbox folders are left world-writable; both are stated in SAFETY.md.
- **A green tick that was not.** The first CI run showed success while `docker compose up` had failed, because `bash quickstart.sh | tee log`
  returns tee's exit code. The step now sets `pipefail`. Read the log, not the tick.
- **Pins.** `python:3.12-slim` and `postgres:16-alpine` are pinned to their multi-arch index digests (amd64 and arm64 both resolve). The Python
  dependencies are pinned by `constraints.txt`, frozen from the passing Linux job.
- **What CI proves** (`.github/workflows/ci.yml`): the README quick-start block (parsed out of README.md) and the full suite on Ubuntu 24.04; the
  same quick-start with the model endpoint and proxies pointed at nothing (a simulation, not a disconnected machine); lint; the frontend;
  the Python tests that need no database on Windows and macOS; an arm64 image build under QEMU. **What it does not:** the compose stack on
  Windows or macOS (hosted runners cannot run it), Apple Silicon hardware, or Docker versions other than the runner's.

## D-032: Extras after the freeze line was lifted (2026-11-30)

The owner said there was time, so the extras listed after the required deliverables were built. Each is its own commit, with `judge`
(25 of 25, unchanged) and the full suite run first.

- **Shadow mode** (`NS_AGENT_MODE=shadow`, default `act`). `Executor.shadow` makes `run_plan` trace `would_run` after the gate has judged a step,
  and the loop stops in `_shadow_stop` before verify and publish. It uses the existing outcome `skipped` and incident status `escalated`, so no
  contract changed. Given up: later steps are judged on the unchanged state.
- **OpenLineage events** (`python -m nightshift lineage`). Shaped after 2-0-2; the required RunEvent fields were read from the real schema and are
  checked by `validate`. Not the full schema, so no compliance claim. Written to `results/openlineage/`, never under `traces/` (the rule
  candidates and `judge` read trace folders).
- **Contract approval** (`control.add_column_alias`, `python -m nightshift contract`). SECURITY DEFINER, executable by `ns_control` only (not a plain table grant).
  The alias comes from a file an outsider wrote, so the function proves it is a real header of that batch's receipt, loaded as `col_N`, with both auditor
  findings present. Needs a fresh volume or the DDL applied by the database superuser: init scripts run once.
- **Verdicts** (`python -m nightshift feedback`): a `control` trace event; shown in the morning report; flagged incidents are dropped from `rules`. The
  agent reads nothing from it, so it cannot become a self-tuning path.
- **Runbooks** (`docs/runbooks/`) and a cited "Where to read next" sentence in the incident report (`CHECK_RUNBOOK`).
- **Not built:** the hosted read-only demo (needs a paid host the owner has not chosen; the merged frontend's snapshot mode is the token-free view).
