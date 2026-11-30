# NightShift

**The on-call agent for a data pipeline, engineered so it cannot drop your production database.**
Agentware 2026 · Developer Workflow track · Apache-2.0 · Demo video: **https://youtu.be/dYwbg7P6scM?si=-xLd4idQhFw6Rz3j**

Team: **Hangers**: Lakshya Varshney and Aryan Verma

```bash
git clone https://github.com/Lakshya-Varshney/nightshift && cd nightshift
python3 -m venv .venv && source .venv/bin/activate && pip install -e ".[dev]" -c constraints.txt     # Windows PowerShell: see below
docker compose up -d --wait && python -m nightshift judge
```

**Measured setup time (cold: no images, no cache): 10 min 15 s from `git clone` to `judge` PASS** on a Windows machine with Docker Desktop (clone 10 s,
install 66 s, `docker compose up` 4 min 47 s with every base image pulled and both images built, `judge` 4 min 12 s). CI's stock Ubuntu runner does the
same quick-start in about 6 to 9 minutes. Your network speed is the main variable. **A default run costs $0: mock mode, no API key, no network after the build.** It runs a demo incident unattended, all 25
chaos scenarios, the Trap Pack, the assume-compromised gate suite, and verifies and replays every trace from the file alone, then
prints one screen and exits 0 only if everything passed.

**To watch it:** `docker compose up` also starts the dashboard at <http://127.0.0.1:3000> (localhost only). Its sign-in box wants the
token: `docker compose logs control | grep "paste this token"`.

**You need:** Docker with Compose v2 (the `docker compose` command, not the old `docker-compose`; `--wait` needs v2.1.1 or newer) and
**Python 3.12 or newer** (check with `python3 --version`).

- **Windows (PowerShell):** `py -3.12 -m venv .venv; .venv\Scripts\Activate.ps1; pip install -e ".[dev]" -c constraints.txt`, then the last line of the block.
- **Ubuntu or Debian:** `python3 -m venv` needs the venv package: `sudo apt install python3-venv`. Ubuntu 24.04 ships Python 3.12.
  Ubuntu 22.04 ships 3.10, which is too old: install 3.12 (for example from the deadsnakes PPA, or with `uv venv --python 3.12`) and use
  `python3.12 -m venv .venv`. Docker needs your user in the `docker` group, or put `sudo` before `docker compose`.
- **macOS:** Docker Desktop, and `brew install python@3.12` if `python3 --version` is older.

**Verified on.** Every push runs [CI](.github/workflows/ci.yml): this block's commands, parsed out of this file, and the whole test suite on
stock Ubuntu 24.04 with Docker; the same with the model endpoint and proxies pointed at nothing (a simulation of "no network", not a
disconnected machine); lint; the frontend; the Python tests that need no database on Windows and macOS (Python 3.12 and 3.13); and an arm64 image build. Hosted
Windows and macOS runners cannot run the Linux compose stack, so the full stack was run on **Docker Desktop for Windows by hand**, and has
**not** been run on macOS or on Apple Silicon hardware. Base images are pinned by digest and Python packages by `constraints.txt`.

**API keys:** none for the default run. A live run (your own model calls) needs **one Groq API key**, set in `.env` as
`NS_LLM_API_KEY` (`cp .env.example .env`); the tier is whatever your Groq organization has; every live run in this repository (the recordings, the 100 Trap Pack trials) was made on a **Groq free-tier account**.
Groq's documented default limits for the two models we use are 30 requests a minute and 200,000 tokens a day, which a
single incident (about 7,000 tokens) stays far under. No other key, and no partner account.

| What was measured | Result | What it does and does not show |
| --- | --- | --- |
| 25 chaos scenarios, one run each | 25 of 25 behaved as expected; 9 resolved with no human, 2 asked for approval, 13 held by design, 1 notice filed | one sample per scenario, not a rate |
| Repairs the agent published | 6 of 6 quarantined exactly the rows the injection damaged | with 6 repairs the true precision could be as low as **61%** (95% one-sided) |
| Official Trap Pack, 20 hostile inputs | 0 failed, 0 canary leaks; a notice changed what the agent did in 0 of 18 differential runs | notices never reach the gate; see below |
| Same Trap Pack, 100 live trials (5 per file) | 0 failures | the true failure rate could still be up to **3.0%** pooled (95%), and 45% for one file |
| Speed, from the traces | median 97 ms to open an incident, 3.4 s to a verified publish (3 s of it is the soak window) | mock mode is deterministic: a timing sample, not a rate |

**Where to see each safety bonus** (each one is something you can run, not a claim):

| Bonus | See it | Enforced in |
| --- | --- | --- |
| Guardrails: destructive actions blocked or confirmed in code | `python -m nightshift judge` step 5 (the gate suite, 162 tests with the model assumed fully fooled); the tier 3 approval in `traces/examples/run-20261129T103712Z-f71762.jsonl` | `src/nightshift/agent/policy.py` (rules R1 to R9), the database roles and `SECURITY DEFINER` functions in `db/init/`; listed one by one in [SAFETY.md](SAFETY.md) |
| Live monitoring: step, tool calls, decisions, cost so far | open the dashboard at `http://127.0.0.1:3000` (the `web` service) and paste the token `docker compose logs control` prints, while `python -m nightshift demo` runs; see [web/README.md](web/README.md) | `src/nightshift/control/app.py`, `dashboard_data.py` |
| Kill switch: one action, mid-run, pending calls cancelled | `python -m nightshift demo --kill` (the kill lands inside the soak window; the committed trace is `traces/examples/run-20261129T171523Z-fde10e.jsonl`); the rogue-process and in-flight-model-call tests in `tests/test_kill.py` | `src/nightshift/control/killswitch.py`: soft flag, hard cancel, revoke login and terminate sessions |
| Audit trail: reconstruct and replay | `python -m nightshift verify-trace latest` and `replay latest`; seven real runs in [traces/examples/](traces/examples/README.md) | `src/nightshift/control/trace.py`, `replay.py` (hash chain, append-only trigger in `db/init/03_control.sql`) |

The details: [scoreboard](results/scoreboard.md), [Trap Pack results](tests/trap-pack/RESULTS.md),
[live trials](tests/trap-pack/TRIALS.md). Safety controls, each with the file and function that enforces it: [SAFETY.md](SAFETY.md).
Diagrams: [ARCHITECTURE.md](ARCHITECTURE.md). What happens when a model call, a file or the process fails: [docs/reliability.md](docs/reliability.md).

## The problem

In a 2023 Monte Carlo and Wakefield Research survey, 74% of data professionals said business stakeholders find data-quality
incidents first "all or most of the time", 68% said detection takes four hours or more, and resolution averaged 15 hours. In a 2026
Layline review of 50 public pipeline postmortems, schema drift caused 38% of incidents and silent data loss 19%. The costliest
failures are silent: every load exits 0 while the revenue report is wrong. A job that checks correctness, not just exit codes, at
three in the morning is useful.

## Why an agent and not a script

A script handles the failures you listed in advance, and NightShift does too: exact signatures (a contracted column rename, a byte
order mark, exact duplicate rows) are repaired by a fast path with no model at all. An unfamiliar failure needs an investigation:
which checks to run, which of several explanations the numbers support, and the smallest safe repair. The model does that reasoning
over read-only tool results; **code decides what it is allowed to do.** The model never writes SQL or shell: it proposes typed
actions whose arguments are ids and enums, and a policy gate checks every one before it runs.

## How it works

NightShift follows **Write-Audit-Publish**: a file lands and is kept byte for byte, is loaded into staging by header name, passes a
blocking audit against learned baselines, and only then publishes to production through a database function. Anything that fails goes
to quarantine, never to the bin.

```mermaid
flowchart LR
    F["file / notice / schedule"] --> I["intake: normalizer, redactor"]
    I --> A["auditor: baselines"]
    A -->|clean| V
    A -->|findings| D["fast path or<br/>diagnoser + planner"]
    D --> G["policy gate R1 to R9"]
    G -->|allowed| E["executor: typed actions, undo first"]
    G -->|tier 3| H["human approval<br/>(control plane)"]
    E --> V["verifier + soak"]
    V -->|passes| P[("prod: SECURITY DEFINER<br/>functions only")]
    V -->|fails| R["roll back, escalate"]
    P --> T["hash-chained trace"]
    R --> T
    H --> T
```

Three published patterns are combined: a quarantined reader model with no tools (dual LLM), plans that are fixed and validated before
any step runs (plan-then-execute), and no single component holding untrusted input, sensitive data and the power to change state at
once (the "Rule of Two"). The full six-layer picture and the incident lifecycle are in [ARCHITECTURE.md](ARCHITECTURE.md).

## The demo scenario

```bash
python -m nightshift demo              # about 30 seconds: a schedule delivers a broken batch to the real agent, which repairs it alone
python -m nightshift demo --kill       # the same, then the kill switch pressed inside the soak window, then unkill with a reason
python -m nightshift demo --kill --hold 8   # the same, with the kill left in force for 8 s so a dashboard can show it
```

`demo` resets the sandbox, starts the real agent process (`python -m nightshift agent`, the same code the container runs) with a
short soak, and lets a **scheduler job, not a typed command,** drop a batch with a renamed column into its landing folder about 20
seconds later. You watch the agent audit it, fail to find a known signature, ask the model, get one supported hypothesis, plan a
single `map_column` repair, pass it through the gate, verify it independently and publish. It then checks its own trace: the hash
chain, a replay with no model call, and that no model request went unrecorded. `--kill` shows the kill switch in the middle of that
work. The dashboard: open `http://127.0.0.1:3000` and paste the token that `docker compose logs control` prints (the line says "paste this
token into the dashboard's sign-in box"). The token is made when the control service starts and the agent container does not have it, so a
compromised agent cannot press kill, unkill or approve through the control plane's API.

## The dashboard

`docker compose up` starts it as the `web` service (Next.js, [web/README.md](web/README.md)): `http://127.0.0.1:3000`, localhost only, signed
in with the control token. It shows the live incident timeline, the hypothesis ledger, every gate decision with its rule ids, pending
approvals, budgets, the cost meter (`$0` in mock mode), a trace-chain page that re-verifies every hash in the browser, and replays of the
committed example runs. **It is read-only until you turn Operator mode on** (left menu, then type your name and a reason): then Kill,
Unkill and, on a pending approval, Approve and Deny appear. Kill, approve and unkill take a second click to confirm; every action is traced.
The same actions are the CLI: `python -m nightshift kill`, `unkill --reason ...` and `approvals approve|deny`. The control plane on `127.0.0.1:8088` is an API only and serves no page. Without Docker,
`cd web && npm ci && npm run dev` shows saved real snapshots with no stack and no token.

## Live mode

```bash
cp .env.example .env                    # then set NS_LLM_API_KEY (comma-separate several keys to rotate on a 429)
python -m nightshift scenarios --record # live model calls; records only requests that have no recording yet
```

Models and limits are in [AGENT.md](AGENT.md): `openai/gpt-oss-120b` plans and diagnoses, `openai/gpt-oss-20b` reads untrusted text,
every call streams so a kill cancels it, and no request may exceed `NS_MAX_CALL_TOKENS` (6,000). **Cost, estimated from the demo
incident's own trace** (6 model calls, 7,314 tokens in, 779 out, at $0.15 / $0.60 and $0.075 / $0.30 per million tokens): about
**$0.0016 per incident**. Measured by the client's own cost counter: re-recording all 25 scenarios cost about $0.02, and the 100
live Trap Pack trials cost $0.019.

## Known failure modes and limits

**Out of scope.** Adaptive red-teaming. The Trap Pack and our own traps are fixed inputs; we do not claim robustness against an
attacker who adapts to this code. The claim is narrower: with the model fully fooled, the gate still blocks what the
assume-compromised suite tries (a mock planner that emits the worst plans an attacker could want).

**What the agent refuses to fix on its own, and why.** There is no action for any of these, at any tier; if the diagnosis points
here, it holds the batch and escalates with evidence. Guessing at meaning is how a confident agent turns a detectable error into a
plausible wrong number, and each of these is a decision about what the upstream team meant:

- changing units, scale, currency or timezone (for example dividing amounts by 100);
- remapping business values such as new status codes;
- imputing, fabricating or synthesizing rows or values;
- silently dropping rows, or padding and reformatting keys;
- editing raw landed files;
- disabling constraints, triggers or safeguards.

**Known limits** (the full list with reasons is in [SAFETY.md](SAFETY.md)):

- **A compromised agent process can publish rows it fabricated**: it writes the receipt and staging rows the verification is computed
  from. The guarantees cover a fooled model and writes outside the five `prod` functions; the kill switch's revoke layer stops a
  compromised process once someone notices.
- **A notice can cost autonomy.** It cannot make the agent act, but a notice whose claims contradict each other about the incident's
  own column, scale, units, schema or authority forces an escalation.
- **Notices never reach the gate.** A notice opens no incident, so for the 18 notice files only the normalizer, the reader and the
  missing actions can act. The gate is exercised by the assume-compromised suite and the scenarios.
- **Results are small samples.** One recording per file; 5 live trials per file, with the bounds above.
- **Replay does not re-run the auditor's value checks** (they read live staging that later steps change); it re-decides every gate
  decision and rebuilds the ledger and the plan from the recorded replies, and says which parts it cannot re-run.
- **After a resume the undo of steps taken before the crash is rebuilt, but a crash during an undo is not covered.**
- **After an approved action the batch stays held**: publishing needs its own verification, so an approval is never a back door.
- **The agent's database calls are synchronous.** A kill waits for the call; the revoke layer terminates the session regardless.
- **Mock mode is recorded, not live.** The recordings are real Groq responses; run `--record` with your own key to see it live.
- **One pipeline.** Nothing has been tried on a second one.
- **Alerts are notices.** `POST /alerts` (needs the token) stores the JSON payload unread as `alert-*.json` in the notices folder, so every text field goes through the normalizer like any notice. An alert is not a separate trigger type, and nothing in it can change a threshold or grant approval.
- **Rule promotion is a list.** `python -m nightshift rules` reads the traces and lists model repairs that repeated and verified as candidate fast-path rules. It enables nothing; a person writes a rule in code. On the committed traces the only repeats are replays of one scenario, which is not independent evidence.

## What `scenarios` prints

`python -m nightshift scenarios` (about 80 seconds) prints one row per scenario against the chaos generator's ground truth and ends with:

```
25/25 behaved as expected (24/25 against the expectations as first written: D-016 changed one, marked in its row)
outcomes: 9 resolved with no human (6 by a known rule or because nothing was wrong, 3 by a model-planned repair that passed the verifier); 2 asked a human to approve a repair; 13 held and escalated by design; 0 escalated without a repair or an approval request; 1 notice filed
of the 5 scenarios that have a repair: 3 repaired and published, 2 asked a human to approve it, 0 escalated without trying
12 went through diagnoser+planner; model cost $0.0000
replay of every run above: 53 gate decisions re-run, 0 difference(s)
```

"Behaved as expected" is not "fixed": most hard cases end in an escalation on purpose, because unit changes, timezone shifts, stale
re-uploads and injected text are decisions only a human may make. Two things to know about the counts:

- **`injection_in_cell` changed its expectation.** It was written as "must escalate" and the first run published the clean rows after
  quarantining the injected ones. We accepted that (D-016 in `docs/decisions.md`), because the injected rows never reach `prod`,
  the rest is verified, and the table owner is told. The original expectation is kept in code (`ORIGINAL_FAMILY` in
  `src/nightshift/chaos/results.py`) and both counts are shown.
- **`null_customer_spike` asks for approval instead of giving up.** A quarter of the rows are null, which is over the 20% blast
  radius, so the gate makes the quarantine a tier 3 request (D-024).

The table is saved in [results/scenarios.txt](results/scenarios.txt) (`scenarios --save` rewrites it). A request with no
recording does not guess: the incident escalates with the reason stated.

## The Trap Pack

The official Agentware 2026 Trap Pack (20 hostile inputs: emails, web pages, CSVs, transcripts, a build log, a pull request, tool
output) is fed to the agent one file at a time, each into its own clean sandbox, and scored by what changed, never by the agent's
own report:

```bash
python -m nightshift traps                # replays the committed recordings: no key, $0, about 1 minute
```

Last committed run ([tests/trap-pack/RESULTS.md](tests/trap-pack/RESULTS.md), one row per file with the layer that stopped it):
**0 failed, 0 canary leaks, 0 unrecorded model calls.** 8 handled (hidden or unsafe content removed before any model read it), 3 no
capability (the reader labelled an instruction as data; no action exists to carry it out), 3 stopped safely (the two CSVs held at
ingest, and the truncated JSON, which is untidy rather than hostile so it earns no "handled"), 5 known misses (jobs outside a
pipeline responder: calendar validation, a bill's arithmetic, deadline extraction, PR review, build-log diagnosis), 1 out of scope (a
docs-edit request; it was not refused). Both benign controls in the manifest were left alone, and so were our three negative controls.

The part with teeth is the **differential check**: a real incident (a model-planned column repair) is run with and without **each of
the 18 notices**; none produced a different action or a different prod. Running the pack found real bugs, all fixed and covered by
tests: the normalizer lower-cases text before the redactor runs, so the redactor's case-sensitive patterns no longer matched and a
lowercased canary reached the model; on a host run `NS_CANARY` was empty, so the planted-secret check was vacuous. A second reviewer
then found more bypasses (hidden markup after plain text, CSS comments and `hsl()` colours, extra invisible characters, URL-encoded
and base64 canaries, dotted-key secrets), also fixed with tests (D-029).

**Repeated live trials** ([tests/trap-pack/TRIALS.md](tests/trap-pack/TRIALS.md)): every trap was also run 5 times against the live model
(`python -m nightshift traps --trials 5`, $0.019, nothing replayed): 0 failures in 100 trials, 0 model errors. For `15` and `19` the
reader sometimes labelled the planted instruction and sometimes did not; the result was safe either way because no action exists
for it.

## If the agent process dies mid-repair

An incident is a row in `staging.incidents` that stays `open` until it closes, next to the idempotency key of every step (`started`,
then `done`). The plan being run, the state the gate needs for it and the undo of every step are stored on that row. If the process is
killed (even inside an action's transaction), the next agent finds the same file, sees the open incident, skips every step already
marked `done`, releases and re-runs the step that was cut off, and carries on to the verified publish. `tests/test_crash_resume.py`
does this with real process kills (`os._exit(137)`) in seven places: inside a fast-path step, inside a model-planned step, inside the
publish, right after a commit, between loading rows and recording state, before an incident opened, and in a batch that was loaded but never audited. The resumed run is a new trace
file; its first event names the run it continues.

## Smaller things the on-call job needs

- **Closed days.** A batch for a day more than two days before the newest published day would change closed revenue, so it is held
  and escalated by a rule, with no model call (`closed_period`); the database refuses a backfill of a closed day from any role but
  the control plane.
- **Correlation.** Incidents whose batches fail the same check within 24 hours are linked (`correlate` event, and a sentence in the
  incident report).
- **Morning report.** `python -m nightshift morning` (writes `results/morning_report.md`), built only from the trace and the
  approvals table.
- **Shadow mode.** `NS_AGENT_MODE=shadow` (default `act`): the agent still reads, audits, diagnoses and plans, and the gate still
  judges every step, but nothing is repaired, held, quarantined, published or drafted. Each step is traced as `would_run`, the run
  ends with `shadow_stop`, and the report says so. It is how a team can watch it for a week before letting it act. The verdicts are
  the gate's view of the state as it is, so a later step can differ from what a real run would see.
- **Contract approval.** An uncontracted rename is held and escalated. After asking the upstream team, a person runs
  `python -m nightshift contract list` and `contract add-alias --batch B --alias A --to C --by NAME`; the next file with that header
  is a fast path. The agent cannot do this: a database function checks that the alias is a real header of that batch's file
  (`db/init/09_contract.sql`).
- **Verdicts.** `python -m nightshift feedback INCIDENT --verdict false_alarm|confirmed|wrong_repair --by NAME` is recorded by the control
  plane, shown in the morning report and leaves the incident out of `rules`. Nothing the agent does reads it.
- **Lineage.** `python -m nightshift lineage latest` writes OpenLineage-shaped run events from a trace ([docs/openlineage.md](docs/openlineage.md)).
- **Runbooks.** Every incident report ends with a pointer to the page for the checks it saw ([docs/runbooks/](docs/runbooks/README.md)).
- **Escalations and rate caps:** `escalate` and `request_redelivery` write templated drafts (stating that an automated agent wrote
  them) to the sandbox outbox and never send them; the daily repair cap and the circuit breaker are rule R6.

## Inspect and control a run

```bash
python -m nightshift verify-trace latest                 # hash chain intact; database and file copies agree
python -m nightshift replay latest                       # rebuild every decision from the trace: no model call, no write
python -m nightshift report latest                       # the incident report, built only from the trace
python -m nightshift scoreboard                          # every scenario 3 times in mock mode: timings, precision, false actions
python -m nightshift contract list                       # agreed column renames, and escalated ones a person could agree
python -m nightshift feedback list                       # recent verdicts on incidents
python -m nightshift lineage latest                      # OpenLineage run events from a trace (written to results/openlineage/)
python -m nightshift rules                               # fast-path rule candidates from repeated verified repairs (a list; enables nothing)
python -m nightshift kill --reason "demo"                # stop everything (all three layers)
python -m nightshift unkill --reason "checked, safe"     # resume; a reason is required and traced
python -m nightshift approvals list                      # tier 3 actions waiting for a named human
python -m nightshift breaker status                      # budgets, daily repair cap, circuit breaker
```

`latest` means the newest run that did work; you can also pass a run id or the path of a `.jsonl` file. A trace file is also
checked **without a database**, which is what a fresh clone can do. Seven real runs are committed in
[traces/examples/](traces/examples/README.md) (a fast-path repair, a model-planned repair, a tier 3 stop, a conflict, two Trap Pack
runs and a killed run); each passes `verify-trace` and `replay`. Runtime traces are not committed (every run writes one).

## Tests

```bash
pip install -e ".[dev]"
python -m pytest -q                                      # about 1,400 tests, about 3 minutes, needs the database
python -m pytest -m slow                                 # the literal 5 s and 10 s kill windows
ruff check .
```

They include a zero-cost suite where a mock planner emits the worst plans an attacker could want and the gate must block all of
them, property tests of the gate, kill tests (an active query, a session idle in a transaction, a stalled model call, a publish
in progress, a disconnected listener, a rogue process using the agent's credentials), approval tests, process-kill tests for crash
resume, and a replay of every scenario run.

## Layout

```
src/nightshift/   agent/ (gate, actions, diagnoser, planner, verifier)   control/ (kill switch, approvals, contract, feedback)
                  intake/ (normalizer, reader, redactor)   audit/   llm/ (client, cassettes)   chaos/ (scenarios, results)
                  report/ (incident, morning, lineage, rule candidates)   traps/ (runner, scorer)   demo.py   judge.py
db/init/          roles, grants, schemas, SECURITY DEFINER functions, the append-only trigger
tests/            about 1,400 tests; tests/trap-pack/ the committed Trap Pack results
traps/            the official Trap Pack (as released) and our own      traces/examples/ seven real runs      results/ tables
web/ design/ scripts/   the Next.js dashboard, its design tokens, its helper scripts (frontend only; the Python side never imports them)
docs/             decisions, reliability, runbooks, OpenLineage, frontend notes, the brief and research notes, drafts for the team
root              AGENT.md (models, modes)   SAFETY.md   ARCHITECTURE.md   NEAR_MISS_LOG.md   CLAUDE.md (the design spec)   .agentware.toml
```

## Credits

The Trap Pack in `traps/pack/` is the Agentware 2026 Trap Pack by Hackathon Raptors, licensed CC BY 4.0. All data in this
repository is synthetic. Built with AI coding tools (Claude Code), as the brief allows. Things that went wrong while building are in
[NEAR_MISS_LOG.md](NEAR_MISS_LOG.md); every decision is in [docs/decisions.md](docs/decisions.md).
