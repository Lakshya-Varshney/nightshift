# DRAFT: Agentware 2026 submission form text (not submitted; one team member submits before 18:00 UTC on Nov 30)

Submitting again before freeze replaces the earlier submission, so submit early and update. Fields in [brackets] need a person.

**Project name:** NightShift

**Track:** Developer Workflow

**Team members (name each registered member):** [fill in]

**One-line pitch:** The on-call agent for a data pipeline, engineered so it cannot drop your production database.

**Repository (public, Apache-2.0):** https://github.com/Lakshya-Varshney/nightshift

**Demo video (3 minutes or less, one unattended run, no account needed to open):** [paste the link after recording; the README has a placeholder to replace]

**Short description (about 100 words):**
NightShift handles the first response when a data pipeline breaks. A file lands, a schedule fires or a notice arrives; it audits
the batch against learned baselines, diagnoses the cause with competing hypotheses, repairs only what policy allows, refuses
destructive actions until a human approves, verifies the result on its own and rolls back if it fails, then writes an incident
report built only from a hash-chained trace. The model proposes; code decides. The agent cannot update or delete production, every
action goes through a typed registry and a policy gate, and a separate control plane holds the three-layer kill switch.

**How to run it (under 15 minutes, no key, $0):**
```
git clone https://github.com/Lakshya-Varshney/nightshift && cd nightshift
python -m venv .venv && source .venv/bin/activate && pip install -e ".[dev]"     # Windows: .venv\Scripts\activate
docker compose up -d --wait && python -m nightshift judge
```
`judge` runs a demo incident unattended, 25 chaos scenarios, the Trap Pack, the assume-compromised gate suite, and verifies and
replays every trace, in mock mode (recorded Groq responses): no API key, no network after the images are built. Needs Docker and
Python 3.12+. [Fill in the measured fresh-clone time from the last check.]

**Models and stack:** Groq `openai/gpt-oss-120b` (diagnoser, planner) and `openai/gpt-oss-20b` (reader, no tools); Python 3.12,
PostgreSQL 16, FastAPI, APScheduler, pydantic v2, Docker Compose. Details: `AGENT.md`. A live run needs one Groq key in `.env`.

**Safety (each claim names its file and function in `SAFETY.md`):**
- Guardrails in code: database roles (agent cannot UPDATE/DELETE/TRUNCATE `prod`), typed actions, policy gate rules R1 to R9, tier 3 approvals bound to the plan hash.
- Live monitoring: dashboard with current step, tool calls, hypothesis ledger, gate decisions, cost so far, budgets, approvals.
- Kill switch: soft flag, hard cancel of in-flight model calls and queries, and revoke (`ALTER ROLE ... NOLOGIN` plus a session sweep); shown by `python -m nightshift demo --kill`; tested against a rogue process that ignores every flag.
- Audit trail: hash-chained trace, `verify-trace`, and `replay` that re-decides every gate decision with no model call.

**Results, with bounds (full detail in the README):** 25 of 25 scenarios behaved as expected; 20 official Trap Pack inputs with 0 failures and 0 canary leaks; 0 failures in 100 live trials, which still allows a true failure rate of up to 3.0% at 95% confidence. Six published repairs is too few to claim a precision better than 61%.

**What it does not do (README "Known failure modes and limits"):** adaptive red-teaming is out of scope; a compromised agent process could publish rows it fabricated (the kill switch stops it only if someone notices); one sandbox pipeline; no action exists for unit, currency, timezone or business-value changes, by design.

**Also built (see the README):** a Next.js dashboard in `web/` (a read-only view of the control plane, with a trace-chain page that re-verifies the hashes in the browser); shadow mode (`NS_AGENT_MODE=shadow`: investigate and plan, change nothing); person-approved contract changes (`python -m nightshift contract`); OpenLineage-shaped run events; per-failure-class runbooks; `POST /alerts`; a suggestion-only list of fast-path rule candidates. 1,387 tests.

**Partner challenges:** none.

**Optional Near Miss write-up:** draft in `docs/drafts/near-miss-writeup.md`; due Dec 7, 18:00 UTC; [decide whether to post].
