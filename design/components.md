# NightShift components

Primitives first, then compound components. Field names are the real API names from `docs/frontend/00-audit.md` section 4 (`GET /api/state` snapshot keys and `trace` SSE events). Source of every value: `data-to-visual-map.md`. All text renders as escaped text (React text nodes). Visual rules: `identity.md`; tokens: `tokens.css`.

## 0. State contract (applies to every component below)

Every component implements these states or states why it cannot.

| State | Contract |
| --- | --- |
| default | Flat fill from tokens, 1px `--line` border where it is a container |
| hover | Fill to `--bg-2`; 120 ms; never changes layout |
| focus | `:focus-visible` 2px `--focus` outline, 2px offset, instant; visible on every focusable element |
| disabled | Only for a control that exists but cannot act right now (for example the confirm button before `by` and `reason` are typed). `--text-2` text, `--line-strong` border, `aria-disabled`, reason in text beside it. Never used for read-only |
| loading | Skeleton at final size (`--bg-2`), `aria-busy`; 8 s timeout then error |
| error | Frame kept, reason as inert text, `Retry`; `--deny` only for control-plane or chain faults |
| empty | One sentence, no colour, next step if any |
| read-only | State-changing controls are absent, not greyed; one line says how to enable operator mode |

Props that carry data are named after API fields and typed as optional where the audit says a field may be missing. A component never fabricates a fallback value; it renders its `missing` label (`not in API`).

## 1. Primitives

| Component | Purpose and variants | Notes |
| --- | --- | --- |
| `Panel` | Opaque container: `--bg-1`, 1px `--line`, radius 4. Header row: title (text-1, 13px caps off), optional `SourceChip`, optional right slot | No shadow. Slots for `loading/error/empty` bodies |
| `Glyph` | One of the 12px inline-SVG set (identity 6b): `ok`, `deny`, `hold`, `agent`, `neutral`, `link-match`, `link-break`, `chevron`, `copy`, `kill` | `currentColor`; no fonts, no emoji. Never without a word except `chevron` and `copy` (aria-label) |
| `StateChip` | `kind: ok | hold | deny | agent | neutral`, always glyph + word. Two modes: `outcome` (default, **no fill**: glyph in the state colour, word in `--text-0`) and `attention` (tinted `--*-bg` fill with 1px state border). `attention` is allowed only for: pending approval, open breaker, killed, broken chain, conflict, unknown hypothesis | Props: `word`, `kind`, `mode`. Word required; no glyph-only chip |
| `RuleChip` | Mono id for one `rule_ids[]` entry (`R5`), hairline border, no fill. On focus shows the static glossary line tagged `reference text` | Renders the id exactly as received; unknown ids still render, glossary line says `no glossary entry` |
| `TierChip` | `T0` to `T3`, mono, no fill | From `tier`. The word `needs approval` is shown only by the gate-word derivation (data map section 4) |
| `SourceChip` | `evt <id> · <hash8>` in mono, `--text-2`; copies full id/hash on click. If no hash: `evt <id>` only. If neither: renders the text `no source in API` | The only way a source is shown. Props: `eventId?`, `hash?`, `ruleIds?` |
| `Metric` | Label (text-1 12px), value (mono 20px tabular), unit, optional `SourceChip`, optional caption | Number tween per `motion.md`. Missing value renders `not in API` in `--text-2` |
| `Meter` | `used`, `max`, label. Bar + `used / max` text + threshold word (`80%+`, `at limit`). Bar via `scaleX` | Colours at 80% / 100% (see identity 2.4). `max` missing: renders `used` only and `limit not in API` |
| `Mono` | Inline mono text with tabular numerals for ids, hashes, args | `overflow` clamps with ellipsis; full text on focus; `title` is never the only access |
| `InertText` | Renders untrusted strings (`reason`, `saw`, `decided`, `args`, `result`, `note`). Escaped, `white-space: pre-wrap`, max lines clamp, optional `truncated` tag | The only component allowed to display backend free text. Never links, never markdown |
| `TruncationTag` | `possibly truncated (700 character cap)` | One rule everywhere: shown when the value is a **string ending in `...`** (observed: a cut value is JSON text of 703 characters; complete values arrive as objects). Never pretty-prints it as JSON |
| `Skeleton` | Static bar, `--bg-2` | No shimmer |
| `Button` | `variant: default | confirm | danger`; `loading` (capped 10 s) | `danger` only in operator mode flows. Never autofocus |
| `KeyHint` | `<kbd>`-style mono hint (`Ctrl K`) | Informational |
| `TimeStamp` | ISO string from the data, shown as UTC `HH:MM:SS` mono; focus and every saved-trace list show the full date (`YYYY-MM-DD HH:MM:SS UTC`) | Never converts silently to local time; says `UTC`. Snapshot replay computes ages and `expires_at` from the recorded `now`, never the client clock |
| `HashText` | Hash or plan hash: first 8 hex characters in mono, full value on focus and on copy | One prefix length (8) everywhere: `hash`, `prev_hash`, `plan_hash`. `run_id` and other ids are shown whole or clamped, not as a hash |
| `TokenGate` | Page shown when there is no token, 401 or 403 (wording in identity section 5). Paste field, `sessionStorage` only | Not rendered in snapshot mode |

## 2. Compound components

Each lists: shell, the exact API fields shown, states beyond the contract.

### 2.1 `AgentStateBand` (top band, every route)
- Fields: `agent.state`, `agent.sessions`, `agent.last_event_age_s`, `agent.run_id`, `mode`, `kill.killed`, `kill.flag`, `kill.by`, `kill.reason`, `cost.usd`, `cost.tokens_in`, `cost.tokens_out`, `cost.mock`, `cost.label`, `now`.
- Layout: state word + icon · sessions · age (`last event 4 s ago`) · mode chip (`MOCK $0` when `cost.mock`, else `LIVE`) · cost · kill chip.
- States: `KILLED` fills the band `--deny-bg` and shows `kill.by` and `kill.reason` (InertText). Stream stalled: `stream stopped, last data <age>`. Loading: skeleton. Read-only: no kill button here (kill lives on `/safety` and in operator mode only).

### 2.2 `OperatorBanner` and `OperatorToggle`
- No API fields. Toggle in the rail footer, live mode only. Banner text per `identity.md` section 6. Shows the idle auto-off countdown in the last 30 s. In snapshot mode neither renders.

### 2.3 `TraceChain` and `TraceNode`
- `TraceNode` fields (live): `id`, `seq`, `run_id`, `incident_id`, `ts`, `actor`, `tool`, `outcome`, `rule_ids[]`, `latency_ms`, `tokens{}`, `saw`, `decided`, `args`, `result`. Saved files add `hash`, `prev_hash`.
- Node: `seq` · `TimeStamp` · actor · tool (mono) · outcome `StateChip` in `outcome` mode (no fill; glyph colour `ok`→ok, `denied`→deny, `error`→deny, `skipped`→neutral, `stopped`→hold, the same everywhere) · `RuleChip`s · `HashText` (saved only). Expand: `saw`, `decided`, `args`, `result` as `InertText` with `TruncationTag`.
- Link between nodes: the labelled hairline of identity 2.1, `prev_hash` first 8 set on the line, `link-match` / `link-break` glyph after verification, computed and never assumed. Without hashes: plain rule plus the rail caption `hashes not exposed by the live API`.
- `VerifyButton` (saved traces only): runs the client-side recompute; result line `checked in your browser; authoritative check is python -m nightshift verify-trace`. Result shown from computation: `N of N links match` or `chain broken at seq N`.
- States: empty (`no events yet`), loading, error, group by `run_id` and `incident_id` filters, `N new events` edge button when scrolled up.

### 2.3a `TamperDemo`
- Takes a real saved file, makes an in-memory copy with one byte changed, runs the same verify, labelled `demo: edited copy`. Cannot export. Fields: same as `TraceChain`.

### 2.4 `IncidentCard`
- Fields: `incident.id`, `incident.run_id`, `incident.batch`, `incident.open`, `incident.opened_at`, `incident.phase`, `incident.tool_calls`, `incident.last_step.tool`, `.saw`, `.decided`, `.outcome`.
- Shows open/closed as a word chip, phase word, last step as a three-line ledger (saw / decided / outcome, `InertText`). Empty: `no incident open`. Only the newest incident exists in the API: the card says `newest incident only`.

### 2.5 `HypothesisLedger`
- Fields: `ledger.hypotheses[].id`, `.failure_class`, `.status`, `.confidence`, `.evidence_for` (count), `.evidence_against` (count); `ledger.conflicts[]`, `ledger.unknown`, `ledger.demoted[]`.
- Row: id (mono), failure class, status chip (`supported`→ok, `rejected`→neutral, `proposed`→agent, `unknown`→hold), confidence as `0.82` mono with a thin bar, `for N / against N` counts. Conflicts section lists `ledger.conflicts[]` as InertText under the word `conflict`; `unknown: true` shows `unknown: escalates` in hold.
- Evidence text is not in the snapshot; the row says `evidence counts only` and offers a link to the matching `diagnosis` trace event when it is in the loaded stream. Gate threshold note `0.7` is reference text, not data.

### 2.6 `GateLedger` and `GateRow`
- Fields: `gate[].ts`, `.incident_id`, `.action`, `.allowed`, `.tier`, `.outcome`, `.rule_ids[]`, `.reason`. Also `evaluate` trace events (adds `id` and `hash8` for `SourceChip`).
- `rule_ids[]` differs by row: allowed rows hold every rule checked (all passed), so render one `R1-R9 checked` control; denied rows hold only the failed rules, each a failure `RuleChip`.
- Row per identity 2.2. Word from the derivation in `data-to-visual-map.md` section 4 (`ALLOWED`, `NEEDS APPROVAL` only when a matching approval exists, otherwise `DENIED` plus the received `outcome` word). The `gate[].outcome` value is always shown as received.
- States: empty (`no gate decisions yet`). The snapshot holds the last 12 only; the panel says `last 12 decisions`.

### 2.7 `CostMeter`
- Fields: `cost.calls`, `cost.tokens_in`, `cost.tokens_out`, `cost.usd`, `cost.mock`, `cost.replayed_calls`, `cost.live_calls`, `cost.label`, `cost.per_incident[]`, `cost.lifetime{}`.
- Mock: big value `$0.00` with `MOCK` chip and `cost.label` as text; replayed vs live counts shown. Live: `usd` mono. Per-incident list as small table. The word `estimated` accompanies every live dollar value, because the backend estimates from env prices.

### 2.8 `BudgetPanel`
- Fields: `budgets.steps`, `.model_calls`, `.tokens`, `.seconds`, `.repairs_today` (each `{used, max}`), `budgets.breaker{failures, limit, open}`.
- Five `Meter`s plus a breaker cell. `breaker.open` → `OPEN` in deny with icon, and the text `only python -m nightshift breaker reset --reason ... closes it` (reference text).

### 2.9 `ApprovalCard` and `ApprovalConfirm`
- Fields (from `approvals.pending[]` / `.recent[]`): `id`, `status`, `action`, `args`, `step_id`, `plan_hash`, `incident_id`, `batch_id`, `plan_source`, `plan_steps[]`, `requested_at`, `expires_at`, `decided_by`, `decided_at`, `post_check_event_id`, `note`, `why_it_needs_approval`, `evidence[]`.
- Card: action (mono) + `args` (InertText), `why_it_needs_approval`, evidence list, `plan_hash` (`HashText`, first 8, full on copy), `expires_at` with a live remaining-time readout computed from the data (`expires in 12 min`; `expired` fails closed and the card says `expired: denied`), `decided_by`, `post_check_event_id` as `SourceChip` once decided.
- Read-only: no buttons; line `read-only: enable operator mode to approve or deny`. Operator mode: `Approve` and `Deny` open `ApprovalConfirm` (typed `by`, `reason`; shows `action`, `args`, `plan_hash`, `expires_at` first; button disabled until both typed and the card is not expired). Response shown from `ok`, `status`, `decided_by`, `ran`, `post_check_ok`, `batch_stays_held`; 409 shows `code` and `error`.
- Empty: `no pending approvals`.

### 2.10 `KillPanel`
- Fields: `kill.killed`, `kill.flag`, `kill.by`, `kill.reason`, `agent.state`, `agent.sessions`. After a press, the response: `ok`, `layers[]`, `phases`, `acknowledged`, `terminated`, `sessions_left`. After unkill: `ok`, `signal_id`, `agent_restarted`, `next`.
- Read-only: shows state and the three layer names as reference text (soft flag, hard cancel, revoke login). Operator mode: `Kill agent` and `Unkill` with typed `by` and `reason` (Unkill requires `reason`, per the API). `sessions_left > 0` is shown as a failure. A non-2xx response (the API returns 500 when `ok` is false) or a network error shows `kill not confirmed` in `--deny` with any returned `phases` and `sessions_left` and the line `use python -m nightshift kill`; success is shown only when `ok` is true and `sessions_left` is 0.

### 2.11 `ScoreboardStrip`
- Fields: `scoreboard.<outcome>` counts and `scoreboard.incidents`. Outcome keys are rendered as received. Table of word + count, mono. Empty: `no incidents scored yet`.

### 2.12 `StaticReportView` (route `/report`)
- Source: saved files only (`results/morning_report.md`, `results/scoreboard.md`, `tests/trap-pack/RESULTS.md`). Header: `saved output, <file mtime or date in the file>`. Content rendered as escaped text with a minimal safe table/heading formatter built in the component (no HTML injection, no markdown-to-HTML library with raw HTML enabled).

### 2.13 `CommandPalette` (`Ctrl+K`)
- Items: routes, incidents seen on the stream (`incident.id`), runs (`run_id`), saved traces. Search is plain substring. Empty: `no match`. Read-only by construction: it can navigate, never act.

### 2.14 `ReplayDock` (snapshot mode only)
- Plays a saved event list on a client clock: play, pause, speed (1x, 4x, 16x), position `n / total`. Label `snapshot, recorded <date>` in the dock at all times. Cannot exist in live mode.

### 2.15 `ConnectionState`
- Fields: none from the API, derived from the SSE connection (`connected`, `reconnecting n`, `stopped`, and the SSE `end` event, which triggers a reconnect) and from 401/403 responses. Staleness comes only from the connection, never from `agent.last_event_age_s`. Wording per `identity.md` section 5.
- Observed shapes (audit section 10): `evidence[]` items are `{id, actor, tool, saw, decided, outcome, result}`; `plan_steps[]` items are `{step_id, action, args, cites[]}`; `cost.per_incident[]` items are `{incident_id, calls, tokens_in, tokens_out, usd}`. Still unobserved: `ledger.conflicts[]`, `ledger.demoted[]` items and any decided approval; render those raw until seen.
