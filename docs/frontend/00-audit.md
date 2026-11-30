# Frontend audit (read-only)

Audited 2026-11-29 on branch `frontend-v2` (base `492828f`). Nothing was changed except `CLAUDE.md` (frontend rules) and `.claude/agents/*`.
Everything below cites `path:line` from the repo as it is now.

## 1. Repo map

| Area | Where | What it is |
| --- | --- | --- |
| Agent core | `src/nightshift/agent/` (`policy.py` gate, `executor.py`, `verifier.py`, `diagnoser.py`, `planner.py`, `fastpath.py`, `limits.py`, `loop.py`, `kill.py`) | Runs as role `ns_agent`, container `agent`. No HTTP server |
| Control plane | `src/nightshift/control/` (`app.py`, `dashboard_data.py`, `approvals.py`, `killswitch.py`, `trace.py`, `replay.py`, `notice_inbox.py`) | FastAPI, role `ns_control`, container `control`, port 8088 |
| **Existing frontend** | the old built-in `dashboard.html` (removed in D-035) (365 lines) | One vanilla-JS page, SSE, no build step. Served by `GET /` (`app.py:102`). Covered by `tests/test_dashboard.py` |
| Database | `db/init/01..08_*.sql` | Schemas `raw staging quarantine prod meta control` |
| Evidence | `traces/examples/*.jsonl` (4 real runs, 99 events), `results/morning_report.md`, `results/scoreboard.md`, `results/scenarios.txt`, `tests/trap-pack/` | Static real outputs, usable as snapshots |
| Infra | `docker-compose.yml`, `Dockerfile` | Services `db` (5433), `agent`, `control` (127.0.0.1:8088) |
| Tests | `tests/` (about 50 files) | Need Postgres |

No `web/` or `frontend/` folder exists. The only frontend is `dashboard.html`, which lives under `src/` and is part of the backend package and its tests. **Plan: leave it untouched and build the new app in `web/`** (see Open questions).

## 2. How to run it

From `README.md` (top section): `pip install -e .`, `docker compose up -d --wait`, `python -m nightshift seed`, `python -m nightshift judge` (about 2.5 min, $0, mock mode). Dashboard: `http://127.0.0.1:8088/#token=...`. The control service prints the token link once in its log (`app.py:252`); `NS_CONTROL_TOKEN` pins it (`app.py:70`).

**Not run in this audit.** The Docker daemon is not running on this machine (`docker version` failed: no `dockerDesktopLinuxEngine` pipe), so the stack, the tests and the live endpoints were not exercised. Every shape below is read from code, not observed from a live response. Node 24.21.0, npm 11.19.0 and Python 3.14.0 are installed; the repo asks for Python 3.12 or newer.

## 3. Existing HTTP / SSE endpoints (all in `src/nightshift/control/app.py`)

No WebSocket exists. No other service exposes HTTP (the agent has no server).

| Method + path | Line | Auth | Returns |
| --- | --- | --- | --- |
| `GET /` | 102 | none | `dashboard.html` |
| `GET /healthz` | 106 | none | `{ok, role, version}` or 503 `{ok:false, error}` |
| `GET /api/state` | 116 | token + host | One snapshot (shape in section 4) |
| `GET /api/events` | 122 | token + host (`?token=` allowed) | SSE. Events `snapshot` (about every 1 s, and on new events), `trace` (one trace event), `end`. Query: `max_seconds`, `snapshot_every`, `poll` |
| `POST /notices?ext=` | 164 | token + `X-NightShift: 1` + local Origin | 202 `{ok, stored_as, note}`; 4xx `{ok:false, error}` (`notice_inbox.NoticeRefused`) |
| `POST /api/kill` | 180 | same | body `{reason?, by?}` returns `{ok, layers[], phases, acknowledged, terminated, sessions_left}`; 500 if not ok |
| `POST /api/unkill` | 193 | same | body `{reason (required), by?, restart?}` returns `{ok, signal_id, agent_restarted, next}`; 422 if no reason |
| `POST /api/approvals/{id}/approve` | 234 | same | `{ok, status, decided_by, ran, result, snapshot_rows, post_check_ok, post_check_event_id, batch_stays_held}`; 409 `{ok:false, code, error}` |
| `POST /api/approvals/{id}/deny` | 238 | same | `{ok, status, decided_by}`; 409 on refusal |

Auth (`app.py:14-21, 73-100`): a secret token in header `X-NightShift-Token` (or `?token=` for SSE); every POST also needs `X-NightShift: 1`; Host must be `localhost`/`127.0.0.1`/`::1` with no `@`; Origin, if sent, must be a local hostname (the port is not checked). Extra hosts via `NS_CONTROL_ALLOWED_HOSTS`.

**No CORS middleware is configured**, and there is no `OPTIONS` handler. A browser page on another origin (for example `localhost:3000`) cannot call `localhost:8088` directly with the custom headers (the preflight is not answered). **The frontend must reach the API through a same-origin proxy** (a Next.js rewrite or route handler). Whether the forwarded `Host` and `Origin` pass `check_host` must be tested in Phase 4 against a running stack. This is the largest integration risk.

## 4. Real data available through those endpoints

`GET /api/state` and the `snapshot` SSE event return `dashboard_data.snapshot` (`dashboard_data.py:306-335`):

| Key | Shape (from code) | Source |
| --- | --- | --- |
| `now`, `mode` (`mock` / `live` / `none`) | strings | `:327-328` |
| `agent` | `{state: KILLED/OFFLINE/WORKING/IDLE, sessions, last_event_age_s, run_id}` | `:243-261` |
| `kill` | `{killed, flag, by, reason}` | `:330` |
| `incident` | newest incident only: `{id, run_id, batch, open, opened_at, phase, last_step{tool,saw,decided,outcome}, tool_calls}` | `:173-204` |
| `ledger` | `{hypotheses[{id, failure_class, status, confidence, evidence_for (count), evidence_against (count)}], conflicts[], unknown, demoted[]}` | `:207-227` |
| `gate` | last 12 `evaluate` events: `{ts, incident_id, action, allowed, tier, outcome, rule_ids[], reason}` | `:230-240` |
| `cost` | `{calls, tokens_in, tokens_out, usd, mock, replayed_calls, live_calls, label, per_incident[], lifetime{}}` | `:133-170` |
| `budgets` | `{steps, model_calls, tokens, seconds, repairs_today}` each `{used,max}`, and `breaker{failures,limit,open}` | `:264-284` |
| `approvals` | `{pending[], recent[]}`; each from `approvals.describe` (`approvals.py:412`): `{id, status, action, args, step_id, plan_hash, incident_id, batch_id, plan_source, plan_steps[], requested_at, expires_at, decided_by, decided_at, post_check_event_id, note, why_it_needs_approval, evidence[]}` | `:318-324` |
| `scoreboard` | `{<outcome>: count, incidents: total}` | `:299-303` |

Trace event stream (`trace` SSE event, `dashboard_data.py:50-73`): `{id, run_id, incident_id, seq, ts, actor, saw, decided, tool, outcome, rule_ids[], tokens{}, latency_ms, args, result}`. `args` and `result` are truncated to 700 characters and scrubbed (untrusted keys `response, quotes, bad_generation, request` removed, secrets and canary masked: `:83-101`). **`prev_hash` and `hash` are not included**, so the stream cannot show the chain.

## 5. Data availability matrix

| Wanted by the UI | Status | Where it comes from, or why it is missing |
| --- | --- | --- |
| Current incident, phase, last step | **Available** | `snapshot.incident` (newest only) |
| List or history of incidents | **Derivable** (partial) | `trace` events with `tool=open_incident` / `close_incident` seen on the stream (last 60 are replayed on connect: `RECENT_EVENTS`, `dashboard_data.py:40`), plus `scoreboard` counts. No incident-list endpoint. Fuller history only from saved files |
| Agent runs and steps | **Derivable** | `trace` stream events grouped by `run_id` and `incident_id`. Only recent events are served live |
| Hypothesis ledger | **Available** (counts only) | `snapshot.ledger`. The evidence text and ids are not in the snapshot; they are in `diagnosis` trace events (truncated to 700 chars) |
| Policy-gate decisions | **Available** | `snapshot.gate` (allowed, tier, rule ids, reason) and `trace` events with `tool=evaluate` |
| Policy rules text (R1 to R9) | **Missing from API** | Documented in `CLAUDE.md` section 9 and `agent/policy.py`; no endpoint. The UI may show rule ids only, or a labelled static glossary (copy, not data) |
| Human approvals (pending, history, evidence, who/when) | **Available** | `snapshot.approvals`; `POST .../approve` and `.../deny` |
| Kill switch state | **Available** | `snapshot.kill`, `snapshot.agent.state`; `POST /api/kill`, `/api/unkill` (three layers: `killswitch.py`) |
| Kill sweep detail (`phases`, `terminated`, `sessions_left`) | **Available** on the POST response only | `app.py:187-190` |
| Cost, tokens, mock vs live | **Available** | `snapshot.cost` |
| Budgets and circuit breaker | **Available** | `snapshot.budgets` |
| Hash-chained trace (events with `prev_hash` / `hash`) | **Missing live; Available from saved files** | Live API omits the hashes. `traces/examples/*.jsonl` carry `hash`, `prev_hash`, `seq`, full events (checked: first line of `run-...3df13c.jsonl`) |
| Verifying the chain in the UI | **Derivable** (client-side, saved traces only) | Rule: `hash = sha256(prev_hash + canonical_json(event without hash))` (`contracts.py:272-287`, `canonical.py:1-14`). A browser implementation must reproduce the canonical encoder exactly (sorted keys, ASCII-only, number normalisation, `...Z` microsecond timestamps). Must be checked against all 99 example events before it is trusted. Authoritative checker stays `python -m nightshift verify-trace` |
| DB copy vs file copy agreement | **Missing** | Needs the CLI (`trace.py:286`, `verify-trace`) |
| Replay result | **Missing as data** | `python -m nightshift replay <run>` is CLI only (`control/replay.py`). Output could be saved as text and shown as a labelled file |
| Run journal and crash resume | **Missing** | Journal lives in `control.journal` (DB). Not exposed. Only visible indirectly in trace events of a resumed run |
| Morning report | **Derivable** (static) | `results/morning_report.md` (real output, 2026-11-29). No endpoint; generated by `python -m nightshift morning` |
| Closed-day protection | **Derivable** | Appears as quarantine reason `closed_period` / tier 3 in `gate` and `trace` events. No dedicated endpoint |
| Correlator output | **Derivable** (weak) | `correlated_incident_ids` exists on the `Incident` contract (`contracts.py`) but the snapshot does not return it. Only via trace events if they carry it. Needs confirmation from a live run |
| Pending notice inbox status | **Available** (write only) | `POST /notices` returns the stored name; there is no read endpoint |
| Scoreboard / scenario results | **Derivable** (static) | `results/scoreboard.md`, `results/scenarios.txt` |
| Trap Pack results | **Derivable** (static) | `tests/trap-pack/RESULTS.md`, `results.json` (not opened in this audit; confirm in Phase 4) |
| Auth token for the UI | **Available** with a manual step | Printed in `docker compose logs control`; the page reads it from `#token=` and keeps it in `sessionStorage` (`dashboard.html:258-264`) |

## 6. Existing dashboard

`dashboard.html` already shows agent state, incident and step, tool-call stream, ledger, gate decisions, cost meter, budgets, approvals (approve/deny), scoreboard and the kill button. It is deliberately dependency-free and is part of the safety claims (`SAFETY.md`, `test_dashboard.py`). The new frontend must not replace it silently: it stays served at `GET /` as the fallback, unchanged.

## 7. Risks

1. **CORS / Host / Origin** (section 3): needs a same-origin proxy; untested against the running service.
2. **The token** is a per-start secret. Snapshot mode must never contain a real token; live mode needs the user to paste it once (kept in `sessionStorage` like the current page).
3. **Redaction in the stream**: the stream already strips quotes and masks secrets (`dashboard_data.py:83-101`). The UI must render all text with `textContent`-equivalent (React escaping; no `dangerouslySetInnerHTML`), because trace text can originate from hostile notices.
4. **Truncation**: `args` and `result` are cut at 700 characters; the UI must show the truncation and never present a cut JSON as complete.
5. **Snapshots must be real**: they have to be captured copies of real responses (`/api/state`, `/api/events`) or the saved trace files. Any hand-written snapshot would break the "no hard-coded data" rule.
6. **Timing**: the stream is mostly quiet after a run; a demo needs a way to replay recorded events at speed (client-side, from a saved capture).
7. **Windows**: file watching and psycopg notes in `CLAUDE.md` section 3 rule 9 apply to the backend only; the frontend must use forward slashes in configs and `cmd /c` for `npx` MCP servers.
8. **Docker was not running** during this audit; nothing live was verified.

## 8. Blocked (needs backend data that does not exist; do NOT add it)

| Wanted | Why blocked | Frontend-only workaround |
| --- | --- | --- |
| Live trace events with `hash` and `prev_hash` | `event_json` omits them (`dashboard_data.py:68-73`) | Show the chain from saved `traces/examples/*.jsonl` and from user-supplied `.jsonl` files |
| Server-side trace verification result | No endpoint; CLI only | Client-side verification with a labelled "checked in your browser; authoritative check is `verify-trace`" |
| Incident list / history endpoint | Not exposed | Build the list from the stream backlog and saved captures |
| Replay and journal state | CLI / DB only | Show saved CLI output as a static file, labelled |
| Policy rule definitions | No endpoint | Show rule ids from data; add a plainly labelled static glossary taken from `CLAUDE.md` section 9 |
| Correlator groups | Not in the snapshot | Omit the visual unless a live capture shows the ids in trace events |
| CORS for a separate dev origin | No middleware | Same-origin proxy in `web/` |

## 9. Open questions for the human

1. May the old `dashboard.html` stay exactly as it is as the fallback at `GET /`? (Recommended: yes.)
2. Start the stack (`docker compose up -d --wait`, `seed`, `judge`) so Phase 4 can capture real `/api/state` and `/api/events` snapshots? Starting Docker changes local state, so it was not done here.
3. Is it acceptable to commit captured snapshots under `web/public/snapshots/` (they contain only ids, counts and masked text, but must be re-checked for the token and canary before commit)?
4. Should the UI be allowed to press kill and approve (state-changing) in live mode, or be read-only by default with the controls behind an explicit switch? (Recommended: read-only by default, because the control plane's own guard assumes a person at the keyboard.)

## 10. Observed shapes (live capture, 2026-11-29)

Captured from the running stack (`docker compose up -d --wait`, `seed`, then `python -m nightshift chaos null_customer_spike`, which the agent handled in mock mode and escalated with a tier 3 approval request). Scanned and saved as `web/snapshots/{state,events,manifest}-{empty,incident,live}.json` (gitignored; `scripts/capture-snapshots.mjs`). Sections 4 and 5 above were read from code; where this section differs, **this section is right**. Proxy and auth results: `02-spike-result.md`.

### Confirmed as read from code
All snapshot keys and trace event keys in section 4 exist as listed: snapshot `now, mode, agent, kill, incident, ledger, gate, cost, budgets, approvals, scoreboard`; trace `id, run_id, incident_id, seq, ts, actor, saw, decided, tool, outcome, rule_ids, tokens, latency_ms, args, result`. The trace stream carries no `hash` or `prev_hash` (checked across 33 events).

### Previously unknown, now observed

| Field | Real shape |
| --- | --- |
| `approvals.pending[].evidence[]` | Array of **trace event summaries**: `{id, actor, tool, saw, decided, outcome, result}`. `id` is a real event id (`<run_id>:<seq>`, for example `run-...-abda9e:21`). `result` is a **string** (JSON text, cut at 700 characters plus `...`). First item observed is the gate's `evaluate` event; second is the diagnoser's `diagnosis` event. |
| `approvals.*[].plan_steps[]` | `{step_id, action, args{}, cites[]}` (no `expected_effect`, no `idempotency_key`). `cites` holds hypothesis ids such as `h1`. |
| other approval fields | `id` like `apr_<planhash12>_s1_<run6>n<seq>`; `status: "pending"`; `plan_hash` is a full 64-hex sha256; `plan_source: "llm"`; `expires_at` is `requested_at` plus 1 hour; `why_it_needs_approval: "denied by R5,R8"`; `note: ""`; `decided_by`, `decided_at`, `post_check_event_id` are `null` while pending |
| `cost.per_incident[]` | `{incident_id, calls, tokens_in, tokens_out, usd}` |
| `cost.lifetime` | `{calls, usd, tokens_in, tokens_out, mock}` (no `replayed_calls`, no `label`) |
| `cost.label` | Provided by the API: `"$0.0000 so far"` (before any model call, `mock: false`) and `"$0, mock mode (recorded responses, nothing billed)"` (after). `usd` is a number. |
| `gate[]` | Newest first. `outcome` is the trace outcome word: `ok` or `denied` (so a tier 3 denial has `outcome: "denied"`, `allowed: false`, `tier: 3`, `reason: "tier 3: an approval bound to the plan hash is required"`). `reason` is `""` on allowed rows. |
| `gate[].rule_ids` | **Not what the design assumed.** On an allowed row it lists **every rule the gate evaluated, all passed**, in evaluation order: `R1, R2, R3, R9, R4, R7, R5, R6, R8`. On a denied row it lists **only the rules that failed** (`R5, R8`). So rule chips on allowed rows mean "checked", on denied rows "failed". |
| `ledger.hypotheses[]` | `{id, failure_class, status, confidence, evidence_for, evidence_against}` as documented; counts are integers. Observed: `h1 nulls_bad_ranges supported 0.92 (1 for, 0 against)`, `h2 duplicates proposed 0.15 (0, 1)`. `conflicts` and `demoted` were `[]`: element shape still unobserved. |
| `incident` | After the incident closes it stays present with `open: false`, `phase: "closed"`, `last_step` = `write_report`. Before any incident it is `null`. |
| `mode` | `"none"` before the first model call, `"mock"` after in mock mode. `"live"` unobserved. |
| `scoreboard` | `{escalated: 1, incidents: 1}`: keys are outcome words plus `incidents`. |
| `agent` | `{state: "IDLE", sessions: 3, last_event_age_s, run_id}`. `run_id` is the **latest run** (the agent's), not the seed run. |
| trace `tokens` | `{input, output, cost_micro_usd}` on model calls; `{}` otherwise |
| trace `args` / `result` | **Objects when complete; a string when truncated.** A truncated value is the JSON text cut at 700 characters with `...` appended (703 characters). 31 of 33 events had objects; the 2 string results were `evaluate` and `propose_approval`. `args` was an object in all 33. |
| trace ids and `seq` | `id = "<run_id>:<seq>"`. `seq` restarts at 0 in each run, so it is contiguous within a run only. `incident_id` is `null` for `seed`, `ingest` and similar events. |
| trace outcomes | `ok`, `skipped`, `denied` observed (not `error`, `stopped`) |
| SSE cadence | On connect: the backlog (`trace` events for the last runs) then `snapshot`s about every 1.2 s with `snapshot_every=1`; `end` after `max_seconds` |

### Correct assumptions that held
- A gate row and its approval join on exact `incident_id` + `action` (`quarantine_rows`, `inc_orders_2026113018`), and the gate row's `ts` equals the `ts` of the `evaluate` trace event that is `evidence[0]` of the approval (`2026-11-29T20:46:08.110158+00:00`). Exact matching is therefore possible.

### Still unobserved (no state change was made to get them)
- A **decided** approval (`approvals.recent` was `[]`), and the approve/deny response bodies.
- The kill and unkill POST responses (`phases`, `terminated`, `sessions_left`, `signal_id`).
- `mode: "live"`, trace outcomes `error` and `stopped`, `ledger.conflicts[]` and `ledger.demoted[]` elements, any `correlated_incident_ids`.
- Python tests were not run against the stack in this pass.

### Environment notes (not backend changes)
- `python -m nightshift` fails on Python 3.14 on the host (`ValueError: badly formed help string`). Use Python 3.12 (`py -3.12`), as the repo asks.
- The first `docker compose up --wait` failed once with a Docker Desktop layer-extraction error; the retry worked.

### Added after the live frontend ran (2026-11-30 UTC, about 2.3 hours after the capture)
- **Expired approval shape (observed):** the pending approval left `approvals.pending` and appeared in `approvals.recent` with `status: "expired"`, `decided_by: null`, `decided_at: null`, `note: "expired before it was used"`. `expires_at` was `requested_at` plus one hour, as predicted. The UI renders this as `EXPIRED` with `expired: denied`, and the gate row for it reads `APPROVAL EXPIRED`.
- **`agent.state` / `last_event_age_s`:** the same live API returned `agent.state: "WORKING"` with `last_event_age_s: 0.4` hours after the incident closed (it was `IDLE` at capture time). The cause was not investigated; the UI shows the value as received.
- **`budgets.seconds.used` (unexplained):** it was 49 in the capture and 8444 (max 600) in the live response later, while the incident stayed `closed`. The UI shows it as received (so the meter reads "at limit"). Whether the backend means "seconds since the incident opened" is unconfirmed; this looks like a backend quirk, recorded here, not changed.
