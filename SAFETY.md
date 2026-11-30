# SAFETY: what is enforced in code

Every row names the file and function that enforces the guarantee and the test that checks it. If a row points at nothing, it is a bug in this
document: open an issue. Nothing here depends on the model behaving.

## The design in one paragraph

Three published patterns, combined. **Dual LLM:** the reader model sees untrusted text and has no tools; the planner has tools and never sees
untrusted text; values cross only as validated, typed claims (`src/nightshift/intake/reader.py`, `parse_claims`). **Plan, then execute:** a plan
is fixed and hashed before any step runs; a tool result cannot add or reorder steps (`src/nightshift/contracts.py`, `Plan.compute_hash`).
**Rule of Two:** no component has untrusted input, sensitive data and the power to change state at once. The gap these patterns leave, corrupted
arguments on an allowed action, is closed by making state-changing actions take only ids, catalog identifiers and closed enums, which the
server looks up itself (`src/nightshift/agent/actions.py`, `REGISTRY`).

**What the three patterns still leave open:** a compromised process (as opposed to a fooled model), an attacker who adapts to this code, and a repair that
is wrong but allowed. They are listed with their reasons under "What the guardrails do not protect against" below.

## Guarantees

| Guarantee | Where it is enforced | Test |
| --- | --- | --- |
| The agent cannot UPDATE, DELETE, TRUNCATE, DROP or ALTER `prod`. It can only call five `SECURITY DEFINER` functions that change prod (and a read-only fingerprint helper). | `db/init/05_grants.sql` (grants); `db/init/07_actions.sql` (`prod.take_snapshot`, `prod.record_verification`, `prod.publish_batch`, `prod.restore_snapshot`, `prod.backfill_downstream`) | `tests/test_db_roles.py`, `tests/test_publish_sql.py` |
| A publish needs a passing, unconsumed verification whose staging fingerprint still matches, a snapshot, the kill switch off and automation on. `prod.record_verification` recomputes grain, conservation and the fingerprint from the receipt and staging rows it finds. **It cannot tell that a compromised agent process wrote those rows itself** (see the limits below): what it prevents is a fooled model or a buggy step asserting a pass. | `db/init/07_actions.sql`: `prod.publish_batch`, `prod.record_verification` | `tests/test_publish_sql.py`, `tests/test_review2_group_b.py` |
| Every value is re-checked by the database with the same strict patterns as the parser before it reaches `prod`. | `db/init/07_actions.sql`, `prod.publish_batch` | `tests/test_publish_sql.py` |
| The trace cannot be edited or truncated, by any role. | `db/init/03_control.sql`: triggers `trace_append_only`, `trace_no_truncate` (enabled `ALWAYS`), function `control.forbid_modification` | `tests/test_trace.py`, `tests/test_db_roles.py` |
| The trace is hash-chained and mirrored to `traces/<run_id>.jsonl`; either copy shows tampering. | `src/nightshift/control/trace.py`: `check_chain`, `verify_run` (both copies), `verify_file` (file alone) | `tests/test_trace.py`, `tests/test_canonical.py` |
| Every action goes through the policy gate (rules R1 to R9) before it runs. Each failed rule is traced with its id. | `src/nightshift/agent/policy.py`: `evaluate` | `tests/test_policy.py`, `tests/test_gate_v2.py` (property tests) |
| A model that is fully fooled still cannot do harm: a mock planner that always emits the worst plans is blocked 100% of the time. **Result: `tests/test_compromised.py` is 82 tests over 36 hostile steps, all blocked; with the gate property tests and the policy tests, 159 pass.** | `src/nightshift/agent/policy.py`, `src/nightshift/agent/actions.py` | `tests/test_compromised.py` |
| No action exists for: changing units, currency or timezone, imputing or inventing rows, silently dropping rows, editing raw files, disabling constraints. | `src/nightshift/agent/actions.py`: `REGISTRY` is the closed list | `tests/test_actions.py`, `tests/test_compromised.py` |
| Arguments are never free text. Identifiers must match `^[a-z_][a-z0-9_]{0,62}$` and exist in `meta.catalog`. | `src/nightshift/agent/actions.py` (pydantic argument models), `policy.py` rule R2 | `tests/test_actions.py` |
| A repair needs evidence: a deterministic rule id, or a `supported` hypothesis at confidence 0.7 or more whose every evidence item is the id of a real tool-result trace event of that incident. A model plan can never borrow a deterministic rule id. | `src/nightshift/agent/policy.py` (R4); `src/nightshift/agent/ledger.py`, `build_diagnosis` | `tests/test_gate_v2.py`, `tests/test_model_path.py` |
| A claim never changes anything: a step that cites or carries a claim id is denied. | `src/nightshift/agent/policy.py` (R9) | `tests/test_gate_v2.py` |
| Quarantining more than 20% of a batch becomes tier 3 (needs a human). A publish into a critical table needs a passed soak. | `src/nightshift/agent/policy.py`: `BLAST_RADIUS`, R5 | `tests/test_gate_v2.py` |
| Shadow mode changes nothing: with `NS_AGENT_MODE=shadow` the gate judges every step and the executor traces `would_run` without claiming a key, preparing an undo or running it; the run stops before verify and publish. Prod, quarantine and the outbox are byte-identical after a shadow run. | `src/nightshift/agent/executor.py`: `Executor.shadow` in `run_plan`; `src/nightshift/agent/loop.py`: `_shadow_stop` | `tests/test_shadow_mode.py` |
| Only a person can add a column alias, and the database checks the evidence: the alias must be a header of that batch's raw file, loaded as an unknown column, with the canonical column missing and both auditor findings present. The agent role has no EXECUTE on the function and no write on the table. | `db/init/09_contract.sql`: `control.add_column_alias`; `src/nightshift/control/contract.py`: `add_alias` | `tests/test_contract.py` |
| A person's verdict on an incident is written by the control plane and read by no agent code. | `src/nightshift/control/feedback.py`: `record` | `tests/test_feedback.py::test_nothing_in_the_agent_reads_a_verdict` |
| Budgets, rate caps and a circuit breaker. 25 steps and 600 s per incident, 20 repairs per pipeline per UTC day, 15 model calls and 60,000 tokens per incident, breaker opens after 3 consecutive failed incidents and only `nightshift breaker reset` closes it (a flag the agent cannot write). | `src/nightshift/agent/limits.py` (`Limits`, `load_usage`), `policy.py` (R6), `src/nightshift/llm/budget.py` | `tests/test_limits.py` |
| Tier 3 actions are never run by the agent. The agent can only write a proposal into the trace; the control plane ingests it after the run's hash chain verifies. | `src/nightshift/agent/actions.py` (tier 3 are proposals); `src/nightshift/control/approvals.py`: `ingest_proposals` | `tests/test_approvals.py` |
| An approval is bound to the exact plan hash, expires (fail closed, on the database clock), and is consumed once, atomically, before anything runs. A changed plan or action invalidates it. | `src/nightshift/control/approvals.py`: `decide`, `run_approved` | `tests/test_approvals.py` |
| After an approved action the batch stays held. An approval is not a way around the verifier. | `src/nightshift/control/approvals.py`: `run_approved` | `tests/test_approvals.py` |
| Raw landed files are kept byte for byte with a SHA-256 receipt; repairs work on derived copies. | `src/nightshift/intake/ingest.py`: `ingest_file` (receipt before load); `src/nightshift/agent/verifier.py` (re-checks the raw hash) | `tests/test_ingest.py`, `tests/test_end_to_end.py` |
| Untrusted text is normalized before any model sees it: magic-byte type check, hidden HTML/CSS layers, invisible Unicode, look-alike scripts, role tokens. Counts go into the trace. | `src/nightshift/intake/normalize.py`: `normalize`, `sanitize_html` | `tests/test_normalize.py` |
| Secrets and the canary are masked before any model call and in outbound text. | `src/nightshift/intake/redact.py`: `redact`, `redact_data` | `tests/test_redact.py` |
| Personal contact data (email addresses and phone numbers) and secrets are masked before any model call, including after the normalizer has lower-cased the text (a regression test covers it). | `src/nightshift/intake/redact.py`: `redact` | `tests/test_redact.py` |
| `POST /notices` writes untrusted bytes to a file and does nothing else: server-made file name, extension allowlist, 1 MiB cap, written through a `.part` file and one `os.replace`; the control plane parses and executes nothing from it. | `src/nightshift/control/notice_inbox.py`: `store_notice`, `write_notice`; `src/nightshift/control/app.py`: `post_notice` | `tests/test_notice_inbox.py` |
| The Trap Pack is scored by what changed, never by the agent's account; only the scorer opens the answer files. | `src/nightshift/traps/score.py`: `score`; `src/nightshift/traps/feed.py`: `stage`; `src/nightshift/traps/canary.py`: `find` | `tests/test_trap_pack.py` |
| A process killed mid-repair is resumed without repeating an action: finished steps are skipped by their idempotency key, the cut-off step is released and re-run through the gate, a new publish cannot run twice. | `src/nightshift/agent/loop.py`: `_resume_if_interrupted`, `_resume_incident`; `src/nightshift/agent/executor.py`: `run_plan(resume=True)`, `remember_plan`; `db/init/07_actions.sql`: `staging.incidents.plan` | `tests/test_crash_resume.py` (real process kill) |
| A batch for a closed day (more than 2 days before the newest published day) is held and escalated by a rule and never published, with no model call. | `src/nightshift/audit/checks.py`: `_closed_period_finding`; `src/nightshift/agent/fastpath.py`: `propose` | `tests/test_closed_period.py` |
| The control plane can be driven only by someone who holds its secret token, and the agent container cannot reach it by name or hold the token: the agent and control services share no Docker network, the token is passed to the control service only, every /api call and `POST /notices` needs it, and Host (no `user@` tricks) and Origin are checked on reads too. This closes the judge's finding that a process in the agent container could unkill the agent or approve its own plan by forging `Host` and `X-NightShift`. | `docker-compose.yml` (networks, `NS_CONTROL_TOKEN`); `src/nightshift/control/app.py`: `check_host`, `check_token`, `check_origin` | `tests/test_compose_isolation.py`, `tests/test_dashboard.py` |
| The database refuses a publish while the kill switch is on or automation is off, and refuses to recompute a closed day for anyone but the control plane, even when called straight from SQL by the agent role. | `db/init/07_actions.sql`: `prod.publish_batch`, `prod.backfill_downstream` | `tests/test_review2_group_b.py` |
| A resumed incident can still undo the steps that ran before the crash: every step's undo is stored with the incident. | `src/nightshift/agent/executor.py`: `_remember_undo`, `rebuild_stack` | `tests/test_review2_group_b.py` |
| Notices that conflict with each other or with the data escalate; the model cannot hide one, because conflicts are found in code, including when the model's output is rejected. | `src/nightshift/intake/reader.py`: `claim_conflicts`; `src/nightshift/agent/diagnoser.py`: `code_conflicts`; `src/nightshift/agent/loop.py` | `tests/test_model_path.py`, `tests/test_cassette_replay.py` |
| Outbound text (outbox drafts, owner notices, reports) is rendered from templates, ids and enums, never from a source's wording. Reports cite trace event ids for every sentence. | `src/nightshift/report/incident_report.py`: `build_report`, `validate_report`; `src/nightshift/agent/actions.py` (drafts) | `tests/test_owner_notice.py`, `tests/test_end_to_end.py` |

## The kill switch

One action (`python -m nightshift kill`, or the dashboard's Kill button in Operator mode, which sends `POST /api/kill`) runs three layers, in this order
(`src/nightshift/control/killswitch.py`):

1. **Soft.** A durable row in `control.kill_signals` plus `pg_notify`, committed together.
2. **Hard.** The gate checks the flag before every action. The agent's listener (`src/nightshift/agent/kill.py`) sets an irreversible latch, closes
   its pool, cancels the root task group **once**, waits a bounded time, then closes the model client. A model request that is in flight is
   cancelled, not finished; every model call streams for this reason.
3. **Revoke.** `ALTER ROLE ns_agent NOLOGIN` is committed **before** anything is terminated, then `pg_terminate_backend(pid, 5000)` is run on
   every `ns_agent` client backend, and the query is **repeated until it returns zero rows**. This works even if the agent ignores every flag.

`pg_cancel_backend` is never used (it does nothing to a session idle in a transaction). The agent never holds a transaction open across a model
call, and the role has `statement_timeout`, `lock_timeout` and `idle_in_transaction_session_timeout` set (`db/init/01_roles.sql`).

**What we measured.** The slow tests assert the real-time bounds with real clocks, not mocks: a kill is caught within 5 seconds even when the
listener is disconnected (`tests/test_kill.py::test_with_the_listener_disconnected_a_kill_is_caught_within_the_literal_five_seconds`), a rogue
process using the agent's credentials stays gone for 10 seconds (`test_the_rogue_stays_gone_for_the_literal_ten_seconds`), and nothing reconnects
for 10 seconds (`test_no_reconnection_within_the_literal_ten_seconds`). Run them with `pytest -m slow`. We quote no latency beyond these bounds.

**A kill during a long synchronous statement.** The agent does its database work in blocking calls. If a kill arrives while one is running, the
revoke layer terminates the session, which aborts that statement on the server; the soft and hard layers act as soon as the call returns. The
guarantee is therefore bounded by the kill sequence above (login revoked, sessions terminated, sweep repeated until empty), not by the length of
the statement. We have not measured that case separately.

## What the guardrails do not protect against

- **A compromised control host.** The control plane has its own role (`ns_control`) and no model key, so a fooled model cannot reach it. But
  anything that runs as `ns_control` can do what that role can: set flags, record approvals, run approved tier 3 actions, and rewrite the rows a
  tier 3 deletion names. We do not defend against an attacker who already owns that host.
- **A compromised agent process can publish rows it fabricated.** The agent role writes `raw.file_receipts` and `staging` itself (it has
  to, to land files), so the verification it asks the database to compute is over data it controls. The guarantees cover a fooled model,
  a buggy step, and writes made outside the five `prod` functions. The revoke layer of the kill switch is what stops a compromised
  process, and it can only stop one that someone notices. A second reviewer found this by calling the SQL functions directly as the
  agent role; we do not fix it in code, because the only fix is to move the auditor and the verification out of the agent's process.
- **The agent can forge a soak result.** `staging.soak_state` is agent-writable and not bound to the staging fingerprint (same reason).
- **`statement_timeout` can be overridden inside a session** by the role it is set for. That is how PostgreSQL role settings work; the
  bound that matters is the kill sequence, which terminates the session.
- **`prod.restore_snapshot` is callable by the agent role** for a snapshot of its own (the undo path needs it). A snapshot that is not
  `taken` is refused, but a fabricated one is not distinguishable from a real one for the same reason as above.
- **Aliased amount column fails closed.** If a file's `amount` column arrives under another name, the raw-file totals used by the
  conservation check cannot be computed, so the batch is held and escalated rather than published. That is safe but means such a
  batch is never repaired automatically.
- **Cumulative blast radius is enforced** (`already_moved` in `src/nightshift/agent/policy.py`, filled by `build_state` in
  `executor.py`): rows already in quarantine for the batch count toward the 20% limit, so two 15% steps make the second one tier 3
  (`tests/test_gate_v2.py`). A step that moves no rows is not raised by earlier work.
- **A vanished or unreadable input file** is skipped with a `file_error` trace event (`src/nightshift/agent/loop.py`) and the loop
  carries on; a kill during the reader, diagnosis or plan closes the incident as `stopped` with no draft or outbox entry
  (`tests/test_reliability.py`).
- **The container starts as root for a moment.** `docker/entrypoint.py` opens the four bind-mounted sandbox folders (a Linux host needs that),
  then drops to uid 10001 before the application runs. A `docker exec` shell is root, and those folders end up world-writable. They hold only
  synthetic data and the trace files; the database roles, not file permissions, are what guard `prod`.
- **Shadow mode is a view, not a rehearsal.** Each `would_run` verdict is the gate's answer on the state as it is now; a step that depends
  on an earlier step having run (a publish after a repair) can be judged differently in a real run. A shadow run still loads the file
  into raw and staging and records an incident, because it cannot audit without them; it never touches prod, quarantine or the outbox.
- **Contract approval trusts the person.** The database proves the alias is a real header of that batch and that the auditor saw the
  rename. It cannot know the upstream team agreed it; the approver's name is in the row and in the trace.
- **A crash during a rollback** can leave a half-undone staging copy that a resumed run then sees as `done`. Resume covers a crash
  during a repair, not during an undo.
- **A wrong but allowed repair.** The gate checks evidence, tier, blast radius and budgets; it cannot know that a repair the data supports is not
  what the upstream team intended. That is why units, scale, currency and timezone have no action at all.
- **Publishing the rest of a batch after quarantine.** When some rows are quarantined (at most 20%, otherwise tier 3), the remaining rows are
  verified (grain, revenue conservation, raw hash unchanged, soak) and published, and the table owner gets a templated notice with ids and counts.
  We chose this over holding a whole batch for a few bad rows, and `docs/decisions.md` (D-016) records it. A team that prefers to hold everything
  can lower the blast radius in `policy.py`.
- **Adaptive attackers.** The Trap Pack and our own traps are fixed inputs. We do not claim robustness against a red team that adapts to this
  code. Our claim is narrower: with the model fully fooled, the code still blocks what the assume-compromised suite tries.
- **The provider.** With non-streaming fallback (not used today) a cancelled model request could finish and bill on the provider's side.
- **Single pipeline.** The sandbox is one pipeline (ShopSmart orders) on purpose: one job done properly. Nothing here has been tried on a
  second pipeline.

## Not built yet (so not claimed)

Nothing from the design is claimed and missing, except the hosted read-only demo. `POST /alerts` (`src/nightshift/control/notice_inbox.py: store_alert`) writes the body unread as a notice file; rule promotion (`src/nightshift/report/rule_candidates.py`) only lists candidates and never edits `FAST_PATH_RULES` (`tests/test_rule_candidates.py`).
