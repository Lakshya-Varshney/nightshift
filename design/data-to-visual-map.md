# Data to visual map

Every real field maps to one encoding. Field names and availability come from `docs/frontend/00-audit.md` sections 4, 5 and 8 (audited from code; the stack was not running, so shapes are not yet observed live; Phase 4 must confirm against a real response). Where the audit marks a field **Missing**, the fallback below is the only allowed behaviour: omit it or label it. Never fake, estimate or hard-code.

**Shapes below were confirmed against a real capture on 2026-11-29 (`docs/frontend/00-audit.md` section 10); that section wins over the audit's earlier code-read tables.**

Legend: **Src** = what the `SourceChip` shows. `evt` = trace event `id`; `hash8` = first 8 of `hash` (saved traces only).

## 1. Snapshot fields (`GET /api/state`, SSE `snapshot`)

| Field | Encoding | Component | Src |
| --- | --- | --- | --- |
| `now` | Mono UTC clock in the band; used to compute ages | `AgentStateBand` | none |
| `mode` (`mock` / `live` / `none`) | Chip: `MOCK $0`, `LIVE`, or `NO MODEL` for `none` | `AgentStateBand`, `CostMeter` | none |
| `agent.state` | Word + glyph: `WORKING` (`--agent` dot), `IDLE` (`--ok` dot), `OFFLINE` (`--text-2`, `--hold` if an incident is open), `KILLED` (`--deny`, band fill) | `AgentStateBand` | none |
| `agent.sessions` | Mono integer | band | none |
| `agent.last_event_age_s` | `last event N s ago` as plain text, no colour, no threshold (an idle agent legitimately has a large age). Stale is decided by SSE state only | band | none |
| `agent.run_id` | Mono, whole or clamped (not a hash), links to the run in the trace view | band, `IncidentCard` | none |
| `kill.killed` / `.flag` / `.by` / `.reason` | `KILLED` state, `by` and `reason` as InertText | `KillPanel`, band | none (flag has no event id) |
| `incident.id` / `.run_id` / `.batch` | Mono ids | `IncidentCard` | none |
| `incident.open` | Word chip `OPEN` / `CLOSED` | `IncidentCard` | none |
| `incident.opened_at` | `TimeStamp` | `IncidentCard` | none |
| `incident.phase` | Word chip (as received) | `IncidentCard` | none |
| `incident.tool_calls` | Mono integer | `IncidentCard` | none |
| `incident.last_step.{tool, saw, decided, outcome}` | Three-line ledger, `outcome` as `StateChip` (outcome mode) | `IncidentCard` | `no source in API` (the snapshot carries no event id and no `ts` for the step; no fuzzy matching) |
| `ledger.hypotheses[].{id, failure_class, status, confidence}` | Row: mono id, class, status chip, confidence number + thin bar | `HypothesisLedger` | `no source in API` (snapshot has no event id) |
| `ledger.hypotheses[].evidence_for/_against` | `for N / against N` counts only | `HypothesisLedger` | same; link to `diagnosis` trace event if loaded |
| `ledger.conflicts[]` | InertText under `conflict` | `HypothesisLedger` | none |
| `ledger.unknown` | `unknown: escalates` chip (hold) when true | `HypothesisLedger` | none |
| `ledger.demoted[]` | List under `demoted`, InertText | `HypothesisLedger` | none |
| `gate[].{ts, incident_id, action, allowed, tier, outcome, rule_ids[], reason}` | Gate row (identity 2.2). Word per section 4 derivation; `outcome` (`ok` or `denied`) shown as received. **`rule_ids` means different things:** on an allowed row it is every rule evaluated, all passed (`R1 R2 R3 R9 R4 R7 R5 R6 R8`, evaluation order), so show one collapsed `R1-R9 checked` control that expands to the ids; on a denied row it is only the rules that failed, so show each as a failure chip | `GateLedger` | `RuleChip` per `rule_ids[]`; `evt` only on exact equality of `ts` + `incident_id` + `action` with a loaded `evaluate` trace event, else `no source in API` |
| `cost.{calls, tokens_in, tokens_out}` | Mono integers, tween | `CostMeter` | none |
| `cost.usd` | Number. Display `cost.label` as received (the API supplies it: `$0, mock mode (recorded responses, nothing billed)` or `$0.0000 so far`), plus `MOCK` word when `cost.mock`; live: mono dollars + `estimated` | `CostMeter`, band | none |
| `cost.mock`, `cost.label` | Chip, label text | `CostMeter` | none |
| `cost.replayed_calls`, `.live_calls` | Two mono counts | `CostMeter` | none |
| `cost.per_incident[]` `{incident_id, calls, tokens_in, tokens_out, usd}`, `cost.lifetime` `{calls, usd, tokens_in, tokens_out, mock}` | Small table, mono columns | `CostMeter` | none |
| `budgets.{steps, model_calls, tokens, seconds, repairs_today}` | `Meter` (`used / max`) | `BudgetPanel` | none |
| `budgets.breaker.{failures, limit, open}` | Cell `failures / limit`, `OPEN` / `CLOSED` word | `BudgetPanel` | none |
| `approvals.pending[]`, `.recent[]` | `ApprovalCard` list; pending first with `--hold-bg` tint; recent with final status word, no fill | `ApprovalCard` | `plan_hash` as `HashText` (8); `post_check_event_id` as `evt`; `evidence[]` = event summaries `{id, actor, tool, saw, decided, outcome, result}`; `id` is a real event id (`<run_id>:<seq>`) shown as `SourceChip`; `saw`/`decided` as InertText; `result` is a cut string, shown mono with the truncation tag |
| approval `status` | Word chip: pending (hold), approved (ok), denied (deny), expired (neutral, `expired: denied`); other values rendered as received in neutral | `ApprovalCard` | none |
| approval `expires_at` | Remaining time computed from `now` and `expires_at` | `ApprovalCard` | none |
| approval `why_it_needs_approval`, `note`, `args`, `plan_steps[]` `{step_id, action, args, cites[]}` | InertText; `plan_steps` as numbered list, `cites` as hypothesis ids | `ApprovalCard` | none |
| `scoreboard.<outcome>`, `.incidents` | Word + count rows | `ScoreboardStrip` | none |

## 2. Trace event fields (SSE `trace`)

| Field | Encoding | Src |
| --- | --- | --- |
| `id` | Mono, in `SourceChip` and node header | is the source |
| `seq` | Mono, left of the node, defines order | `evt` |
| `run_id`, `incident_id` | Group and filter keys; mono | none |
| `ts` | `TimeStamp` UTC | none |
| `actor` | Mono word; the model actor gets the `--agent` rule | none |
| `tool` | Mono | none |
| `outcome` (`ok`, `denied`, `error`, `skipped`, `stopped`) | `StateChip` with word and icon | none |
| `rule_ids[]` | `RuleChip`s | the rule ids |
| `tokens{}`, `latency_ms` | Mono, small, right-aligned | none |
| `saw`, `decided` | InertText, clamped | none |
| `args`, `result` | Objects when complete (render as formatted JSON); a **string ending in `...` (703 chars) when truncated** (render raw mono + `TruncationTag`) | none |

## 3. Fields marked Missing or Blocked in the audit

| Wanted | Audit status | Honest fallback (the only allowed behaviour) |
| --- | --- | --- |
| `hash` and `prev_hash` on live events | Missing live (`dashboard_data.py:68-73`); Available from saved `traces/examples/*.jsonl` | Live rail has no hashes and carries `hashes not exposed by the live API`. Hash UI only on saved or user-supplied `.jsonl`, labelled `saved trace` |
| Server-side verification result | Missing (CLI only) | Client-side verify with the label `checked in your browser; authoritative check is python -m nightshift verify-trace`. Never a "verified" badge without that label. Not offered on live data |
| DB copy vs file copy agreement | Missing | Not shown. One reference line: `database and file copies are compared by verify-trace (CLI)` |
| Incident list or history | Missing as endpoint; Derivable from `open_incident` / `close_incident` trace events (last 60 replayed on connect) and `scoreboard` | List built only from loaded events, headed `from recent events (last 60), not full history`. No pagination, no totals beyond `scoreboard.incidents` |
| Agent runs and steps | Derivable from stream, grouped by `run_id` | Grouping labelled `recent events only` |
| Hypothesis evidence text and ids | Not in snapshot (counts only) | Counts, `evidence counts only`; detail only from a loaded `diagnosis` trace event, truncated and tagged |
| Policy rule text (R1 to R9) | Missing from API | `RuleChip` shows the id from data. A static glossary (copy from `CLAUDE.md` section 9, tagged `reference text`) may appear on focus. An id outside R1 to R9 renders as received with `no glossary entry` |
| Replay result | Missing as data (CLI) | Not shown live. A saved CLI output may be shown as a file in `/report` labelled `saved output, <date>`; otherwise show `replay: run python -m nightshift replay <run_id>` as reference text |
| Run journal and crash resume | Missing (DB only) | Omit. A resumed run is only visible in its trace events; do not draw a journal view |
| Correlator groups / `correlated_incident_ids` | Not in snapshot | Omit the visual. Show only if a loaded trace event actually carries the ids; then list them as mono ids with `evt` source |
| Closed-period protection | Derivable (quarantine reason `closed_period` / tier 3 in `gate` and `trace`) | No dedicated visual. It appears as a normal gate row with its reason text; do not add a "closed period" widget |
| Notice inbox status | Write only (`POST /notices`) | No inbox list. After a submit show only the response `stored_as` and `note` as text, if the notice form is built at all |
| Kill sweep detail | On the POST response only | Shown after a press only. Before any press: `no kill sent from this page` |
| Morning report, scoreboard, scenario and Trap Pack results | Derivable (static files) | `StaticReportView`, labelled with the file path and `saved output, <date>`. Not live, no refresh button |
| Auth token | Manual (`#token=` or paste) | Token field in `sessionStorage` only; never shown back in full, never in snapshots or URLs of saved links |
| CORS for the dev origin | Blocked | Handled by the frontend proxy (Phase 4 spike); no UI element |
| Cost for unknown price | `cost.usd` is estimated from env prices | Always say `estimated`; in mock, `MOCK $0` |
| Live `evaluate` for items older than the last 12 | Only last 12 in `gate` | Label `last 12 decisions`; deeper history only from loaded trace events |

## 4. Derived values the UI is allowed to compute

Only these. Each is shown with its method, and each is pure arithmetic on received fields.

1. Gate word. `allowed: true` gives `ALLOWED`. `allowed: false` gives `NEEDS APPROVAL` **only if** `approvals.pending` or `approvals.recent` holds an entry with the same `incident_id` and `action`; otherwise `DENIED`. The received `outcome` word is shown beside it either way. A gate row links to an approval only through that same exact match. Checked on a real capture: `outcome` is only `ok` or `denied`, so it does not carry the tier 3 answer; the approval match is needed. Verified: the tier 3 gate row and its approval share `incident_id` and `action`, and the gate row's `ts` equals the `ts` of the approval's `evidence[0]` event.
2. Meter percentage from `used / max` (and the 80% and 100% thresholds in `identity.md`).
3. Remaining time to `expires_at` from `now`.
4. Event age from `now` and `ts`.
5. Chain check, per node on saved traces: (a) stored `prev_hash` equals the previous node's stored `hash`; (b) `sha256(prev_hash + canonical_json(event without hash))` equals the stored `hash` (must reproduce `contracts.py:272-287` and `canonical.py` exactly, and be checked against all 99 example events before it is trusted). "Chain broken at seq N" names the first node that fails (a) or (b), at its own seq.
6. Counts of events loaded (`N events loaded`), labelled as loaded, not as totals.

Anything else (trend, rate, forecast, health score, "risk") is not computed and not drawn.
