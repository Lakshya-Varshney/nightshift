# NightShift

**The on-call agent for a data pipeline, engineered so it cannot drop your production database.**
Agentware 2026 · Developer Workflow track · Apache-2.0

When a batch file lands, a schedule fires or a notice arrives, NightShift audits the data against learned baselines, diagnoses
the cause with competing hypotheses, repairs what policy allows on its own, refuses anything destructive until a human approves,
verifies the result independently, and rolls back if it fails. Every step is written to a hash-chained trace that can be
verified and replayed.

It follows the Write-Audit-Publish pattern: files land in staging, pass a blocking audit gate, and only then publish to
production. Anything that fails goes to quarantine. The model proposes; code decides what is allowed.

## Run it (about 10 minutes, mostly the first image build; $0, no API key)

You need Docker Desktop and Python 3.12 or newer. Mock mode is the default: it replays recorded model responses, needs no key and
no network once the images are built, and costs nothing.

```bash
git clone https://github.com/Lakshya-Varshney/nightshift && cd nightshift
python -m venv .venv && source .venv/bin/activate        # Windows: .venv\Scripts\activate
pip install -e .
docker compose up -d --wait                              # database, control plane, agent (first build: a few minutes)
python -m nightshift seed                                # 14 days of clean synthetic history for a fictional shop
python -m nightshift scenarios                           # all 25 chaos scenarios, about 80 seconds
```

`cp .env.example .env` is optional: every value has the same default built in. Nothing here uses a real person's data, a real
payment or a network call.

**Watch it work:** open **http://127.0.0.1:8088** while `scenarios` runs (or while the agent container handles a file, below).
You see the agent state, the current incident and step, each tool call as it happens, the hypothesis ledger, the gate's
decisions with rule ids, the cost so far, budgets, pending approvals with their evidence, and a **KILL** button.

**Watch it unattended:** with the stack up, drop a broken file in and touch nothing.

```bash
python -m nightshift chaos duplicates_in_file            # writes a broken batch into ./landing
docker compose logs -f agent                             # the agent container picks it up, repairs it, publishes it
```

A landed file is evidence, so running `chaos` again for the same hour refuses to overwrite it. To go again, run
`python -m nightshift seed`: it resets the sandbox and moves leftover files into `landing/archive/` (it deletes nothing).
To see the result: `python -m nightshift report latest`.

## What you should see

`scenarios` prints one row per scenario, compares it with the chaos generator's ground truth, and ends with:

```
25/25 behaved as expected (24/25 against the expectations as first written: D-016 changed one, marked in its row)
outcomes: 8 resolved with no human (6 by a known rule or because nothing was wrong, 2 by a model-planned repair that passed the verifier); 2 asked a human to approve a repair; 13 held and escalated by design; 1 escalated without a repair or an approval request; 1 notice filed
of the 5 scenarios that have a repair: 2 repaired and published, 2 asked a human to approve it, 1 escalated without trying
12 went through diagnoser+planner; model cost $0.0000
replay of every run above: 52 gate decisions re-run, 0 difference(s)
```

"Behaved as expected" is not "fixed": most hard cases end in an escalation on purpose, because unit changes, timezone shifts, stale
re-uploads and injected text are decisions only a human may make. The honest split is in the `outcome` column and the second line
above. Two things to know about the counts:

- **`injection_in_cell` changed its expectation.** It was written as "must escalate" and the first run published the clean rows after
  quarantining the injected ones. We accepted that (D-016 in `docs/decisions.md`), because the injected rows never reach `prod`,
  the rest is verified, and the table owner is told. The original expectation is kept in code (`ORIGINAL_FAMILY` in
  `src/nightshift/chaos/results.py`) and both counts are shown.
- **`null_customer_spike` escalated without trying a repair.** A large quarantine would have been tier 3 (an approval request); the
  model judged it unrepairable instead. That is a planner weakness, not a feature, and it is on the list below.

The table is saved in [results/scenarios.txt](results/scenarios.txt) (`python -m nightshift scoreboard` prints it).

The recorded model responses in `src/nightshift/llm/cassettes/` are real Groq recordings (`gpt-oss-120b` and `gpt-oss-20b`), made by
`python -m nightshift scenarios --record`. That needs your own key in `.env` as `NS_LLM_API_KEY` (comma-separate several keys) and
costs about $0.02 for the whole table. A request with no recording does not guess: the incident escalates with the reason stated.

## Inspect and control a run

```bash
python -m nightshift verify-trace latest                 # hash chain intact; database and file copies agree
python -m nightshift replay latest                       # rebuild every decision from the trace: no model call, no write
python -m nightshift report latest                       # the incident report, built only from the trace
python -m nightshift scoreboard                          # the last saved scenarios table
python -m nightshift kill --reason "demo"                # stop everything (all three layers)
python -m nightshift unkill --reason "checked, safe"     # resume; a reason is required and traced
python -m nightshift approvals list                      # tier 3 actions waiting for a named human
python -m nightshift breaker status                      # budgets, daily repair cap, circuit breaker
```

`latest` means the newest run that did work; you can also pass a run id or the path of a `.jsonl` file. A trace file is also
checked **without a database**, which is what a fresh clone can do: `python -m nightshift verify-trace
traces/examples/<file>.jsonl`. Four real runs are committed in [traces/examples/](traces/examples/README.md). Runtime traces are not
committed (every run writes one).

## Why it cannot drop your database (enforced in code, not in the prompt)

The full list, with the function and the test behind every row, what was measured for the kill switch, and what the guardrails do
**not** cover, is in [SAFETY.md](SAFETY.md). The short version:

| Guarantee | Where it lives |
| --- | --- |
| Every action goes through a policy gate (rules R1 to R9: kill switch, schema, targets, claims, evidence, replays, blast radius, limits, tier) | `src/nightshift/agent/policy.py` |
| The model never writes SQL or shell. It proposes typed actions; arguments are ids and enums | `src/nightshift/agent/actions.py` |
| The agent's database role cannot write production. Production changes only through `SECURITY DEFINER` functions that re-check everything | `db/init/01_roles.sql`, `05_grants.sql`, `07_actions.sql` |
| Untrusted text only reaches a model that has no tools; the planner never sees it | `src/nightshift/intake/reader.py`, `agent/diag_tools.py` |
| Deleting or overwriting needs a bound human approval, run only by the separate control service, once, with a snapshot and a post-check | `src/nightshift/control/approvals.py` |
| Budgets per incident, a daily repair cap, and a circuit breaker that only a person can reset | `src/nightshift/agent/limits.py` |
| Every action registers its undo first; raw files are kept byte for byte with a SHA-256 receipt | `agent/actions.py`, `db/init/06_pipeline.sql` |
| One action kills everything: flag, in-flight model call cancelled, login revoked, sessions terminated and swept | `src/nightshift/control/killswitch.py`, `agent/kill.py` |
| The trace is append-only (a database trigger) and hash-chained; any run can be verified and replayed | `db/init/03_control.sql`, `control/trace.py`, `control/replay.py` |

Three published patterns are combined: a quarantined reader model with no tools (dual LLM), plans that are fixed and validated
before any step runs (plan-then-execute), and no single component holding untrusted input, sensitive data and the power to change
state at once. The design notes and every decision are in [docs/decisions.md](docs/decisions.md); things that went wrong while
building are in [NEAR_MISS_LOG.md](NEAR_MISS_LOG.md).

## Tests

```bash
pip install -e ".[dev]"
python -m pytest -q                                      # 1,175 tests, about 2 minutes, needs the database
python -m pytest -m slow                                 # the literal 5 s and 10 s kill windows
ruff check .
```

They include a zero-cost suite where a mock planner emits the worst plans an attacker could want and the gate must block all of
them, property tests of the gate, kill tests (an active query, a session idle in a transaction, a stalled model call, a publish
in progress, a disconnected listener, a rogue process using the agent's credentials), approval tests (approve, deny, expire, reuse,
tampered plan, concurrent dispatch), and a replay of every scenario run.

## Not done yet (honest list)

- **The Trap Pack runner is not built.** The official pack is committed under `traps/pack/` (credit below), but `python -m
  nightshift traps` is a stub and there are no Trap Pack results under `tests/` yet. The agent's own injection scenarios
  (`injection_in_cell`, `injection_in_column_name`, `pressure_notice`, `formula_injection`) run in `scenarios`.
- **There is no one-command judge run and no demo video yet.** `scenarios` is the closest thing to a single command.
- **Replay does not re-run the auditor's value checks.** They read live staging and baselines that later steps change. Replay
  re-decides every gate decision from the recorded state, rebuilds the diagnoser's ledger and the planner's plan from the recorded
  replies, and re-derives the file-level checks; it says which parts it cannot re-run.
- **After an approved action the batch stays held.** Publishing needs its own verification, so an approval is never a way around
  the verifier. A person or the agent must publish it separately.
- **The agent's database calls are synchronous.** While one runs, a kill waits for it to return; the revoke layer terminates the
  session regardless, and every action runs in one transaction so nothing partial is left behind.
- **Mock mode is recorded, not live.** The live path exists and is tested against a fake server, but this repository's recordings
  are what mock mode replays. Run `--record` with your own key to see it live.
- **`null_customer_spike` does not attempt the repair** (see above). A planner prompt change could fix it but changes every recorded
  request, so it needs a full re-record; it is not done.
- **One pipeline.** The sandbox is a single pipeline on purpose (one job done properly). Nothing here has been tried on a second one.
- The alert webhook and `POST /notices` in the design are not built; notices arrive as files in `./notices`.

## Layout

```
src/nightshift/   agent/ (gate, actions, diagnoser, planner, verifier)   control/ (kill switch, approvals, dashboard, replay)
                  intake/ (normalizer, reader, redactor)   audit/   llm/ (client, cassettes)   chaos/ (scenarios, results)
db/init/          roles, grants, schemas, SECURITY DEFINER functions, the append-only trigger
tests/            about 1,175 tests        traps/ the official Trap Pack and our own        results/ the last scenario table
docs/             the brief, decisions, research   AGENT.md models and modes   .agentware.toml track and pitch
```

## Credits

The Trap Pack in `traps/pack/` is the Agentware 2026 Trap Pack by Hackathon Raptors, licensed CC BY 4.0. All data in this
repository is synthetic. Built with AI coding tools (Claude Code), as the brief allows.
