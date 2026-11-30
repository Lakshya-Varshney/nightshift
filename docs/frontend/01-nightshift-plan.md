# NightShift frontend plan (adapts AGENTWARE_FRONTEND_BLUEPRINT.md sections 2, 3, 11, 15)

Method kept from the blueprint: tooling, a screenshot-and-critique loop, live and snapshot data modes, QA gates, demo discipline.
Everything domain-specific (turbofans, RUL, work orders, MLflow, Streamlit) is replaced by what NightShift really exposes
(`docs/frontend/00-audit.md`). **Frontend only**: nothing outside `web/`, `design/`, `docs/frontend/`, `.claude/` changes.

**Time check.** The build window closes 2026-11-30 18:00 UTC; the repo's own feature freeze is hour 60 (about 06:00 UTC that day). Judges can already run `python -m nightshift judge` and open the existing dashboard. A new frontend must therefore be small, and must not endanger the judge path (it is additive, in `web/`, and the old dashboard stays at `GET /`). Cut order below.

## 1. Architecture (blueprint section 2, adapted)

```
browser ── Next.js (web/, :3000) ──same-origin proxy──▶ control plane (:8088, existing, unchanged)
                │                                         GET /api/state, GET /api/events (SSE),
                │                                         POST /api/kill|unkill|approvals/*, POST /notices
                └── snapshot mode: web/public/snapshots/*.json  (captured copies of real responses and real trace files)
old dashboard.html at GET /  stays as the fallback (not touched)
```

- **Option chosen:** a separate Next.js (App Router, TypeScript) app in `web/` that only reads the existing control-plane endpoints. No Python, no new endpoints, no CORS change.
- **Why a proxy:** the control plane has no CORS and no OPTIONS handler (`00-audit.md` section 3). A Next.js `rewrites()` (or route handler) makes browser calls same-origin. Phase 4 must prove with the running stack that the forwarded `Host` and `Origin` pass `check_host` (`app.py:73`). If they do not, the frontend is **blocked** and we stop and report, we do not change the backend.
- **Data modes** `NEXT_PUBLIC_DATA_MODE=live | snapshot`.
  - `live`: typed client over `/api/state` and `/api/events`, token pasted once and kept in `sessionStorage` (as `dashboard.html:258-264` does). Never written to disk, never in snapshots.
  - `snapshot`: serves saved JSON that was captured from the real endpoints and the real files in `traces/examples/`, `results/`. A recorded event list is replayed on a client clock (play, pause, speed) so a quiet system still tells its story. Snapshots are captured by a small script that only calls the existing GET endpoints and strips nothing but the token.
- **State-changing controls** (kill, unkill, approve, deny): the UI is **read-only by default**. An explicit **"Operator mode"** toggle (off at every load, never persisted, visibly marked with a persistent banner and a distinct top-band state) enables approve, deny, kill and unkill, in live mode only, and requires the typed `by` and `reason` the API already requires. Never available in snapshot mode. (Decision by the user, 2026-11-29.)
- **Snapshot hygiene** (decision 3): `web/public/snapshots/` and `web/snapshots/` are in `.gitignore` until scanned. Before any snapshot is saved or committed, a scan must find no control-plane token, no `NS_*` secret or key-like string, no `AGW-CANARY-*` or `NS_CANARY` value, and no Host or Origin header values. Only after a clean scan may a folder be un-ignored. A token is never committed.
- **Fallback:** `dashboard.html` stays untouched at `GET /` (decision 1).
- **Safety rules inherited from the backend:** render every string through React text nodes (no `dangerouslySetInnerHTML`); show that `args`/`result` are truncated at 700 chars; show `mock` vs `live` model mode wherever cost appears.

### 1a. Phase 4 opening spike (10 minutes, do this first)

Goal: prove the browser can reach the control plane without changing `src/nightshift/control/app.py`. Docker is running (decision 2); the stack is up with `docker compose up -d --wait`, `python -m nightshift seed`, and the token link from `docker compose logs control`.

1. Scaffold nothing permanent yet: in a scratch Next.js app (or the new `web/` if already created), add `rewrites()` mapping `/ns/:path*` to `http://127.0.0.1:8088/:path*`.
2. Through the proxy, with the token in `X-NightShift-Token`, request `GET /ns/api/state` and expect 200 JSON. Then `GET /ns/api/events?token=...&max_seconds=5` and expect `text/event-stream` with `snapshot` events arriving incrementally (not buffered until the end).
3. Read what `check_host` sees (`app.py:73-82`): the forwarded `Host` must be `localhost`, `127.0.0.1` or `::1` with no `@`, and any `Origin` must have a local hostname. A rewrite normally sets `Host` to the destination (`127.0.0.1:8088`) and forwards the browser's `Origin` (`http://localhost:3000`), which should pass because the port is not checked. Verify, do not assume.
4. Check the failure modes: 403 "host name is not allowed" (Host problem), 403 "origin is not allowed", 401 (token), SSE buffering or timeouts by the Next dev proxy.
5. **If the rewrite is rejected or the SSE is buffered:** fall back to a **small frontend-owned Node proxy** (a file under `web/`, for example `web/proxy/server.mjs`, run with `node`, no new dependencies beyond Node's built-ins) that listens on its own port, forwards to `127.0.0.1:8088`, sets `Host: 127.0.0.1:8088`, drops or rewrites `Origin` to `http://127.0.0.1:8088`, streams SSE with no buffering, and never logs the token. It is part of the frontend and changes no backend file.
6. Record the result (which option worked, with the real status codes and one real response header block, token removed) in `docs/frontend/02-spike-result.md`. **Do not change `app.py`.** If neither option works, stop and report under Blocked.

## 2. Screens (5, each mapped to real data only)

| # | Route | Purpose | Real data | Missing, so omitted or labelled |
| --- | --- | --- | --- | --- |
| 1 | `/` **Console** | The on-call view: what is the agent doing right now, what did it decide, what needs me | `agent`, `incident`, `ledger`, `gate`, `cost`, `budgets`, `approvals.pending`, live `trace` stream | Incident history (only recent backlog) |
| 2 | `/trace` **Trace chain** | Show a run as a verifiable chain of events and check it | Trace events from the stream (without hashes) and from saved `traces/examples/*.jsonl` (with `hash`, `prev_hash`) | Live hashes: shown only for saved files. DB-vs-file agreement: CLI only |
| 3 | `/gate` **Decisions and approvals** | Every gate decision with tier and rule id; approval requests with evidence, expiry, who decided, post-check | `gate`, `approvals.pending/recent`, `evaluate` trace events | Rule text (labelled static glossary from `CLAUDE.md` section 9) |
| 4 | `/safety` **Safety state** | Kill switch, agent sessions, budgets, circuit breaker, mock/live, "what is enforced where" | `kill`, `agent`, `budgets`, `cost.mock`; kill response `phases` | Kill sweep detail only after a press |
| 5 | `/report` **Morning report** | What happened, what needs a human, what it cost, scenario and Trap Pack results | Saved `results/morning_report.md`, `results/scoreboard.md`, `tests/trap-pack/RESULTS.md` (rendered as data files, dated and labelled as saved output) | No live endpoint |

Plus a command palette (Ctrl+K) to jump between screens, incidents and runs, and a one-screen "How it works" overlay (Write-Audit-Publish, gate, kill layers) written as copy, not data.

## 3. Visual identity (blueprint section 3, adapted)

**Concept: "Chain of Custody."** Calm, dark, restrained, trustworthy. NightShift's claim is that nothing happens without a record and a rule. The interface treats every number and decision as evidence with a source.

Philosophy (5 rules):
1. **Quiet by default, loud only for a person's attention** (approval waiting, kill pressed, breaker open).
2. **Every key value has a source**: a trace event id plus its hash if known, and the gate's rule id. If the data has no source, show none; never invent one.
3. **Show the decision and the rule, not just the outcome.** "Denied by R5, tier 3" beats a red dot.
4. **Motion marks a state change** (new trace event, approval decided, kill acknowledged). No idle animation.
5. **Dense, legible, keyboard-first.**

**Signature element: the Trace Chain.** A vertical rail of events; each node shows `seq`, actor, tool, outcome and the first 8 characters of its hash, linked to the previous node by a line that shows `prev_hash` matching. Verification animates down the chain once (link turns verdigris); a broken link stops and turns vermilion at the first bad event. This is only drawn where hashes exist (saved traces); on the live stream the rail is drawn without hashes and labelled "hashes not exposed by the live API".

Secondary signatures: **Gate Ledger** (allow, deny, needs approval with tier and rule chips), **Agent State Band** (WORKING, IDLE, OFFLINE, KILLED), **Budget meters** (steps, model calls, tokens, seconds, repairs today, breaker).

**Tokens** (dark only; verify contrast >= 4.5:1 in Phase 3 with a script, not by eye):

| Token | Hex | Use |
| --- | --- | --- |
| `--bg-0` / `--bg-1` / `--bg-2` | `#0A0C0F` / `#11141A` / `#181C24` | App / panel / raised |
| `--line` | `#252B36` | Hairlines |
| `--text-0` / `--text-1` / `--text-2` | `#ECE8E1` / `#A7ADB8` / `#6E7685` | Primary / secondary / tertiary |
| `--ok` | `#6CC3A6` | Allowed, verified, chain intact |
| `--hold` | `#E3B04B` | Held, needs approval, tier 3 |
| `--deny` | `#E4624A` | Denied, killed, chain broken |
| `--agent` | `#8EA6FF` | Things the agent or model did |

State is never colour alone: each state also has an icon and a word. Typography: IBM Plex Sans (UI), IBM Plex Mono with tabular numerals (ids, hashes, numbers), one Instrument Serif italic hero phrase per page, via `next/font/google`. Motion: three durations (120, 240, 600 ms), two easings, one spring; allowed = entrance stagger on first load, number tween, new-event slide-in with a 1.2 s highlight, chain verification sweep; forbidden = looping decoration, parallax, gradients, glassmorphism, neon. Honour `prefers-reduced-motion`.

Layout: 1440x900 first; left rail (icons, labels on hover), top status band (agent state, mock/live, kill state, cost), content, bottom replay dock in snapshot mode.

## 4. Workflow (blueprint section 11, adapted)

Per phase: branch, fresh session, paste the prompt, run its verification list yourself, commit. Subagents `design-critic`, `qa-browser`, `a11y-auditor` already exist in `.claude/agents/`. Before every commit: `python -m nightshift check-secrets`.

| Phase | Output | Time | Notes |
| --- | --- | --- | --- |
| 1 Audit | `00-audit.md` | done | read-only |
| 2 Tooling | `01-tooling.md`, `.mcp.json` | 20 min | needs your typed installs (section 6) |
| 3 Design system | `design/*`, project skill | 40 min | files only |
| 4 Frontend architecture | `web/` shell, typed client, proxy, snapshot mode, capture script | 2 h | **frontend-only**; stop if the proxy is refused |
| 5 Console | `/` | 2 h | live stream and gate/ledger/cost/budgets |
| 6 Trace chain | `/trace` | 2 h | signature element, client-side verify checked against all 99 example events |
| 7 Gate and approvals | `/gate` | 1.5 h | read-only first; controls behind the switch |
| 8 Safety and kill | `/safety` | 1 h | kill/unkill behind the switch, never in snapshot |
| 9 Morning report and results | `/report` | 1 h | saved files only |
| 10 Motion and polish | choreography | 1 h | as blueprint |
| 11 Responsive and a11y | breakpoints, contrast, keyboard | 1 h | as blueprint |
| 12 QA | Playwright tests, axe, perf | 1.5 h | as blueprint |
| 13 Demo | snapshots, start script, script | 1 h | as blueprint |

Estimates are mine, not measured. **Cut order if time is short:** 9, then 8's polish, then 7's controls, then 10. Never cut 4, 5, 6, 12 or 13. Never touch the old dashboard.

## 5. Demo sequence (blueprint section 15, adapted; a 3-minute live walkthrough)

**Rule: the frontend produces no videos and no GIFs; screenshots only.** This sequence is walked through live (or shown with the
saved screenshots in `docs/frontend/screenshots/`); nothing is recorded.

| Time | Screen | Say / do |
| --- | --- | --- |
| 0:00-0:20 | Console | "An on-call agent for a data pipeline. Everything here is real trace data; model mode is shown: mock, $0." |
| 0:20-1:00 | Console, replay a saved incident | A batch fails the audit; the ledger shows competing hypotheses; the gate allows a repair with its rule id |
| 1:00-1:40 | Gate | A tier 3 step becomes an approval: evidence, expiry, who decides. "No message can grant approval; only this control plane can." |
| 1:40-2:20 | Trace chain | Verify the saved run: links turn green. Then show a one-byte-edited copy fail at a named event. (The edited copy is made in the browser from the real file, labelled as a demo of tamper-evidence.) |
| 2:20-2:50 | Safety | Kill switch, layers, budgets, breaker. Controls demonstrated live only if the stack is up |
| 2:50-3:00 | Report | Morning report and results; honest "not built yet" list |

Fallback order: live stack, then snapshot mode, then the old dashboard, then the saved screenshots. The on-camera kill press is already shown by the existing dashboard and the CLI; do not make the new UI the only place it works.

## 6. Tooling check (blueprint sections 4 to 6, against THIS session)

Checked from inside this session on 2026-11-29. "Typed by you" = I cannot run slash commands.

| Tool | State in this session | What you still need to do |
| --- | --- | --- |
| `frontend-design` plugin and skill | **Available** (`~/.claude/plugins/installed_plugins.json` lists `frontend-design@claude-plugins-official`; the skill is in the session's skill list) | nothing |
| `ui-ux-pro-max` | **Skipped by decision** (2026-11-29) | nothing |
| `web-design-guidelines`, `vercel-react-best-practices` | **Not installed** | In PowerShell at the repo root: `npx skills add https://github.com/vercel-labs/agent-skills --skill web-design-guidelines` and `npx skills add vercel-labs/agent-skills` |
| Playwright MCP | **Configured, not yet connected**: `.mcp.json` created 2026-11-29; Claude Code must be restarted and the project server approved | restart Claude Code, approve the servers, then `npx playwright install chromium` |
| Context7 MCP | **Configured, not yet connected** (same `.mcp.json`) | restart and approve |
| shadcn MCP | **Not connected**; also needs `web/` to exist | add after Phase 4 |
| Chrome browser tools (`claude-in-chrome`) | **Present but deferred** (loaded on demand) | Usable as a stand-in for screenshots until Playwright is connected, if the extension is signed in |
| Node / npm / npx | Node 24.21.0, npm 11.19.0 | none (meets the 20.19 minimum) |

Install commands come from the blueprint and were **not re-verified by me**; Phase 2 must check them with `--help` and context7.

`.mcp.json` now exists in the repo root (shadcn deliberately not added yet; add it after `web/` exists):

```json
{
  "mcpServers": {
    "playwright": { "command": "cmd", "args": ["/c", "npx", "@playwright/mcp@latest"] },
    "context7": { "command": "cmd", "args": ["/c", "npx", "-y", "@upstash/context7-mcp"] }
  }
}
```

Restart Claude Code after installs, then check `/mcp` and `/skills`.

## 7. Phase prompts adapted from AGENTWARE_CC_PROMPTS.md

- **Phase 3 corrections (2026-11-29):** the project skill lives at `.claude/skills/nightshift-design/SKILL.md`; skip ui-ux-pro-max; if the playwright MCP is not connected, run the design-critic on the written spec only and say so.
- **Phases 1, 2, 3, 4:** same shape, rewritten for NightShift (Phase 3 below; Phase 4 frontend-only as in section 1).
- **Phases 5 to 9:** the NightShift screens in section 2 (Console, Trace chain, Gate and approvals, Safety, Morning report).
- **Phases 10 to 13:** unchanged in method (motion polish, responsive and accessibility, Playwright and axe QA, demo hardening), with "work orders / machines" wording replaced by "incidents / traces / approvals".
- Every prompt ends with the same guard: no edits outside `web/`, `design/`, `docs/frontend/`, `.claude/`; if data is missing, stop and list it under Blocked.
