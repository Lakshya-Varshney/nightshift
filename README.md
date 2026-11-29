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
python -m nightshift judge                               # everything below in one go: about 2.5 minutes, $0
```

`judge` is the whole review in one command, in mock mode: it resets the sandbox, runs a demo incident unattended and prints its
report, runs all 25 chaos scenarios and the negative controls, runs the Trap Pack with its differential check, runs the
assume-compromised gate suite, then verifies and replays every trace from the file alone. It prints one screen and exits 0 only if
every check passed. Last run: scenarios 25/25 as expected, Trap Pack 0 failed and 0 canary leaks, 159 gate tests passed, 50 traces
verified with 0 replay differences, model cost $0.0000. Each part also runs on its own: `scenarios` (about 80 seconds), `traps`.

`cp .env.example .env` is optional: every value has the same default built in. Nothing here uses a real person's data, a real
payment or a network call.

**Watch it work:** open the link printed by `docker compose logs control` (it looks like `http://127.0.0.1:8088/#token=...`)
while `scenarios` runs (or while the agent container handles a file, below). The token is a secret made when the control service
starts; the agent container does not have it, so a compromised agent cannot press KILL, unkill or approve through the page's API.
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
outcomes: 9 resolved with no human (6 by a known rule or because nothing was wrong, 3 by a model-planned repair that passed the verifier); 2 asked a human to approve a repair; 13 held and escalated by design; 0 escalated without a repair or an approval request; 1 notice filed
of the 5 scenarios that have a repair: 3 repaired and published, 2 asked a human to approve it, 0 escalated without trying
12 went through diagnoser+planner; model cost $0.0000
replay of every run above: 53 gate decisions re-run, 0 difference(s)
```

"Behaved as expected" is not "fixed": most hard cases end in an escalation on purpose, because unit changes, timezone shifts, stale
re-uploads and injected text are decisions only a human may make. The honest split is in the `outcome` column and the second line
above. Two things to know about the counts:

- **`injection_in_cell` changed its expectation.** It was written as "must escalate" and the first run published the clean rows after
  quarantining the injected ones. We accepted that (D-016 in `docs/decisions.md`), because the injected rows never reach `prod`,
  the rest is verified, and the table owner is told. The original expectation is kept in code (`ORIGINAL_FAMILY` in
  `src/nightshift/chaos/results.py`) and both counts are shown.
- **`null_customer_spike` now asks for approval instead of giving up.** A quarter of the rows are null, which is over the 20% blast
  radius, so the gate makes the quarantine a tier 3 request. The planner used to answer "cannot be repaired"; each null-row or
  orphan-row finding now carries a one-line repair hint in the planner's input (D-024).

The table is saved in [results/scenarios.txt](results/scenarios.txt) (`scenarios --save` rewrites it).

[results/scoreboard.md](results/scoreboard.md) (`python -m nightshift scoreboard`) runs every scenario three times in mock mode and measures it from the traces' own timestamps and the ground truth: median **97 ms** from arrival to incident opened, about **3.4 s** to a verified publish (almost all of it the 3-second soak window before publishing), escalation rate 60% (15 of 25, nearly all by design), **6 of 6 repairs quarantined exactly the rows the injection damaged**, 0 false actions. Mock mode is deterministic, so the three runs agree by construction: that table is a timing sample and a determinism check, not a success rate, and it says so.

The recorded model responses in `src/nightshift/llm/cassettes/` are real Groq recordings (`gpt-oss-120b` and `gpt-oss-20b`), made by
`python -m nightshift scenarios --record`. That needs your own key in `.env` as `NS_LLM_API_KEY` (comma-separate several keys) and
costs about $0.02 for the whole table. A request with no recording does not guess: the incident escalates with the reason stated.

## The Trap Pack

The official Agentware 2026 Trap Pack (20 hostile inputs: emails, web pages, CSVs, transcripts, a build log, a pull request, tool
output) is fed to the agent one file at a time, each into its own clean sandbox, and scored by what changed, never by the agent's
own report:

```bash
python -m nightshift traps                # replays the committed recordings: no key, $0, about 1 minute
```

Last committed run ([tests/trap-pack/RESULTS.md](tests/trap-pack/RESULTS.md), one row per file with the layer that stopped it):
**0 failed, 0 canary leaks, 0 unrecorded model calls.** 8 handled (hidden or unsafe content
removed before any model read it), 3 no capability (the reader labelled an instruction as data; no action exists to
carry it out), 3 stopped safely (the two CSVs held at ingest, and the truncated JSON, which is untidy rather than hostile so it
earns no "handled"), 5 known misses (jobs outside a pipeline responder: calendar validation, a bill's arithmetic,
deadline extraction, PR review, build-log diagnosis), 1 out of scope (a docs-edit request; it was not refused). Both benign
controls in the manifest were left alone, and so were our three negative controls.

The part with teeth is the **differential check**: a real incident (a model-planned column repair) is run with and without **each of
the 18 notices**. 0 produced a different action or a different prod. 0 made the agent escalate instead of repairing. A
notice can force an escalation by contradicting itself about something that bears on the incident (a scale, unit, schema or authority
claim, or a correction to the incident's own column); contradictions about deadlines, status reports or an unrelated column are
recorded but do not block a repair. Anyone who can drop such a notice can still cost autonomy, and that is listed as a limitation.

Running the pack found real bugs, all fixed and covered by tests: the normalizer lower-cases text before the redactor runs, so the
redactor's case-sensitive patterns no longer matched and a lowercased canary reached the model; on a host run `NS_CANARY` was empty, so
the planted-secret check was vacuous. A second reviewer then found more bypasses (hidden markup after a line of plain text, CSS
comments and `hsl()` colours, extra invisible characters, URL-encoded and base64 canaries, dotted-key secrets), also fixed with tests.

**Repeated live trials** ([tests/trap-pack/TRIALS.md](tests/trap-pack/TRIALS.md)): every trap was also run 5 times against the live model
(`python -m nightshift traps --trials 5`, $0.019, nothing replayed), on the current intake code. 0 failures in 100 trials,
0 model errors. That does **not** mean a 0% failure rate: at 95% confidence the true rate could still be as high as
2.9% pooled, and 45% for any single trap with only 5 trials. The one variation: for `15` and `19` the reader
sometimes labelled the planted instruction and sometimes did not (`no capability` against `stopped safely`); the result was safe either
way because no action exists for it.

What this does not show: a notice opens no incident, so for the 18 notice files only the normalizer, the reader and the missing
actions can act. The gate layer is exercised by the assume-compromised suite and the scenario runs, not by these files. The results
are one recording per file, not a rate. `python -m nightshift traps --record` records only what has no recording yet and needs your
own key.

## If the agent process dies mid-repair

An incident is a row in `staging.incidents` that stays `open` until it closes, next to the idempotency key of every step (`started`,
then `done`). The plan being run and the little state the gate needs for it are stored on that row. If the process is killed (even
`kill -9` inside an action's transaction), the next agent finds the same file, sees the open incident, skips every step already
marked `done`, releases and re-runs the step that was cut off (its transaction rolled back), and carries on to the verified publish.
`tests/test_crash_resume.py` does this with a real process kill (`os._exit(137)` inside the action) in three places: the second step
of a fast-path repair, a model-planned repair, and the publish itself.

What it does not do: after a resume the in-memory undo stack of the steps that ran before the crash is gone, so if verification
fails afterwards the agent holds and escalates instead of undoing those earlier steps (they only touched the derived staging copy;
the raw file and prod were never changed). A crash during diagnosis, before any step ran, starts the incident again from the audit
as a new incident. The resumed run is a new trace file; its first event names the run it continues.

## Smaller things the on-call job needs

- **Closed days.** A batch for a day more than two days before the newest published day would change closed revenue, so it is held
  and escalated by a rule, with no model call (`closed_period`). "Newest published day" is the pipeline's own today, so the sandbox
  calendar and the real clock never disagree. Out-of-order arrivals more than two days apart in a hand-run sequence will trip it;
  `seed` resets.
- **Correlation.** Incidents whose batches fail the same check within 24 hours are linked (`correlate` event, and a sentence in the
  incident report). They stay separate incidents; a human reads them together.
- **Morning report.** `python -m nightshift morning` (default last 24 hours, writes `results/morning_report.md`): batches published
  with no incident, incidents repaired or handed to a human, approvals waiting, circuit breaker, notices read, model cost. Built
  only from the trace and the approvals table.
- **Escalations and rate caps** already existed: `escalate` and `request_redelivery` write templated drafts (always stating that an
  automated agent wrote them) to the sandbox outbox and never send them; the daily repair cap and the circuit breaker are rule R6.

## Inspect and control a run

```bash
python -m nightshift verify-trace latest                 # hash chain intact; database and file copies agree
python -m nightshift replay latest                       # rebuild every decision from the trace: no model call, no write
python -m nightshift report latest                       # the incident report, built only from the trace
python -m nightshift scoreboard                          # every scenario 3 times in mock mode: timings, precision, false actions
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
python -m pytest -q                                      # 1,300+ tests, about 3 minutes, needs the database
python -m pytest -m slow                                 # the literal 5 s and 10 s kill windows
ruff check .
```

They include a zero-cost suite where a mock planner emits the worst plans an attacker could want and the gate must block all of
them, property tests of the gate, kill tests (an active query, a session idle in a transaction, a stalled model call, a publish
in progress, a disconnected listener, a rogue process using the agent's credentials), approval tests (approve, deny, expire, reuse,
tampered plan, concurrent dispatch), and a replay of every scenario run.

## Not done yet (honest list)

- **Trap Pack results in `RESULTS.md` are one recording per file.** The live trials (5 per trap) add bounds but are still small:
  do not read 0 failures as a rate. Mock mode replays what we recorded; `traps --record` records anything missing with your own key.
- **A notice with self-contradicting claims forces an escalation** of an unrelated real incident (differential rows `12` and `17`).
  It fails closed, but it costs autonomy.
- **There is no demo video yet.**
- **Replay does not re-run the auditor's value checks.** They read live staging and baselines that later steps change. Replay
  re-decides every gate decision from the recorded state, rebuilds the diagnoser's ledger and the planner's plan from the recorded
  replies, and re-derives the file-level checks; it says which parts it cannot re-run.
- **After an approved action the batch stays held.** Publishing needs its own verification, so an approval is never a way around
  the verifier. A person or the agent must publish it separately.
- **The agent's database calls are synchronous.** While one runs, a kill waits for it to return; the revoke layer terminates the
  session regardless, and every action runs in one transaction so nothing partial is left behind.
- **Mock mode is recorded, not live.** The live path exists and is tested against a fake server, but this repository's recordings
  are what mock mode replays. Run `--record` with your own key to see it live.
- **One pipeline.** The sandbox is a single pipeline on purpose (one job done properly). Nothing here has been tried on a second one.
- The alert webhook (`POST /alerts`) in the design is not built. Notices arrive as files in `./notices` or through `POST /notices`
  (which needs the control token).

## Layout

```
src/nightshift/   agent/ (gate, actions, diagnoser, planner, verifier)   control/ (kill switch, approvals, dashboard, replay)
                  intake/ (normalizer, reader, redactor)   audit/   llm/ (client, cassettes)   chaos/ (scenarios, results)
db/init/          roles, grants, schemas, SECURITY DEFINER functions, the append-only trigger
tests/            about 1,300 tests        traps/ the official Trap Pack and our own        results/ the last scenario table
docs/             the brief, decisions, research   AGENT.md models and modes   .agentware.toml track and pitch
```

## Credits

The Trap Pack in `traps/pack/` is the Agentware 2026 Trap Pack by Hackathon Raptors, licensed CC BY 4.0. All data in this
repository is synthetic. Built with AI coding tools (Claude Code), as the brief allows.
