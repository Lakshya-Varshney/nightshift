> **Status (2026-11-30):** this was the plan. It was carried out in pull request #1 (merge commit `fca75fc`). The snapshots were committed after the scan, the evidence was re-synced to all seven example runs, and `.claude/`, `.mcp.json`, the planning files and the screenshots were kept out of `main` and are now in `.gitignore`.

# Merge handoff: `frontend-v2` into `main`

Prepared 2026-11-30 from a read-only inspection. No code was changed, nothing was pushed or merged, and the Docker stack was not touched. Every number below is real command output from this inspection; the commands are given so you can re-run them.

## 1. Where the branch stands

`git fetch origin`, then `git rev-list --left-right --count origin/main...frontend-v2` gave **4 behind, 9 ahead**. Merge base: `492828f`.

The 9 commits ahead, newest first: `afb895f` playwright: 1 retry, 1 worker for full runs · `737353b` trace chain, no-video rule · `85d5bb6` remove videos · `f958e0f` trace chain with verified hashes and tamper demo · `ffbbf95` trace chain, verification, tamper demo · `3753c35` dashboard, favicon, small fixes · `5a17d77` engagement pass: incident timeline, replay · `7621a25` app shell, data layer, five routes · `6d3be02` frontend spike, real shapes, design corrections.

The 4 commits on `origin/main` that the branch lacks: `374b9eb` POST /alerts, rule candidates · `3bb40f8` reliability sweep · `b07e412` Phase 6 demo mode, new example traces, docs pass · `83284cd` Review 2 group D.

**Changed files, grouped by folder** (`git diff --name-only origin/main...frontend-v2`, 188 files, +20,838 lines, **no deletions and no modified backend files**):

| Folder | Files |
| --- | --- |
| `web/` | 86 (56 in `src/`, 14 in `tests/`, 6 in `public/`, the rest config: `package.json`, `package-lock.json`, `next.config.ts`, `playwright.config.ts`, `eslint.config.mjs`, `tsconfig.json`, `components.json`, `.gitignore`, `README.md`, `AGENTS.md`) |
| `docs/` | 70, all in `docs/frontend/` (64 screenshots, 1.8 MB; 6 documents) |
| `scripts/` | 15, all new `.mjs`, `.cjs` and `.ps1` frontend scripts |
| `design/` | 8 |
| `.claude/` | 4 |
| repo root | 5 |

**Every file outside `web/`, `design/`, `docs/frontend/` and `scripts/`:**

| Status | File | What it is |
| --- | --- | --- |
| M | `CLAUDE.md` | appends the "Frontend v2 rules (NightShift)" section at the end (14 lines); nothing above it changed |
| M | `.gitignore` | adds `web/public/snapshots/` and `web/snapshots/` (snapshots stay ignored until scanned) |
| A | `.mcp.json` | Claude Code MCP servers: playwright, context7, shadcn, each via `cmd /c npx`, unpinned (`@latest`) |
| A | `.claude/agents/a11y-auditor.md`, `design-critic.md`, `qa-browser.md` | Claude Code subagents used for frontend review |
| A | `.claude/skills/nightshift-design/SKILL.md` | Claude Code skill for frontend design rules |
| A | `AGENTWARE_FRONTEND_BLUEPRINT.md`, `AGENTWARE_CC_PROMPTS.md` | planning and prompt files (1,122 lines together) |

**Backend paths unchanged.** This command printed nothing:

```
git diff --stat origin/main...frontend-v2 -- src tests db docker-compose.yml '*Dockerfile*' 'docker*' pyproject.toml .env.example traces traps
```

So `src/`, `tests/` (the Python suite), `db/` (schema, functions and migrations live in `db/init/`), Docker and compose files, `pyproject.toml`, `.env.example`, `traces/` and `traps/` are identical to the merge base on this branch.

**Predicted conflicts.** `git merge-tree --write-tree --name-only origin/main frontend-v2` exited 0 with tree `4b0e39a`: **no textual conflicts**. The only file both sides changed is `CLAUDE.md`: `main` edits it in the middle, and the branch only appends at the end, so the two merge cleanly.

**Two non-textual problems the merge will surface** (both checked by reading the code, not by running the merged tree):

1. **`web/snapshots/` is gitignored and not committed.** Snapshot mode and every `snapshot`-project test read `web/snapshots/*.json` (`web/tests/helpers.ts:15`). A fresh clone therefore has no snapshots, and snapshot mode and those tests cannot run until snapshots are captured (live stack plus token) or committed. The local copies scan clean with `node scripts/capture-snapshots.mjs scan web/snapshots` ("scan clean", exit 0), but committing them is a decision for the owner (plan decision 3, `docs/frontend/01-nightshift-plan.md` line 25), not something done here.
2. **`main` adds three example traces** (`traces/examples/run-20261129T162513Z-028c4d.jsonl`, `run-20261129T162523Z-c80bd4.jsonl`, `run-20261129T171523Z-fde10e.jsonl`) and edits `traces/examples/README.md`. After the merge:
   - The replay index, the tool-usage chart and the Console's evidence count read `traces/examples/` directly, so they will show **7** runs. Their tests compute the expected values from the same folder, so they should adapt.
   - The Trace Chain page reads the evidence copies in `web/public/evidence/`, which hold **4** runs and are only refreshed by `node scripts/sync-evidence.mjs`. Without a re-sync, Trace Chain shows 4 runs while the Console shows 7. That is visible but not a test failure.
   - **If** `sync-evidence.mjs` is re-run, `web/tests/snapshot-chain.spec.ts` will fail its hard-coded expectations `files.length === 4` and `totalEvents === 99` (around line 43). Updating those means editing a test, and the evidence copies would change: that needs the owner's decision.

## 2. What should and should not go to `main` (nothing was deleted; this is a list)

**Must go:**

| Item | Why |
| --- | --- |
| `web/` (all) | the frontend itself, its tests and its config; build outputs (`.next*`) and `node_modules` are not tracked |
| `web/public/evidence/` | byte-for-byte copies of `traces/examples` plus a manifest with head hashes; Trace Chain serves them statically and the tamper demo compares against them, so they are needed even though they are duplicates |
| `design/` | tokens and identity the code and the design rules depend on (`tokens.css`, `tokens.ts`, `identity.md`, `motion.md`, `components.md`, `contrast.mjs`) |
| `docs/frontend/00-audit.md`, `01-nightshift-plan.md`, `02-architecture.md`, `verify-trace-result.md`, this file | the audit, the "Blocked" list, the architecture and the verification evidence a reviewer needs |
| `scripts/block-network.cjs` | the offline test run depends on it |
| `scripts/capture-snapshots.mjs` | the only way to make snapshots, and the secret scan for them |
| `scripts/check-frontend.mjs` | the source and bundle safety scan |
| `scripts/start-frontend-demo.ps1`, `scripts/start-fixture-demo.ps1` | documented start commands (the full run uses the first for the `prod` project) |
| `scripts/sync-evidence.mjs`, `verify-evidence.mjs`, `verify-canonical-parity.mjs` | make and check the evidence copies; the parity script proves the browser hash code matches the Python canonical JSON |
| `scripts/generate-icons.mjs` | regenerates the committed icons from the tokens |
| `CLAUDE.md` frontend section | the rules the frontend was built under; append-only |
| `.gitignore` additions | keep unscanned snapshots out of git until scanned |

**Recommend NOT to `main`, or the team decides:**

| Item | Why |
| --- | --- |
| `AGENTWARE_FRONTEND_BLUEPRINT.md` | planning-only; its decisions now live in `docs/frontend/01-nightshift-plan.md` and `02-architecture.md` |
| `AGENTWARE_CC_PROMPTS.md` | prompts for a coding agent, not product documentation; clutters the repo root judges see first |
| `.mcp.json` | developer tooling only, and it pulls three unpinned `@latest` npx packages; keep it off `main`, or pin the versions if the team wants it |
| `.claude/agents/*`, `.claude/skills/nightshift-design/` | Claude Code helpers for frontend work; harmless, but tooling rather than product: team decision |
| `docs/frontend/screenshots/` (64 files, 1.8 MB) | review evidence, not duplicates; keep a small curated set if the README links them, otherwise optional |
| `docs/frontend/02-spike-result.md`, `docs/frontend/icon-preview.html` | spike notes and a static icon preview; historical, optional |
| `scripts/screenshot-*.mjs` (7 files) | screenshot tools for the critique loop; dev-only, optional |

## 3. The frontend in one paragraph

A Next.js 16 app in `web/` (React 19, Tailwind, TanStack Query, zustand, zod) with six routes: `/` dashboard, `/console` incident timeline and replay, `/trace` hash chain with in-browser verification and a tamper demonstration on a copy, `/gate` gate decisions with rule ids, `/safety`, `/report`. It only **reads** the control plane's existing `GET /api/state` and `GET /api/events` (SSE) through a same-origin proxy (`/ns/*` to `http://127.0.0.1:8088`, `web/next.config.ts:31`). It shows no value that is not in a real response or a captured copy of one, and links each value to its trace event id, hash and rule id where they exist. **There are no write controls:** approve, deny, kill and unkill are not built, because their response shapes were never observed (`docs/frontend/02-architecture.md:63`). Operator mode exists as a toggle and banner only. The old `dashboard.html` at `GET /` of the control service is unchanged and remains the place with approve, deny and kill buttons.

**The backend was never modified on this branch.** The empty diff in section 1 is the proof.

## 4. How to run it

Prerequisites: Node 24 (tested with v24.21.0), `npm ci` in `web/`, and for live mode the stack (`docker compose up -d --wait` from the repo root).

| Mode | Command (from the repo root, PowerShell) | URL |
| --- | --- | --- |
| Snapshot (no stack, no token; needs `web/snapshots/`, see section 1) | `powershell -File scripts/start-frontend-demo.ps1 -Mode snapshot` | `http://localhost:3000/?snapshot=incident` (also `?snapshot=empty`, `?snapshot=live`) |
| Live (stack running) | `powershell -File scripts/start-frontend-demo.ps1 -Mode live` | `http://localhost:3000/` |
| Stop | `powershell -File scripts/start-frontend-demo.ps1 -Stop` | |

The script builds the production bundle (`next build`, then `next start`); `-SkipBuild` reuses the last build and `-Port` changes the port. Development servers: `cd web; $env:NEXT_PUBLIC_DATA_MODE="snapshot"; npx next dev -p 3200`. The data mode is fixed at build time, so each mode needs its own build or dev server.

**Token handling:** the control service prints a token link once in its log (`docker compose logs control`), and `NS_CONTROL_TOKEN` pins it. Paste the token into the page's token box. It is kept in memory only, sent only as the `X-NightShift-Token` header (and `?token=` for the SSE stream, as the backend requires), never written to disk, a snapshot or a URL the app builds, and a reload forgets it. Tests read it from `NS_TEST_TOKEN` or a file named by `NS_TEST_TOKEN_FILE`. Never commit it.

**Ports used by the tests:** 3200 (snapshot dev), 3201 (live dev), 3202 (fixture dev), 8099 (fixture control plane), 3300 (production build for the `prod` project), 8088 (the real control service).

**Memory:** the full Playwright run starts three Next dev servers, a production server and Chromium next to the Docker stack. On a 5.9 GB machine with about 0.6 GB free, page loads stalled under load (`ERR_INSUFFICIENT_RESOURCES`, a 6.6-minute `page.goto` hang, a proxy "socket hang up"), each time on a different test, and every one of those tests passed when re-run alone. Close other applications first; 8 GB or more of RAM is advisable.

## 5. Tests and expected results

From `web/`, with the stack running and the token in a file:

```powershell
npm ci
npm run lint
npm run build
node ../scripts/check-frontend.mjs
node ../scripts/capture-snapshots.mjs scan snapshots
powershell -File ../scripts/start-frontend-demo.ps1 -Mode snapshot -Port 3300   # the prod project needs a production server on 3300
$env:NS_TEST_TOKEN_FILE="C:\path\to\token.txt"; $env:NEXT_TELEMETRY_DISABLED="1"
$env:NODE_OPTIONS='--require "<repo>/scripts/block-network.cjs"'                  # refuses non-loopback network: an offline run
npx playwright test --reporter=list
```

`web/playwright.config.ts` uses **`workers: 1` and `retries: 1`**. A test that passes only on its retry is reported as **flaky**, not hidden: report flaky tests as such.

**Last real results on this branch, before the merge with the new `main`:**
- full suite, 106 tests, all four projects together, offline: **105 passed, 1 failed** (`snapshot-timeline.spec.ts:177`, a `page.goto` timeout under memory pressure). That run was before `retries: 1` was added.
- an earlier full run: **103 passed, 3 failed**, the same kind of failure, different tests.
- each of those 4 failing tests re-run alone: **passed**.
- `node scripts/check-frontend.mjs`: "frontend check passed". `node scripts/capture-snapshots.mjs scan web/snapshots`: "scan clean".
- Live-project tests are **skipped with a message** when no token is given; they are not passed silently.

**Expected after the merge:** the same 106 tests. All should pass or be flaky only if the machine has enough free RAM and snapshots exist. Whether `main`'s three extra traces change any expectation is **not verified** (section 1, problem 2).

## 6. Known limits and unverified items

- No write controls (approve, deny, kill, unkill) in the new frontend; use `dashboard.html` or the CLI.
- Live trace events carry no `hash` or `prev_hash` (backend `event_json` omits them), so the chain view verifies the saved `traces/examples` copies, not live events. That and the other "Blocked" items are listed in `docs/frontend/00-audit.md` section 8.
- In-browser chain verification is labelled as a browser check; `python -m nightshift verify-trace` is the authoritative one.
- Snapshot mode needs `web/snapshots/`, which is not in git (section 1).
- **Not verified in this inspection:** the merged tree was not built or tested; `python -m nightshift check-secrets` could not run on this host (Python 3.14 without the package installed: "No module named nightshift"); the full suite has not yet been run with `retries: 1`; whether the 4 full-run failures are caused by memory pressure is an inference from the evidence, not proven; Linux or macOS were never tried.

## 7. Prompt for the teammate's Claude Code

Paste this as-is:

```text
You are merging the NightShift frontend branch `frontend-v2` into `main` through a pull request. Read CLAUDE.md first, including
its final "Frontend v2 rules" section, and docs/frontend/MERGE_HANDOFF.md on the branch. Rules for this task:
- Never change backend behaviour: nothing under src/, tests/ (the Python suite), db/, Docker or compose files, pyproject.toml,
  .env.example, traces/ or traps/. If a conflict touches those, take main's version unchanged.
- Never push to main directly and never merge the PR yourself; open it and report.
- Never commit secrets, a control-plane token, .env files or web/snapshots/ unless the owner said so in writing.
- No videos or GIFs. Report real command output only; say plainly what you did not run.

1. Prepare
   git fetch origin
   git status            (must be clean; if not, stop and report)
   git switch frontend-v2
   git pull --ff-only origin frontend-v2      (if the branch is not on origin, ask the owner to push it, then stop)
   git rev-parse HEAD     (write this down as ROLLBACK_BRANCH_HEAD)
   git rev-parse origin/main   (write this down as ROLLBACK_MAIN_HEAD)

2. Prove the backend is untouched (both must print nothing):
   git diff --stat origin/main...frontend-v2 -- src tests db docker-compose.yml "*Dockerfile*" "docker*" pyproject.toml .env.example traces traps
   git diff --name-status origin/main...frontend-v2 | findstr /V /R "web/ design/ docs/frontend/ scripts/ .claude/ CLAUDE.md .gitignore .mcp.json AGENTWARE_"
   (on bash use: grep -vE '(web|design|docs/frontend|scripts|\.claude)/|CLAUDE\.md|\.gitignore|\.mcp\.json|AGENTWARE_')
   If either prints a backend file, stop and report.

3. Merge main into a work branch (never into main itself)
   git switch -c merge/frontend-v2-into-main frontend-v2
   git merge --no-ff origin/main
   Expected: no conflicts (git merge-tree predicted none; CLAUDE.md merges because the branch only appends).
   If there is a conflict: keep main's side for any backend or non-frontend file, keep both sides in CLAUDE.md (main's text plus
   the appended "Frontend v2 rules" section), and keep the branch's side only inside web/, design/, docs/frontend/, scripts/.
   Re-run step 2 against the merge result: git diff --stat origin/main -- src tests db docker-compose.yml pyproject.toml .env.example traps
   must print nothing.

4. Owner decisions to ask about BEFORE committing anything extra (do not decide them yourself):
   a. AGENTWARE_FRONTEND_BLUEPRINT.md, AGENTWARE_CC_PROMPTS.md, .mcp.json, .claude/: keep out of main? (handoff section 2)
   b. web/snapshots/ is gitignored: commit the scanned snapshots, or capture fresh ones? Snapshot mode and tests need them.
   c. main adds 3 traces to traces/examples. Re-running scripts/sync-evidence.mjs makes web/tests/snapshot-chain.spec.ts fail its
      hard-coded 4 runs / 99 events. Leave evidence at 4 runs, or re-sync and update that test?
   Apply only what the owner answers, as separate commits on the work branch.

5. Checks (from web/; the machine needs several GB of free RAM: close other apps)
   npm ci
   npm run lint
   npm run build
   node ../scripts/check-frontend.mjs
   node ../scripts/capture-snapshots.mjs scan snapshots        (if web/snapshots exists)
   python -m nightshift check-secrets                          (from the repo root; needs `pip install -e .`)
   docker compose up -d --wait                                 (from the repo root; only if the stack is not already up; do not
                                                                reset, reseed or stop it)
   powershell -File ../scripts/start-frontend-demo.ps1 -Mode snapshot -Port 3300
   Put the control token in a file outside the repo, then:
   $env:NS_TEST_TOKEN_FILE="<that file>"; $env:NEXT_TELEMETRY_DISABLED="1"
   $env:NODE_OPTIONS='--require "<repo>/scripts/block-network.cjs"'
   npx playwright test --reporter=list
   powershell -File ../scripts/start-frontend-demo.ps1 -Stop
   The config uses workers: 1 and retries: 1. Report passed, failed, FLAKY and skipped counts separately and name every flaky or
   failed test. Expected: 106 tests; live tests skip if no token. A failure that is a page.goto timeout or ERR_INSUFFICIENT_RESOURCES
   is likely memory pressure: re-run that one test alone and report both results. Fix only frontend or frontend-test problems, in
   web/ only, and only if the owner agrees.
   Also run the backend suite once to show it is unaffected: pytest -q (from the repo root, stack up). Report its real result.

6. Pull request
   git push -u origin merge/frontend-v2-into-main
   gh pr create --base main --head merge/frontend-v2-into-main --title "Frontend v2 (web/): read-only dashboard, console, trace chain"
   Body: what the frontend is, the empty backend diff from step 2, the test counts from step 5 (with flaky tests named), the owner's
   decisions from step 4, and the unverified items. Do not merge it.

7. Report: ROLLBACK heads, the PR URL, every command's real result, and anything not run.

Rollback, if anything fails:
- Before pushing: git merge --abort (mid-merge), or git switch frontend-v2 and git branch -D merge/frontend-v2-into-main.
  frontend-v2 and main are untouched by steps 1 to 5.
- After pushing, before merge: close the PR (gh pr close <number>) and delete the remote work branch
  (git push origin --delete merge/frontend-v2-into-main).
- After the owner merges the PR, if main breaks: open a revert PR, do not force-push main:
  git switch -c revert/frontend-v2 origin/main; git revert -m 1 <merge commit sha>; push and open a PR.
- Stop any frontend server you started (scripts/start-frontend-demo.ps1 -Stop; free ports 3200, 3201, 3202, 3300, 8099). Never
  stop, reset or reseed the Docker stack as part of a rollback.
```
