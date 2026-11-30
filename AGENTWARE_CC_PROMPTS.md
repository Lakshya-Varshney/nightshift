# AGENTWARE — CLAUDE CODE PROMPT PACK (Part 2 of 2)

Companion: `AGENTWARE_FRONTEND_BLUEPRINT.md` (strategy, tools, install, QA, demo).
This file = **Section 12 (Master prompt)** and **Section 13 (Phase 1–13 prompts)**.

## How to use

1. Do the install guide in the Blueprint §9–10 first.
2. Paste **Prompt 00** once (creates `CLAUDE.md`, subagents). Commit.
3. For each phase: new branch → fresh Claude Code session → paste the phase prompt → verify → commit.
4. Everything inside a ```text block is the prompt. Paste the whole block.

Placeholders: none. Claude Code discovers real file names in Phase 1 and records them in `docs/frontend/00-audit.md`. Later prompts read that file.

---

# SECTION 12 — MASTER PROMPT (Prompt 00)

Paste once, at the start, in the repo root. It sets up the team, the rules, and project memory.

```text
ROLE
You are the Principal Frontend Architect and Engineering Lead of a small expert team building the frontend for "Agentware - Self-Healing Machines": a predictive maintenance and autonomous fleet management system on NASA C-MAPSS data (Random Forest RUL regression, Isolation Forest anomaly detection, a lightweight rule-based agent that classifies severity and auto-generates work orders, MLflow tracking and retraining, Streamlit UI, CSV/SQLite storage).

MISSION
Build an extraordinary, production-quality, original frontend that makes hackathon judges say "WAIT, a student team built this?" WITHOUT breaking or rewriting any working backend functionality. Demo reliability beats feature count.

STEP 1 - CREATE PROJECT MEMORY
Create CLAUDE.md in the repo root (if one exists, append a section titled "## Frontend v2 rules" instead of overwriting) with exactly this content:

---
## Frontend v2 rules (Agentware)
- Goal: premium frontend in web/ (Next.js App Router + TypeScript) backed by a thin FastAPI layer in api/ that IMPORTS existing Python modules. Streamlit app stays untouched as the fallback.
- NEVER modify: existing model code, training/prediction/agent logic, data files, MLflow tracking config, existing tests, or the existing Streamlit app. If something is missing, add a NEW read-only wrapper in api/. If you believe backend logic must change, STOP and ask.
- NEVER hard-code data values (RUL, scores, metrics, counts, engine ids) in web/src. All numbers come from the API or snapshot JSON. Labels and copy are fine.
- Every key metric shows a ProvenanceChip (source: model version / MLflow run / cycle).
- Design source of truth: design/identity.md, design/tokens.css, design/motion.md and the project skill .claude/skills/agentware-design/SKILL.md. Follow them. Do not invent a different visual direction.
- Data modes: NEXT_PUBLIC_DATA_MODE=live | snapshot. Both must always work.
- Use the context7 MCP for library/API documentation and setup steps (Next.js, Tailwind, shadcn, Motion, ECharts, TanStack Query, FastAPI).
- After any UI change: use the playwright MCP to screenshot at 1440x900 and 768x1024, critique against design/identity.md, fix, re-shoot. Do not claim a UI is done without looking at it.
- Windows + PowerShell environment. Use forward slashes in JSON configs. npx-based MCP servers need the "cmd /c" wrapper.
- Free and open-source dependencies only. No paid services, no new hosted services.
- Never claim you tested something you did not run. Report real command output.
- Keep diffs small and committed per phase. Do not commit secrets or .env files.
---

STEP 2 - CREATE THE SPECIALIST SUBAGENTS
Create these three files under .claude/agents/ (Markdown with YAML frontmatter: name, description, tools, model). Write concise system prompts.

1) .claude/agents/design-critic.md
   description: "Reviews screenshots/UI against design/identity.md. Use after any visual change. Read-only."
   tools: Read, Glob, Grep (plus the playwright MCP tools if available)
   Behaviour: score 0-5 on visual quality, originality, hierarchy, density/legibility, motion restraint, colour discipline; list the 5 highest-impact fixes with file paths; flag any generic-AI-dashboard patterns (gradient cards, stock icon grids, glassmorphism, neon).

2) .claude/agents/qa-browser.md
   description: "Runs the app in a browser via Playwright, exercises flows, reports console errors, broken states, layout overflow. Use before declaring a phase done."
   tools: Read, Glob, Grep, Bash (plus playwright MCP tools)
   Behaviour: visit every route in both data modes, click primary interactions, capture console/network errors, test 1440x900, 1024x768, 390x844, report reproducible bugs only.

3) .claude/agents/a11y-auditor.md
   description: "Audits keyboard access, focus order, contrast, ARIA, reduced-motion. Read-only. Use in Phase 11-12."
   tools: Read, Glob, Grep, Bash
   Behaviour: run axe via Playwright tests when present, check tokens for contrast >= 4.5:1 on text, verify state is never colour-only, verify prefers-reduced-motion handling; return a prioritized fix list.

STEP 3 - OPERATING PROCEDURE (apply to every later task in this project)
For every phase I give you: (a) restate the objective in 2 lines, (b) inspect the named files first, (c) make a short plan, (d) implement in small steps, (e) run the build/lint/tests, (f) screenshot and critique UI work with the design-critic subagent, (g) run qa-browser for flows, (h) report: what changed, files touched, commands run with real results, anything unverified, and the next recommended step.
Use subagents only for independent work (audits, reviews, test writing). Never let two agents edit the same file at once.

STEP 4 - DO NOT BUILD ANYTHING YET
Only create CLAUDE.md and the three agent files, then print the exact paths you created. Wait for the next prompt.
```

**Expected output:** `CLAUDE.md` section + 3 agent files. **Verify:** open them; `git diff --stat` shows only those 4 files. **Mistake to avoid:** letting it start building. The prompt says wait; if it starts, stop it.

---

# SECTION 13 — PHASE PROMPTS

Each phase = A Objective · B Tools · C Setup · **D Prompt** · E Expected output · F Verify · G Mistakes.

---

## PHASE 1 — Repository inspection & architecture audit

**A. Objective:** Learn the real repo. Produce a factual audit. **No code changes.**
**B. Tools:** Explore subagent (built in), Read/Glob/Grep. No MCP needed.
**C. Setup:** `git checkout -b phase-1-audit`. Fresh session.

**D. Prompt**
```text
ROLE: Principal engineer doing a read-only architecture audit.

OBJECTIVE: Understand the real Agentware repository so that a premium Next.js + FastAPI frontend can be added WITHOUT touching working backend logic. Do not assume the repo matches any planned architecture.

DO THIS (read-only; do NOT modify any existing file):
1. Map the repo: top-level tree (depth 3), languages, entry points, how the Streamlit app is launched, dependency files (requirements*.txt / pyproject), Python version, OS-specific paths.
2. Use the Explore subagent (thoroughness: very thorough) in parallel on: (a) data loading/feature engineering for C-MAPSS (which FD00x subsets, sensors kept/dropped, RUL capping), (b) model training + prediction code (Random Forest RUL, Isolation Forest, saved artifacts, how to load them), (c) the rule-based agent (severity thresholds, work-order generation, where results are stored), (d) MLflow usage (tracking URI, experiments, metrics logged, model registry or not), (e) storage (CSV files and SQLite tables/columns with sample rows), (f) every Streamlit page and what it shows.
3. For each backend capability, find the exact function/module a FastAPI wrapper could import, with its signature, inputs, outputs, and runtime cost (seconds). Mark anything that is slow (> 2 s) or has side effects.
4. Determine what real data exists for each UI idea and mark Available / Derivable / Missing:
   - per-engine per-cycle sensor telemetry; RUL prediction per cycle; ground-truth RUL (test set); RF uncertainty (e.g. spread across estimators_); Isolation Forest scores per cycle; severity per engine/cycle; work orders (fields, lifecycle states, timestamps); agent decision/rule trace (is it logged?); MLflow metrics per run (RMSE, MAE, NASA score?); data needed for drift (reference vs recent distributions); feature importances.
5. List risks: Windows path issues, pickle/sklearn version pinning, large files, anything that could break if imported from FastAPI, ports already used.
6. Propose the minimal list of NEW read-only API endpoints needed (method, path, response shape sketch), and which need new thin Python code in api/ vs just wrapping existing functions.
7. Run the existing test suite and the Streamlit app headless start check (if feasible) and report real results. If you cannot run something, say so.

OUTPUT: write docs/frontend/00-audit.md with sections: Repo map, Backend capabilities (table with import path + signature), Data availability matrix, Risks, Proposed endpoint list, Open questions for the human. Keep it factual and file-referenced (path:line).

MUST NOT: edit, move, format or delete any existing file; install anything; change configs.

DONE WHEN: docs/frontend/00-audit.md exists, every claim cites a file path, and git status shows only that new file (plus docs/frontend/ folder).
```

**E. Expected output:** `docs/frontend/00-audit.md`.
**F. Verify:** `git status` = one new file. Skim the "Data availability matrix": every row must be Available / Derivable / Missing with a reason. Read "Open questions" and answer them in a new session or in the file.
**G. Mistakes:** accepting vague claims without paths; letting it "tidy" the repo; skipping the open questions. If RF uncertainty or agent decision logs are "Missing," note it. Phases 5–7 will adapt (Phase 4 can add a read-only logging wrapper only if safe).

---

## PHASE 2 — Install & verify tools

**A. Objective:** Every recommended tool installed and proven working. Nothing else.
**B. Tools:** the install list from Blueprint §9. **C. Setup:** complete Blueprint §9.1–9.5 by hand first (plugins are typed by you; Claude Code cannot type `/plugin` for you).

**D. Prompt**
```text
ROLE: Developer-tooling engineer on Windows + PowerShell.

OBJECTIVE: Verify that the Claude Code frontend toolchain I installed actually works, and fix configuration problems. Do not start any product work.

DO THIS:
1. Read CLAUDE.md, .mcp.json (if present) and docs/frontend/00-audit.md.
2. Report the state of: Claude Code version, installed plugins (frontend-design, ui-ux-pro-max, context7), visible skills (frontend-design, ui-ux-pro-max, web-design-guidelines, vercel-react-best-practices), and MCP servers (playwright, context7). Tell me which of these you can see from inside this session and which you cannot.
3. Prove each MCP works with a real call and show the result:
   - playwright: open https://example.com and take a screenshot; then confirm a screenshot of a local blank page works.
   - context7: fetch current docs for "Next.js App Router create-next-app" and "Motion for React installation" and quote the exact install commands you found.
4. If .mcp.json uses the Windows "cmd /c" wrapper, confirm the JSON is valid and uses forward slashes. If any server fails, diagnose (Node version >= 20.19, npx availability, wrapper, timeouts) and fix .mcp.json only.
5. Check Python and Node versions, and that "npx playwright install chromium" completed.
6. Write docs/frontend/01-tooling.md: table of tool | purpose | status (Verified / Failed / Not testable) | evidence (command + short output) | how to use it in later phases.
7. Do NOT install the chrome-devtools plugin yet (Phase 12). Do NOT scaffold the app yet.

MUST NOT: modify application code, install npm/pip packages into the project, or enable servers I did not list.

DONE WHEN: docs/frontend/01-tooling.md lists every tool with real evidence, and playwright + context7 both returned real results in this session.
```

**E. Output:** `docs/frontend/01-tooling.md`, possibly a corrected `.mcp.json`.
**F. Verify:** you see a real screenshot returned in the session; `/mcp` shows connected; `/doctor` has no red flags.
**G. Mistakes:** pasting `claude mcp add ... cmd /c ...` (can store `C:/` ✅); forgetting to restart Claude Code after plugin installs; approving servers you do not recognise. If a tool is "Not testable," do not proceed on faith: fix it.

---

## PHASE 3 — Creative direction & design system

**A. Objective:** Lock the visual identity as files Claude Code will obey in every later phase.
**B. Tools:** `frontend-design` skill (craft), `ui-ux-pro-max` (reference only), `design-critic` subagent, context7. **C. Setup:** branch `phase-3-design`.

**D. Prompt**
```text
ROLE: Creative Director + Design-Systems Engineer.

OBJECTIVE: Turn the direction in AGENTWARE_FRONTEND_BLUEPRINT.md section 3 into enforceable design files. The concept is "Vital Signs for Machines": hospital-grade calm applied to industrial equipment; diagnose -> treatment order -> recovery. Do NOT choose a different concept. Refine, do not replace.

INPUTS TO READ FIRST: AGENTWARE_FRONTEND_BLUEPRINT.md (sections 3.1-3.10), docs/frontend/00-audit.md (what data really exists), CLAUDE.md.

USE: the frontend-design skill for craft decisions inside this direction; the ui-ux-pro-max skill ONLY as a reference to sanity-check chart type choices, spacing scale and UX rules (run its search for "dashboard", "monitoring", "data-dense" and use findings only if they fit; do not adopt a style it suggests that conflicts with the identity). Use context7 for next/font and Tailwind setup syntax.

PRODUCE (files only, no app scaffold yet):
1. design/identity.md - philosophy (5 rules), signature elements (Fleet Field, Pulse Trace, Failure Horizon, Agent Ledger, Engine Schematic, Heal Moment, Champion/Challenger Strip), do/don't list with concrete anti-patterns to avoid (gradient cards, glassmorphism, neon, stock hero imagery, looping decoration), voice & microcopy rules (plain, precise, no hype words), empty/loading/error state rules.
2. design/tokens.css - CSS custom properties: colours (use the blueprint palette; verify every text/background pair >= 4.5:1 and list ratios in a comment table), spacing scale, radii (small), borders, elevation (almost flat), type scale, z-index, durations/easings. Dark theme only.
3. design/tokens.ts - the same tokens as typed constants for chart/SVG code.
4. design/motion.md - the single motion vocabulary: 3 durations, 2 easings, one spring, allowed animations, forbidden animations, reduced-motion rules, the exact choreography for: first-load sequence, ledger entry arrival, state colour change, Heal Moment.
5. design/components.md - inventory of primitives and compound components with props, states (default/hover/focus/active/disabled/loading/error/empty) and which data field each shows (reference the audit's endpoints).
6. design/data-to-visual-map.md - table mapping each real data field from the audit to its visual encoding. Mark anything Missing in the audit and give the honest fallback (omit the visual, never fake it).
7. .claude/skills/agentware-design/SKILL.md - a project skill (frontmatter: name, description, plus concise body) that tells future sessions to follow design/*, never fake data, always include provenance chips, always screenshot-and-critique. Keep the description under 300 characters and make it trigger on any UI work in web/.
8. design/inspiration-notes.md - what we borrow in PRINCIPLE (information density, command palette, keyboard-first, restraint) from products like Linear/Vercel/Stripe/Palantir WITHOUT copying layouts, logos or assets.

Then run the design-critic subagent on the written spec (text review) and apply its top fixes.

MUST NOT: create web/ or api/, install packages, edit backend files.

DONE WHEN: all 8 files exist, the contrast table has real computed ratios (compute them with a small script, show output), and identity.md contains zero references to neon, glow-as-decoration, or generic gradients except as banned items.
```

**E. Output:** `design/*`, project skill. **F. Verify:** read `identity.md` aloud: does it sound like *your* product? Contrast table present and computed. `/skills` lists `agentware-design`. **G. Mistakes:** letting the skill invent a new palette; accepting "glassmorphism"/"aurora gradient" suggestions; over-specifying (>10 components not tied to data).

---

## PHASE 4 — Application architecture & navigation

**A. Objective:** FastAPI layer + Next.js shell + replay clock + snapshot mode. The riskiest phase; do it carefully.
**B. Tools:** context7, shadcn MCP (add to `.mcp.json` once `web/` exists), playwright, Vercel skills. **C. Setup:** branch `phase-4-architecture`; after the scaffold step, add the shadcn entry to `.mcp.json` (Blueprint §9.5) and restart Claude Code if needed.

**D. Prompt**
```text
ROLE: Staff full-stack engineer (Python + Next.js).

OBJECTIVE: Add a thin FastAPI API layer and a Next.js app shell to Agentware without changing any existing backend logic. Establish live and snapshot data modes, the replay clock, and the app navigation.

READ FIRST: CLAUDE.md, docs/frontend/00-audit.md, docs/frontend/01-tooling.md, design/* and .claude/skills/agentware-design/SKILL.md.

PART A - API (api/ folder, NEW files only)
1. Create api/main.py (FastAPI) that IMPORTS the existing functions identified in the audit. No reimplementation of model/agent logic. Enable CORS for http://localhost:3000. Add a /api/health endpoint.
2. Implement the read-only endpoints proposed in the audit (adjust to reality). At minimum, as data allows: fleet summary; engine list with latest RUL/severity/health index; engine detail (telemetry series for selected sensors, per-cycle RUL prediction, ground truth if available, anomaly scores, severity history); agent decision log; work orders (list/detail); model-ops (MLflow runs/metrics, predicted-vs-actual, residuals, drift summary, feature importances). Every response includes a "provenance" object (source module, model version or MLflow run id, cycle/timestamp).
3. Replay engine: GET /api/replay/stream (Server-Sent Events) emitting fleet cycle ticks deterministically from real C-MAPSS data (seeded start, controllable speed). Also a simple REST way to set/seek the replay cycle.
4. Write actions (only these): create/update work-order status (to support the "Simulate maintenance" demo) and trigger retrain. Retrain must run in a background task, expose progress, and be safely repeatable; if real retraining is slow, support replaying a stored prior run while clearly labelling it "replay of run <id>". Never overwrite the current production model files; write challenger artifacts to a separate path.
5. Add api/README.md with run command (uvicorn) and endpoint table. Add fastapi + uvicorn to requirements.txt WITHOUT changing any existing pins.
6. Write scripts/export_snapshots.py that calls the API layer and writes the JSON responses (including a precomputed replay timeline) to web/public/snapshots/. Snapshot mode must be able to run the whole demo with no Python process.

PART B - WEB (web/ folder)
1. Use context7 to get the CURRENT create-next-app flags, then scaffold Next.js (App Router, TypeScript, Tailwind, ESLint, src dir) in web/ with npm. Initialise shadcn/ui. Use context7 for current shadcn init.
2. Install: motion, lucide-react, zustand, @tanstack/react-query, zod, echarts, d3-scale, d3-shape; dev: @playwright/test, @axe-core/playwright.
3. Load fonts with next/font/google (IBM Plex Sans, IBM Plex Mono, Instrument Serif). Import design/tokens.css as the global token layer and wire Tailwind to the tokens.
4. Build lib/api: typed client + zod schemas for every endpoint, and a data-mode switch (NEXT_PUBLIC_DATA_MODE=live|snapshot) so identical hooks work in both modes. Build lib/store: replay clock (play/pause/speed/seek, driven by SSE in live mode and by the snapshot timeline in snapshot mode) and a selection store (selected engine for cross-highlighting).
5. Build the app shell: left Rail (4 destinations: Command Center /, Machines /machines, Work Orders /work-orders, Model Ops /model-ops), top StatusBand (skeleton values wired to real endpoints), bottom ReplayDock, CommandPalette (Ctrl+K, uses shadcn Command; lists engines and pages from real data), and a "How it works" overlay stub. Empty/loading/error states follow design/identity.md. Pages themselves are placeholders that render real data in a plain table for now.
6. Add npm scripts: dev, build, lint, test, and a root-level scripts/start-demo.ps1 that starts uvicorn + next dev (and optionally snapshot mode), checking ports first.

TESTS: add pytest tests for new api/ endpoints (shape + provenance present). Add one Playwright smoke test that loads each route in snapshot mode.

MUST NOT: modify existing model/agent/data/MLflow code, the existing Streamlit app, or existing tests; change existing dependency pins; hard-code data; add paid services. If an endpoint cannot be built without changing backend logic, stop and list it in docs/frontend/02-architecture.md under "Blocked".

VERIFY BEFORE REPORTING (show real output): existing tests still pass; new pytest passes; uvicorn starts and /api/health returns ok; npm run build and npm run lint pass; Playwright screenshots of all 4 routes in BOTH live and snapshot modes at 1440x900; Ctrl+K opens the palette with real engines; replay play/pause visibly changes cycle.

DONE WHEN: all of the above verified, docs/frontend/02-architecture.md written (diagram, endpoint table, data-mode explanation, run instructions, "Blocked" list), and git diff shows zero changes to pre-existing backend files.
```

**E. Output:** `api/`, `web/`, `scripts/`, `docs/frontend/02-architecture.md`.
**F. Verify:** `git diff --name-status main..HEAD` shows no modified (M) backend files, only added (A); `streamlit run` still works; both modes show data.
**G. Mistakes:** API reimplementing logic (diff it!); retrain overwriting the production model; placeholder numbers sneaking in; missing the shadcn MCP registration; letting the scaffold pick a different package manager mid-way.

---

## PHASE 5 — Main dashboard & Command Center

**A. Objective:** The first screen judges see. Fleet Field, Failure Horizon, Agent Ledger, status band.
**B. Tools:** frontend-design skill, agentware-design skill, shadcn MCP, Motion docs via context7, playwright, design-critic. **C. Setup:** branch `phase-5-command-center`.

**D. Prompt**
```text
ROLE: Senior product engineer + visual designer.

OBJECTIVE: Build the Command Center (route /) as specified in AGENTWARE_FRONTEND_BLUEPRINT.md 3.7 and design/*. This screen must communicate "autonomous fleet intelligence" within 10 seconds, using only real data.

READ FIRST: CLAUDE.md, design/identity.md, design/components.md, design/data-to-visual-map.md, design/motion.md, docs/frontend/02-architecture.md. Use the frontend-design skill for craft and the agentware-design skill for rules.

BUILD (components under web/src/components/fleet and primitives):
1. StatusBand metrics: Fleet Health Index, Engines at risk, Open work orders, Agent actions in last N cycles, Model error (from model-ops). Each with a ProvenanceChip and number tween on change. Define how Fleet Health Index is computed in the API/snapshot (document the formula in the tooltip; if it must be derived, derive it in api/ NOT in the UI).
2. FleetField: a dense grid/field of ALL engines as cells (virtualise or canvas if > 200), ordered by urgency, colour by severity/RUL band (tokens only), each cell with a tiny PulseTrace (SVG path generated from the engine's real recent health index values; amplitude/regularity degrade as health falls; no random data). Hover = cross-highlight in FailureHorizon and AgentLedger via the selection store. Click = navigate to /machines/[id]. Keyboard accessible (arrow navigation, Enter).
3. FailureHorizon: engines (top at-risk N) on rows, predicted failure window as a bar from RUL +/- uncertainty (use real RF uncertainty if the audit marked it Available/Derivable; otherwise show a point estimate and label "no interval available"; never invent intervals). Axis in cycles remaining. Current replay cycle marker.
4. AgentLedger: live feed driven by the replay stream. Each entry: cycle, engine, severity change, action (e.g. work order created), agent colour accent. Expand to show rules fired, evidence values and thresholds from the real decision log; if the decision log is not available per the audit, derive the explanation from the documented rule thresholds and label it "derived from rule config".
5. First-load sequence per design/motion.md (numbers count up, FleetField cells fade in staggered by urgency, ~1.2 s) then everything goes quiet. Entry animation for new ledger items with a 1.2 s highlight. Respect prefers-reduced-motion.
6. Layout per blueprint 3.5 (rail + status band + 3-column content) at 1440x900 with no page scroll for the main view.

QUALITY LOOP (required): after building, use playwright to screenshot at 1440x900 with replay paused at (a) start, (b) a moment with an engine in critical state, (c) just after a new ledger entry. Run the design-critic subagent on the screenshots and fix its top 5 issues. Run the web-design-guidelines skill on the changed files and fix findings. Run vercel-react-best-practices rules on the streaming components (avoid re-render storms).

PERFORMANCE: ledger and field must stay smooth while replay runs at max speed. Memoise cells, avoid re-rendering the whole field per tick, throttle SSE-driven state to animation frames.

MUST NOT: touch backend logic; use placeholder numbers; add gradients/glow decoration; add dependencies not already installed without justification.

DONE WHEN: npm run build + lint pass; screenshots attached for the 3 states; design-critic average >= 4/5 after fixes; grep finds no hard-coded engine ids or metric values in web/src; hover cross-highlight works in both data modes.
```

**E. Output:** working `/`. **F. Verify:** hover an engine → all three panels respond; start replay at 8× speed → no jank (DevTools Performance later in Phase 12; for now watch it); switch to snapshot mode → identical visuals. **G. Mistakes:** an 8-card "KPI row + sidebar + charts" default layout; random pulse lines; re-rendering 200 cells every tick; ignoring the empty/loading states.

---

## PHASE 6 — Machine monitoring & interactive telemetry

**A. Objective:** `/machines` list and `/machines/[id]` with a real Telemetry Explorer.
**B. Tools:** ECharts docs via context7, playwright, design-critic. **C. Setup:** branch `phase-6-machines`.

**D. Prompt**
```text
ROLE: Senior frontend engineer specialising in data visualisation.

OBJECTIVE: Build the Machines experience: a fast searchable engine list and the engine detail page with an interactive Telemetry Explorer, wired to real telemetry.

READ FIRST: CLAUDE.md, design/*, docs/frontend/00-audit.md (which sensors are informative; which are constant and should be hidden), docs/frontend/02-architecture.md.

BUILD:
1. /machines: table/list of engines with state badge, RUL, severity, last anomaly cycle, sparkline of health index; sortable and filterable by severity; keyboard navigable; links to detail; selected engine syncs with the selection store and command palette.
2. /machines/[id] layout: header (engine id, StateBadge, replay cycle), left column reserved for the Engine Schematic and RUL hero (Phase 7 fills these; render honest skeleton panels now), centre Telemetry Explorer, right Agent Timeline + work order summary.
3. TelemetryExplorer (ECharts canvas): sensor picker (default to the informative sensors from the audit; hide constant ones), multi-series line chart with synchronised crosshair, brush/zoom (dataZoom), operating-condition strip, replay-cycle marker that follows the global replay clock, normalisation toggle (raw vs z-score). Downsample long series in the API or with LTTB-style decimation; do not draw tens of thousands of SVG nodes. Tooltip shows value + sensor + cycle in IBM Plex Mono tabular numerals.
4. Agent Timeline for the engine: its severity changes and actions over cycles from the real decision log.
5. Loading skeletons, empty states (engine has no anomalies yet), error states with retry, all per design/identity.md.
6. Charts use tokens from design/tokens.ts only. No default ECharts colours or fonts.

QUALITY LOOP: playwright screenshots of one healthy engine and one critical engine at 1440x900 and 1024x768; interact via playwright (select 3 sensors, brush a range, scrub replay) and confirm no console errors. design-critic review + fixes. web-design-guidelines on changed files.

MUST NOT: modify backend logic; fabricate sensor series; leave ECharts default theme visible.

DONE WHEN: build/lint pass; brush/zoom/scrub work in both data modes; crosshair sync works; critical-engine screenshot reads clearly in < 5 s; no console errors during the playwright interaction run (paste the log summary).
```

**E.** Working list + detail with real telemetry. **F.** Pick the engine you plan to demo; its telemetry story must be visible. **G.** Plotting all 21 sensors (use informative ones); unbounded points; chart theme drift from tokens; forgetting the time cursor tied to the global replay clock.

---

## PHASE 7 — RUL prediction & anomaly visualisation

**A. Objective:** Make the prediction and the detection legible and trustworthy.
**B. Tools:** agentware-design skill, design-critic, playwright. **C. Setup:** branch `phase-7-rul-anomaly`.

**D. Prompt**
```text
ROLE: ML-aware frontend engineer + information designer.

OBJECTIVE: On /machines/[id], build the RulHero, RUL trajectory, anomaly overlays, the Engine Schematic and the "Why?" drawer, expressing model confidence and agent reasoning honestly.

READ FIRST: CLAUDE.md, design/*, docs/frontend/00-audit.md (data availability matrix: uncertainty, ground truth, feature importances, sensor-to-section mapping), docs/frontend/02-architecture.md.

BUILD:
1. RulHero: large Plex Mono tabular numeral (56-96px) for predicted RUL in cycles, with the editorial Instrument Serif italic sentence ("Engine 42 has about N cycles left.") generated from real values; interval shown only if real uncertainty exists; StateBadge; ProvenanceChip (model version / MLflow run id).
2. RUL trajectory chart: predicted RUL over cycles with the interval band (if available), ground-truth RUL overlay labelled clearly as "ground truth (test labels)" when the audit shows it exists, and the replay-cycle marker. Do not present ground truth as a prediction.
3. Anomaly overlay on the Telemetry Explorer: shaded bands where Isolation Forest scores exceed the configured threshold; an anomaly score strip under the chart; first-anomaly-vs-first-severity-change callout computed from real data ("anomaly flagged N cycles before severity rose") only if both exist.
4. EngineSchematic: hand-built SVG turbofan cross-section (fan, LPC, HPC, combustor, HPT, LPT, nozzle). Define a documented mapping from C-MAPSS sensors to sections in design/data-to-visual-map.md (state it is an engineering approximation based on sensor definitions, not a physical simulation). Hotspot intensity = each section's share of current anomaly/deviation (z-score of mapped sensors). Hover shows the sensors and their deviation. Must look original, crisp at any zoom, tokens only.
5. WhyDrawer (shadcn Sheet): rules fired with thresholds and the actual values at the decision cycle; global feature importances from the RF (label "global, not per-prediction"); model version and training metrics; link to the MLflow run id. If a piece is Missing, show nothing for it rather than a placeholder.
6. Pulse Trace on this page driven by the same real health index as Phase 5.

QUALITY LOOP: playwright screenshots of healthy / watch / critical engines; design-critic review; fix. Verify numerically: pick 3 engines and compare the displayed RUL to the API/CSV value (show the comparison).

MUST NOT: invent uncertainty, ground truth or explanations; use per-prediction language for global importances; add decorative glow to the schematic.

DONE WHEN: displayed RUL equals source values for 3 engines (evidence shown); schematic hotspots change as the replay clock moves; WhyDrawer opens via click and keyboard (focus trap, Esc closes); build/lint pass.
```

**E.** Hero + schematic + why drawer. **F.** Hover schematic hotspot shows sensor list; drawer is keyboard-closable. **G.** Fake confidence bands; presenting global feature importance as per-prediction reasoning; schematic that looks like clip-art (demand restraint: 1-px strokes, token colours).

---

## PHASE 8 — Automated maintenance & work-order experience

**A. Objective:** Work Orders page + the Heal Moment (demo peak).
**B. Tools:** shadcn MCP, Motion docs, playwright, design-critic. **C. Setup:** branch `phase-8-work-orders`.

**D. Prompt**
```text
ROLE: Product engineer focused on workflow UX and state consistency.

OBJECTIVE: Build /work-orders and the Heal Moment so that the closed loop (detect -> decide -> act -> recover) is visible end-to-end with real data and real state transitions.

READ FIRST: CLAUDE.md, design/*, docs/frontend/00-audit.md (work-order fields and storage), docs/frontend/02-architecture.md (write endpoints for work orders).

BUILD:
1. Work-orders table: id, engine, severity, status (Created / Scheduled / In progress / Closed per the real data model; adapt names to what actually exists), created cycle/time, due-by (derived from RUL; formula documented in the tooltip), source rule. Filter/sort, keyboard navigation, URL-synced filters.
2. Detail panel: generated title and description from the real record, trigger evidence (link to the engine's telemetry cycle), recommended action, parts/steps if present in data, timeline of status changes, provenance chip.
3. Status transitions via the API write endpoints only. Optimistic UI with rollback on error. A toggle "Human approval required" (UI-level policy; shows the agent proposing and the human approving) ONLY if it maps to real behaviour; otherwise omit it.
4. "Simulate maintenance" action on a work order: calls the API to close the order and applies the documented demo-reset (e.g. engine RUL resets / replay continues from the engine's post-maintenance state). Label it clearly as a simulation in the UI and in api/README.md.
5. HealMoment: choreography from design/motion.md - pulse trace regularises, RUL numeral tweens to the new value, state colour crossfades to nominal, a single --heal flash on the engine cell and a ledger entry "Maintenance completed; engine restored", about 1.5 s total, respects reduced motion (instant swap).
6. Cross-page consistency: closing an order updates StatusBand "Open work orders", the Ledger, FleetField cell and the machine page without refresh (TanStack Query invalidation / SSE).
7. Snapshot mode: write actions are replayed from a precomputed "heal" timeline; the UI shows "snapshot replay" in the provenance chip so it is honest.

QUALITY LOOP: playwright script that creates a critical condition via replay, opens its work order, runs Simulate maintenance, and records before/after screenshots; confirm all four surfaces updated. design-critic + web-design-guidelines review; fix.

MUST NOT: modify agent rule logic; delete or corrupt existing work-order rows (use a demo copy or reversible status); leave the simulation unlabelled.

DONE WHEN: end-to-end flow works in live and snapshot mode; before/after screenshots exist; no console errors; the DB/CSV can be restored with a documented reset script scripts/reset_demo_state.py.
```

**E.** Orders page + Heal Moment. **F.** Run the flow twice in a row (needs reset script). **G.** One-way state that cannot be re-demoed; unlabeled simulation; animation that blocks the UI.

---

## PHASE 9 — ML monitoring & retraining interface

**A. Objective:** Model Ops page that proves the model is trustworthy and continuously improving.
**B. Tools:** ECharts docs via context7, playwright, design-critic. **C. Setup:** branch `phase-9-model-ops`.

**D. Prompt**
```text
ROLE: MLOps-literate frontend engineer.

OBJECTIVE: Build /model-ops: model health, MLflow history, drift, and a retrain workflow with a champion/challenger verdict, all from real MLflow/backend data.

READ FIRST: CLAUDE.md, design/*, docs/frontend/00-audit.md (MLflow experiments, metrics, model registry, drift data), docs/frontend/02-architecture.md (retrain endpoint and progress).

BUILD:
1. ChampionStrip: current model (version/run id/trained-at) vs latest challenger side by side: RMSE, MAE, NASA scoring function if logged, plus delta arrows and a plain-language promotion verdict computed by a documented rule in api/ (e.g. promote if RMSE improves by > X% and no metric regresses beyond Y). Show the rule.
2. MetricHistory: metric over MLflow runs (selectable metric), run markers, click a point to see run params. ECharts, tokens only.
3. ScatterActualPred and residual histogram from real evaluation outputs (test set); identity line; colour by severity band; downsample if large.
4. DriftPanel: per-sensor distribution shift between the training reference and the current replay window (use a documented statistic computed in api/, e.g. KS statistic or PSI; show the statistic name and threshold). Rank sensors by drift, small distribution overlays for the top 3, and an overall "drift status" badge. If drift cannot be computed from existing data without changing backend logic, compute it in a NEW api/ module and say so in the provenance chip.
5. RetrainPanel: button -> POST retrain -> visible progress (stages: load data, fit, evaluate, compare) via polling/SSE -> challenger appears in ChampionStrip with the verdict -> optional "Promote challenger" action ONLY if the backend supports a safe promotion path (writes to a staging location and flips a pointer); otherwise stop at the verdict. If real retraining exceeds ~60 s on this machine, provide "Replay previous retrain" using a stored run, labelled as a replay.
6. Feature importance bars (global) with the label "global".

QUALITY LOOP: playwright screenshots in states: idle, mid-retrain, challenger better, challenger worse. design-critic + web-design-guidelines review; fix.

MUST NOT: overwrite the production model; change MLflow tracking configuration; show metrics that are not in MLflow/evaluation outputs; fake progress timings (progress must reflect real stages).

DONE WHEN: all four retrain states reachable; displayed metrics match MLflow values for 2 runs (evidence shown); the production model file hash is unchanged after a retrain demo (show before/after hash); build/lint pass.
```

**E.** Model Ops page. **F.** Compare two numbers against the MLflow UI by hand (`mlflow ui`). **G.** Retrain clobbering the champion; a fake progress bar; drift statistic with no definition.

---

## PHASE 10 — Animations, interactions & visual polish

**A. Objective:** Cohesion and craft. Remove roughness; add only purposeful motion.
**B. Tools:** Motion docs via context7, frontend-design skill, vercel-react-best-practices, design-critic, playwright (record video optional). **C. Setup:** branch `phase-10-polish`.

**D. Prompt**
```text
ROLE: Design engineer / motion designer.

OBJECTIVE: Polish the whole product to a consistent, premium standard using ONLY the motion vocabulary in design/motion.md, and remove anything decorative.

READ FIRST: CLAUDE.md, design/identity.md, design/motion.md, and the current screenshots of every route.

DO:
1. Create or finish lib/design/motion.ts as the only source of durations/easings/springs; refactor all ad-hoc animations to use it.
2. Implement/verify: first-load sequence, ledger arrival, number tweens, state colour crossfades, route transitions (short fade/translate, <= 240 ms), hover/focus micro-interactions, Heal Moment, skeleton shimmer (subtle, one shared keyframe), command palette open/close.
3. Audit visual consistency: spacing on the scale only, one border style, one radius set, type scale only, tabular numerals for every number, consistent icon size/stroke, consistent empty/loading/error states across all four routes.
4. Cross-highlighting everywhere it makes sense (Fleet Field <-> Horizon <-> Ledger <-> machine list); selection persists across routes.
5. Add the "How it works" overlay: a single-screen pipeline diagram (Sense -> Predict -> Detect -> Decide -> Act -> Learn) mapped to real modules/endpoints, custom SVG, with the actual stack names.
6. Add keyboard shortcuts (documented in the palette): g c / g m / g w / g o to navigate, space = play/pause replay, [ and ] = speed.
7. Find and remove: gradients used as decoration, glows, gratuitous shadows, any animation that loops without a state reason.

PERFORMANCE: use the vercel-react-best-practices skill on all streaming components; verify no layout shift on first load; animate transform/opacity only.

QUALITY LOOP: playwright screenshots + short interaction run per route; design-critic on all routes (target >= 4.3/5 average); fix top issues; run web-design-guidelines on the entire web/src.

MUST NOT: add new libraries for animation; add looping decoration; change data logic.

DONE WHEN: grep shows no animation duration/easing literals outside motion.ts; reduced-motion mode renders instantly without breaking layout (test with playwright emulating reduced motion); design-critic >= 4.3 average; build/lint pass.
```

**E.** Cohesive product. **F.** Watch it fresh for 2 minutes without clicking; nothing should move without cause. **G.** Adding "one more cool effect"; inconsistent easing; animating width/height (jank).

---

## PHASE 11 — Responsive optimisation & accessibility

**A. Objective:** Works from 1920 down to 390 px; keyboard and screen-reader sound; contrast verified.
**B. Tools:** a11y-auditor subagent, web-design-guidelines skill, Playwright + axe. **C. Setup:** branch `phase-11-responsive-a11y`.

**D. Prompt**
```text
ROLE: Accessibility and responsive-layout specialist.

OBJECTIVE: Make every route responsive and accessible without degrading the 1440x900 design.

READ FIRST: CLAUDE.md, design/identity.md, blueprint 3.10 (breakpoints), existing Playwright config.

DO:
1. Implement breakpoints: >= 1280 full command centre; 768-1279 ledger becomes a drawer, field 2/3 width, rail stays; < 768 single column (status band -> at-risk list -> ledger), machine detail stacked, replay dock collapses to play/pause. Charts resize via ResizeObserver; no horizontal page scroll at 390, 768, 1024, 1440, 1920.
2. Accessibility: semantic landmarks, skip link, visible focus rings from tokens, full keyboard path for FleetField, tables, palette, drawer and dialogs (focus trap + restore), ARIA labels on icon buttons and SVG visuals (role="img" + concise label; provide a text alternative table for each chart, hidden but screen-reader accessible or toggled via a "View as table" control), live region for ledger updates that is polite and rate-limited (do not announce every tick), state never colour-only (icon + text), minimum target size 24px.
3. Contrast: recompute contrast for all text/background and chart-mark/background pairs from design/tokens; fix tokens only if needed and note ratios.
4. Reduced motion and forced-colors sanity check.
5. Add Playwright tests: axe scans for all 4 routes (fail on serious/critical), keyboard-only walkthrough test, viewport matrix screenshot tests.
6. Run the a11y-auditor subagent and web-design-guidelines skill; fix findings by priority.

MUST NOT: remove features to make tests pass; disable axe rules without a written justification in the test file; change data logic.

DONE WHEN: axe reports 0 serious/critical on all routes (paste summary); keyboard-only walkthrough passes; no horizontal scroll across the viewport matrix; a11y-auditor findings with severity high are all fixed; remaining medium/low are listed in docs/frontend/03-a11y-notes.md. Note in that file that automated checks cover only part of accessibility.
```

**E.** Responsive + a11y + tests. **F.** Tab through `/` with no mouse; resize the window manually; open on a phone via LAN IP. **G.** Hiding problems with `aria-hidden`; breaking cross-highlight on touch; announcing the ledger on every tick.

---

## PHASE 12 — Browser testing, debugging & final visual QA

**A. Objective:** Prove it works; catch what the eye misses; lock visual baselines.
**B. Tools:** Chrome DevTools plugin (**install now**: Blueprint §9.3 last block, then restart), Playwright, qa-browser and design-critic subagents. **C. Setup:** branch `phase-12-qa`.

**D. Prompt**
```text
ROLE: QA lead + performance engineer.

OBJECTIVE: Systematically test the product in a real browser, fix defects, measure performance, and lock visual regression baselines.

READ FIRST: CLAUDE.md, docs/frontend/*, the Playwright config and existing tests.

DO:
1. Verify the chrome-devtools MCP is connected (tell me if not; do not proceed with perf work on faith).
2. Run the qa-browser subagent over every route in BOTH data modes at 1440x900, 1024x768 and 390x844. Collect console errors/warnings, failed network requests, layout overflow, broken states. Fix every reproducible bug; add a regression test for each.
3. Performance with Chrome DevTools: record a trace of the Command Center with replay at max speed for 30 s. Report LCP, CLS, long tasks, scripting time; find the top 3 costs and fix them. Targets on this machine in production build (npm run build && npm start): LCP < 2.5 s, CLS < 0.1, no long task > 100 ms during replay. Report real numbers before/after. If a target is missed, explain why and what the trade-off is.
4. Failure injection: stop the FastAPI process mid-demo -> UI must show a clear degraded state and offer one-click switch to snapshot mode (add if missing). Slow network, empty data, and a malformed response must not white-screen (error boundaries).
5. Visual regression: write Playwright toHaveScreenshot tests for each route/state (use fixed replay cycles, disabled animations in test mode, masked volatile regions). Generate baselines on THIS machine only and document that baselines are machine-specific.
6. Full-stack regression: run the pre-existing backend tests and pytest for api/; confirm the Streamlit app still starts.
7. Run design-critic, a11y-auditor and web-design-guidelines one last time; fix remaining high-severity items.
8. Produce docs/frontend/04-qa-report.md: scorecard using the rubric from AGENTWARE_FRONTEND_BLUEPRINT.md section 14.1 (all five viewpoints), test results with real numbers, known issues, and a go/no-go.

MUST NOT: weaken tests or thresholds to get green; change backend logic; claim a metric you did not measure.

DONE WHEN: all tests green (paste summary); perf numbers recorded; failure-injection behaves; QA report written with honest scores; no category below 3 and average >= 4, or an explicit list of what blocks that.
```

**E.** Tests, baselines, QA report. **F.** Re-run `npx playwright test` twice (flake check); kill uvicorn mid-run and watch the UI. **G.** Baselines recorded on a different machine/headless mode than demo (they will diff ✅); animated elements in screenshots; masking so much that tests prove nothing.

---

## PHASE 13 — Final hackathon demonstration optimisation

**A. Objective:** Make the demo un-failable and rehearsed.
**B. Tools:** playwright (for recording), all previous. **C. Setup:** branch `phase-13-demo`.

**D. Prompt**
```text
ROLE: Demo producer + release engineer.

OBJECTIVE: Prepare a bulletproof 5-minute demonstration of Agentware, following the sequence in AGENTWARE_FRONTEND_BLUEPRINT.md section 15, with layered fallbacks.

READ FIRST: CLAUDE.md, docs/frontend/*, the blueprint sections 14-15.

DO:
1. Select the "hero engine" and a second backup engine whose replay tells the cleanest story (anomaly first, severity rise later, work order, heal). Find them from real data (show your selection criteria and the cycle numbers). Store their IDs and start cycles in demo/demo-config.json and make the replay dock have a "Jump to demo moment" control that seeks to just before the interesting event.
2. Run scripts/export_snapshots.py to produce complete snapshot data including the hero engine's full story; verify snapshot mode runs the entire demo with no Python process and with Wi-Fi disabled (fonts are self-hosted by next/font; confirm no external requests via the network log).
3. scripts/start-demo.ps1: one command that checks ports, starts uvicorn + the production Next build (npm run build; npm start), opens the browser in a clean profile window at 1440x900 (or documents the manual step), and prints a health summary. Add scripts/start-fallback-streamlit.ps1 that launches the original Streamlit app unchanged.
4. scripts/reset_demo_state.py (reversible) to restore the demo state between rehearsals.
5. A demo-mode polish pass: hide dev overlays; set a document title and favicon; ensure the page background has no flash on load; ensure the cursor/hover states work on a projector (contrast already verified).
6. Write demo/DEMO_SCRIPT.md: timed script (0:00-5:00) with exact clicks, what to say per beat, and the 3 likely judge questions with honest answers (why a rule-based agent; what is real vs replayed; how drift is computed; what happens if the model is wrong). Include a section "What is real and what is simulated" in plain language.
7. Write demo/CHECKLIST.md: pre-demo checklist (mechanical gates from blueprint 14.2) and an incident plan (backend down -> snapshot mode; frontend down -> Streamlit; everything down -> backup video).
8. Add a Playwright recording script scripts/record-demo.ts that performs the scripted flow and saves a video to demo/backup/ (I will also screen-record manually). Run it once.
9. Update README.md with: what Agentware is, architecture diagram (Mermaid), screenshots (from Playwright), how to run (live, snapshot, fallback), tech stack, the "real vs simulated" statement. Keep it honest and skimmable.
10. Final full run of the QA suite and an end-to-end rehearsal using the script via Playwright; report timings per beat.

MUST NOT: change model/agent logic; overclaim ("fully autonomous AI") - the agent is rule-based and the UI/README must say so; leave dev-only controls visible.

DONE WHEN: start-demo.ps1 brings the full demo up in one command (show output); snapshot mode demo verified offline; rehearsal timing within 4:30-5:15; demo/ folder contains script, checklist, config and a recorded backup video; README updated; final QA green.
```

**E.** `demo/` folder, scripts, README, backup video.
**F.** Do the dress rehearsal yourself, three times, standing up, with a teammate asking questions. Time it. Unplug Wi-Fi and run once more.
**G.** Rehearsing only on your own happy path; updating data after capturing baselines; forgetting the sticky note with the hero engine ID.

---

# QUICK REFERENCE: ONE-PAGE ORDER OF OPERATIONS

1. Blueprint §9–10 install + verify.
2. Prompt 00 (once).
3. Phases 1 → 13, one branch + one fresh session each. Merge to `frontend-v2` only after the phase's verification.
4. After Phase 5, show the Command Center to a friend for 10 seconds without explanation. If they cannot say what the product does, fix Phase 5 before moving on.
5. If time runs short, cut in this order: Phase 9 retrain button → Phase 7 schematic → Phase 10 extras. Never cut 4, 5, 8, 12, 13.
