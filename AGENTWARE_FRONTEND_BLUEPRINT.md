# AGENTWARE — FRONTEND BLUEPRINT (Part 1 of 2: Strategy, Tools, Install, QA, Demo)

Companion file: `AGENTWARE_CC_PROMPTS.md` (Master prompt + Phase 1–13 prompts, sections 12–13).

**Honesty note.** I did not install or run any tool below. Every install command and URL was checked against current official docs or the project's own README via web search on 2026-11-29. Legend:

- ✅ = confirmed in official docs/README during research.
- ⚠️ = from my own knowledge, not re-verified. Claude Code will confirm it in Phase 2 using Context7 / `--help`.

Windows + PowerShell + VS Code is assumed (you use that setup). Where Windows needs a different command, it is shown.

---

## 0. What I need from you (not blocking)

I do not have your repo, so Phase 1 makes Claude Code audit it and write `docs/frontend/00-audit.md`. Every later prompt reads that file. You can start immediately. If you want to tighten the plan first, send me any of:

1. Output of `tree /F /A` limited to 2 levels (PowerShell: `Get-ChildItem -Recurse -Depth 2 | Select FullName`).
2. `requirements.txt` and the main Streamlit file name.
3. One screenshot of each current Streamlit page.
4. The columns of your work-order table and prediction CSV/SQLite schema.
5. MLflow experiment name and which metrics you log.

---

## 1. Understanding of Agentware

**What it is.** A closed loop: *sense → predict → decide → act → learn.*

| Stage | Your backend (from your description) | What the UI must make visible |
|---|---|---|
| Sense | NASA C-MAPSS turbofan telemetry (21 sensors + 3 operating settings per cycle) | Live-feeling per-engine telemetry |
| Predict | Random Forest → RUL | RUL number + uncertainty + trajectory |
| Detect | Isolation Forest → anomaly score | Anomaly timeline on telemetry |
| Decide | Rule-based agent → severity class | **Why** it decided (rules fired, evidence) |
| Act | Auto-generated work orders | Work-order lifecycle |
| Learn | MLflow tracking, retraining | Model health, drift, champion vs challenger |

**The product truth the UI must express:** *machines tell you before they break, and an agent acts on it without being asked.* The unique asset is not the charts. It is the **autonomous decision trail**. Most hackathon dashboards show predictions. Yours *acts*. The UI must make the action and its justification the hero.

**Honest constraints.**

- C-MAPSS is a simulation dataset of run-to-failure engines. The "live" feel must come from a **deterministic replay clock** over real cycles, not fake randomness. Judges may ask; say "replay of real C-MAPSS cycles through the real models."
- Rule-based agent = a strength if presented as **transparent and auditable**, a weakness if dressed up as "AI magic." Never claim LLM autonomy you do not have.
- You are a 2-person-scale team (or similar). Reliability beats breadth. Four excellent screens beat eight average ones.

---

## 2. Recommended frontend architecture

### 2.1 Options compared

| Criterion | A. Improve Streamlit | B. Streamlit + custom components v2 | C. **Next.js + FastAPI (thin API over your existing Python)** | D. Full rewrite incl. backend |
|---|---|---|---|---|
| Visual ceiling | Medium. Layout/animation constrained | Medium-high for isolated widgets | **Highest** | Highest |
| Backend risk | None | None | **Low** (import existing modules, no logic changes) | High |
| Integration cost | Zero | Medium (JS build inside Streamlit) | Medium (one API file + typed client) | High |
| Dev time | Lowest | Medium | Medium-high | Highest |
| Live-demo reliability | High | Medium | High **if** snapshot fallback is built | Low |
| Deployment | Streamlit Cloud / local | Same | 2 processes (local) or static export of snapshot mode | Same as C |
| Fit for "WAIT, students built this?" | Unlikely | Partially | **Yes** | Yes, but unnecessary |

Facts behind this:

- ✅ Streamlit custom components v2 now run without iframe isolation and inherit theme via CSS variables, so Option B is real and better than it used to be. Source: https://docs.streamlit.io/develop/concepts/custom-components/overview
- ✅ Streamlit's own docs position a custom React/Next.js + Python API stack as "free to generate and expensive to own" versus Streamlit. That cost is real for you. Source: https://docs.streamlit.io/get-started/why-streamlit.md
- ✅ Legacy v1 components are sandboxed iframes and cannot communicate with each other, so you cannot build a coordinated grid-plus-detail UI out of them. Source: https://docs.streamlit.io/develop/concepts/custom-components/components-v1/limitations.md

### 2.2 Recommendation: Option C, with Streamlit kept alive as the safety net

```
┌────────────────────────────── laptop (demo machine) ───────────────────────────┐
│  Next.js (App Router, TS)  ──HTTP/SSE──▶  FastAPI  ──imports──▶  EXISTING      │
│  localhost:3000                           localhost:8000          Python modules │
│     │                                        │                    (models, agent,│
│     │  DATA_MODE=live | snapshot             │                     MLflow, DB)   │
│     └─ snapshot: reads /public/snapshots/*.json (pre-exported from the API)      │
│                                                                                  │
│  Streamlit app  (UNCHANGED, localhost:8501)  = break-glass fallback              │
└──────────────────────────────────────────────────────────────────────────────────┘
```

Rules:

1. **FastAPI is a thin read-mostly wrapper.** It `import`s your existing prediction / agent / MLflow code. It does not reimplement it. New file(s) only, in a new `api/` folder.
2. **Two data modes.** `live` hits FastAPI. `snapshot` reads pre-exported JSON that came from the same API. If the backend dies on stage, flip one env var and the demo still runs on real outputs.
3. **Replay engine in the API.** `GET /api/replay/stream` (Server-Sent Events) emits cycle ticks for the fleet. The frontend also owns a replay clock store (play / pause / speed / scrub).
4. **Streamlit is never deleted.** It is your plan C.
5. **No Node-side ML.** All numbers originate in Python.

**Why not just improve Streamlit?** You can get to "good." Getting to "unforgettable" needs coordinated multi-panel layout, custom SVG hero visuals, shared hover/selection state across panels, and motion choreography. Those are exactly where Streamlit fights you.

**Why not a rewrite?** It would put working ML at risk for no visual gain.

**Why this fits you:** your saved stack experience (Next.js, FastAPI, React + Tailwind + Framer Motion) means you can debug what Claude Code builds. That matters more than any tool.

**Deployment (for judges' remote access):** run the demo **locally**. For a shareable link, deploy **snapshot mode only** as a static export to Cloudflare Pages (free, no backend to crash). Do not host the live Python backend on a free tier for judging day; free tiers sleep or hit memory limits.

---

## 3. Visual identity & creative direction

### 3.1 Concept: "Vital Signs for Machines"

Hospital-grade calm applied to industrial equipment. A self-healing machine has a **pulse**, a **diagnosis**, a **treatment order**, and a **recovery**. This metaphor is meaningful (not decoration) because the backend literally does diagnose → treat → recover.

Design philosophy (5 rules):

1. **Calm by default, loud only when it matters.** 90% of the screen is quiet graphite. Colour is a signal, never decoration.
2. **Every pixel traces to data.** No hard-coded numbers. Each key metric has a provenance chip (model version / MLflow run / cycle).
3. **Show the decision, not just the prediction.** The Agent Ledger is the signature element.
4. **Motion explains state change.** Things animate when something *happened* (anomaly fired, work order created, machine healed), never idly.
5. **Dense but legible.** Instrument-panel density, editorial typography.

### 3.2 Signature elements (original, buildable)

| # | Element | What it is | Data source |
|---|---|---|---|
| 1 | **Fleet Field** | Grid of all engines as cells, sorted by urgency, colour = RUL band, each with a tiny pulse trace | RUL + health index per engine |
| 2 | **Pulse Trace** | ECG-style line whose rhythm/amplitude degrades with the real health index (derived from sensor drift/RUL). Not random | Real telemetry → health index |
| 3 | **Failure Horizon** | Timeline: engines on rows, predicted failure window as a bar (RUL ± tree-std uncertainty) | RF prediction + `estimators_` std ⚠️ confirm in repo |
| 4 | **Agent Ledger** | Append-only feed: `[cycle 187] Engine 42 → SEVERITY HIGH → WO-0031 created` with expandable "rules fired / evidence / thresholds" | Agent decision log |
| 5 | **Engine Schematic** | Stylised SVG turbofan cross-section with sensor hotspots (fan, LPC, HPC, combustor, HPT, LPT) that glow by anomaly contribution | Sensor → section mapping (documented) |
| 6 | **Heal Moment** | When a work order closes, the machine's pulse regularises and RUL resets with a short choreographed transition | Work-order closure + replay |
| 7 | **Champion/Challenger Strip** | Model Ops view comparing current vs retrained model metrics with a promotion verdict | MLflow runs |

3D/WebGL is **not** in the plan. A crisp SVG schematic is more reliable on any projector and more original than a generic spinning 3D engine. React Three Fiber is a stretch goal only if everything else is done.

### 3.3 Colour system (dark-only, high contrast, no neon)

| Token | Hex | Use |
|---|---|---|
| `--bg-0` | `#0A0C0F` | App background (graphite-black) |
| `--bg-1` | `#11141A` | Panels |
| `--bg-2` | `#181C24` | Raised / hover |
| `--line` | `#252B36` | 1px hairlines |
| `--text-0` | `#ECE8E1` | Primary text (warm bone, not pure white) |
| `--text-1` | `#A7ADB8` | Secondary |
| `--text-2` | `#6E7685` | Tertiary / axes |
| `--nominal` | `#6CC3A6` | Healthy (muted verdigris) |
| `--watch` | `#E3B04B` | Degrading (amber) |
| `--critical` | `#E4624A` | Imminent failure (vermilion) |
| `--agent` | `#8EA6FF` | Anything the agent did / AI-origin (periwinkle) |
| `--heal` | `#B5E8D5` | Recovery flash only |

Contrast: Phase 11 must verify ≥ 4.5:1 for text on every panel. State is never colour-only (also icon + label).

### 3.4 Typography (all free, via `next/font/google`)

- **UI:** IBM Plex Sans (industrial heritage, very legible).
- **Numbers/telemetry:** IBM Plex Mono with `font-variant-numeric: tabular-nums`.
- **One editorial accent:** Instrument Serif *italic* for the single hero phrase per page (e.g. "Engine 42 has **~18 cycles** left."). A serif accent inside a technical UI is the cheapest "premium" signal.
- Scale: 12 / 13 / 15 / 20 / 32 / 56. Large RUL numeral at 56–96 px.

Deliberately not Inter/Space Grotesk/Geist: avoids the generic-AI-dashboard look and Vercel look-alike.

### 3.5 Layout architecture

- **Desktop-first at 1440×900** (what judges see). Responsive down to tablet; mobile is a read-only status view.
- **Left rail** (56 px, icons only, labelled on hover) + **top status band** + **content** + **bottom replay dock**.
- **Command palette** (Ctrl+K): jump to any engine, work order, or page. This one feature signals "production software."

### 3.6 Navigation (4 destinations, grounded in real function)

| Route | Name | Answers |
|---|---|---|
| `/` | **Command Center** | How is the fleet right now? What did the agent do? |
| `/machines` and `/machines/[id]` | **Machines** | Why is this engine in trouble? When will it fail? |
| `/work-orders` | **Work Orders** | What did the agent order and what is its status? |
| `/model-ops` | **Model Ops** | Can we trust the model? Is it drifting? Did retraining help? |

Plus: a **"How it works" overlay** (pipeline diagram, one screen, for judges) and the **bottom replay dock** on every page.

### 3.7 Page-by-page direction

**Command Center.** Top band: Fleet Health Index, Engines at risk, Open work orders, Agent actions (last N cycles), Model error (RMSE). Centre: Fleet Field. Right: Agent Ledger (live). Bottom: Failure Horizon. First load plays a 1.2 s "systems online" sequence (numbers count up, grid cells fade in staggered by urgency), then goes quiet.

**Machine detail.** Hero: RUL numeral + interval + severity + state pill. Left: Engine Schematic. Centre: Telemetry Explorer (select sensors, brush zoom, anomaly bands, predicted-vs-true RUL trajectory). Right: Agent Timeline for this engine + its work order. A "Why?" drawer shows rule evidence and global feature importances.

**Work Orders.** Table + detail. Lifecycle: Created → Scheduled → In progress → Closed. Detail shows generated title, severity, trigger evidence, recommended action, due-by derived from RUL. "Simulate maintenance" button triggers the Heal Moment (this is the demo's emotional peak).

**Model Ops.** Champion/Challenger Strip, metric history across MLflow runs, predicted-vs-actual scatter, residual histogram, drift panel (sensor distribution shift), "Retrain" with visible progress and promotion verdict.

### 3.8 Component architecture

```
web/src/
  app/                      routes (above)
  components/
    shell/                  Rail, StatusBand, ReplayDock, CommandPalette
    fleet/                  FleetField, PulseTrace, FailureHorizon, AgentLedger
    machine/                RulHero, EngineSchematic, TelemetryExplorer, AnomalyBand, WhyDrawer
    workorders/             WorkOrderTable, WorkOrderDetail, HealMoment
    modelops/               ChampionStrip, MetricHistory, ScatterActualPred, DriftPanel, RetrainPanel
    primitives/             StateBadge, Metric, ProvenanceChip, Panel, Skeleton, Sparkline
  lib/
    api/                    typed client + zod schemas, data-mode switch (live|snapshot)
    store/                  replay clock (zustand), selection store
    design/                 tokens.ts, motion.ts (shared easing/durations)
```

### 3.9 Animation & interaction strategy

- **One motion vocabulary** in `lib/design/motion.ts`: 3 durations (120 / 240 / 600 ms), 2 easings (standard, emphasised), one spring. Everything imports from it.
- Allowed: staggered entrance on first load; number tween on change; state-colour crossfade; ledger entry slide-in with a 1.2 s highlight; Heal Moment.
- Forbidden: looping decorative animation, parallax, particle backgrounds, animated gradients.
- Respect `prefers-reduced-motion` (Phase 11 gate).
- Interaction: hover cross-highlighting (hover an engine in Fleet Field → its row in Horizon and Ledger entries light up). This shared-selection feel is what Streamlit cannot do.

### 3.10 Responsive strategy

| Width | Behaviour |
|---|---|
| ≥ 1280 | Full command center, 3 columns |
| 768–1279 | Ledger becomes a drawer; Fleet Field 2/3 width; rail stays |
| < 768 | Single column: status band → at-risk list → ledger; machine detail stacked; replay dock collapses to play/pause |

---

## 4. Best Claude Code skills (ranked)

Context-cost warning ✅: a skill's body is free until it runs, but its **description is loaded every turn**. Many skills = slower, noisier sessions. The `/doctor` checkup flags unused extensions by context cost. Sources: https://scalably.io/blog/claude-code-skills , https://code.claude.com/docs/en/skills.md

### S1. `frontend-design` (official, Anthropic) — **install**
1. URL: https://github.com/anthropics/claude-plugins-official (path `plugins/frontend-design/skills/frontend-design/SKILL.md`) ✅
2. Does: steers UI work away from templated "AI look" toward intentional aesthetic choices (type, colour, motion, composition).
3. Why for you: it is the anti-generic guardrail. **But** left alone it picks its own bold direction, so we pre-define the identity (section 3) and tell it to follow it.
4. Cost: free.
5. Compat: delivered through the plugin system; confirm with `/plugin` and `/skills` after install.
6. Install: `/plugin install frontend-design@claude-plugins-official` (see §9) ✅
7. Verify: appears in `/plugin` list and `/skills`.
8. CC usage: invoked in Phases 5–10 prompts with the instruction "follow `design/identity.md`; use the skill for craft, not for choosing a new direction."

### S2. `ui-ux-pro-max` (community, nextlevelbuilder) — **install, use once**
1. URL: https://github.com/nextlevelbuilder/ui-ux-pro-max-skill ✅
2. Does: searchable design-intelligence data (styles, palettes, font pairings, chart types, UX guidelines) via a Python `search.py`.
3. Why: good for sanity-checking chart-type choices and UX rules in Phase 3. Needs Python (you have it).
4. Cost: free, MIT ✅ (per x-cmd listing).
5. Risk: it can nudge every project toward the same "popular style." Use it as **reference**, not as the designer. Disable after Phase 3 if the context cost bothers you.
6. Install: `/plugin marketplace add nextlevelbuilder/ui-ux-pro-max-skill` then `/plugin install ui-ux-pro-max@ui-ux-pro-max-skill` ✅
7. Windows note ⚠️: the skill calls `python3`; on Windows the command may be `python`. If the skill fails, tell Claude Code to call `python`.

### S3. `web-design-guidelines` (Vercel Labs) — **install**
1. URL: https://github.com/vercel-labs/agent-skills ✅
2. Does: audits UI code against Vercel's Web Interface Guidelines (accessibility, performance, UX), outputs terse `file:line` findings. It fetches the latest rules from `raw.githubusercontent.com/vercel-labs/web-interface-guidelines` at run time ✅ (needs internet on your laptop, fine).
3. Why: free automated design/a11y reviewer for Phases 11–12.
4. Install: `npx skills add https://github.com/vercel-labs/agent-skills --skill web-design-guidelines` ✅
5. Verify: `/skills` lists it. Run it on one component.

### S4. `vercel-react-best-practices` (Vercel Labs) — **install**
1. Same repo ✅. 40+ React/Next.js performance rules ranked by impact.
2. Why: protects Phase 10–12 performance (re-renders, bundle size) — important because live streaming UIs re-render a lot.
3. Install: run `npx skills add vercel-labs/agent-skills` and pick the skills interactively ⚠️ (exact `--skill` name varies in listings; interactive is safest).

### S5. Chrome DevTools bundled skills — **comes with plugin (§5 P2)**
Install the plugin, then run `/skills` to see what was bundled. Use for accessibility and performance debugging in Phase 12.

### S6. **Your own project skill: `agentware-design`** — **most valuable, write it in Phase 3**
`.claude/skills/agentware-design/SKILL.md` encodes tokens, motion rules, component rules, and "never fake data." Claude Code reads it automatically on UI work. This beats any third-party skill because it is specific to *your* product. Format reference ✅: skills live in `.claude/skills/<name>/SKILL.md` (project scope) per https://code.claude.com/docs/en/skills

**Skills I deliberately do not rank:** large "mega-bundles" of 50–100 skills. Cost > benefit (see warning above).

---

## 5. Best Claude Code plugins (ranked)

Plugins bundle skills/agents/commands/hooks/MCP servers. Installed inside Claude Code with `/plugin ...`.

| Rank | Plugin | Install | Cost | Why |
|---|---|---|---|---|
| P1 | **frontend-design** (official) | `/plugin install frontend-design@claude-plugins-official` ✅ | Free | Installs S1 |
| P2 | **chrome-devtools-mcp** (Google) | `/plugin marketplace add ChromeDevTools/chrome-devtools-mcp` then `/plugin install chrome-devtools-mcp@chrome-devtools-plugins` ✅ | Free | MCP + bundled skills: perf traces, console, network, a11y. Requires Node 20.19+ ✅. Install in Phase 12, not earlier |
| P3 | **ui-ux-pro-max** | see S2 ✅ | Free | Phase 3 reference |
| P4 | **context7** | `/plugin install context7@claude-plugins-official` ✅ (or use the MCP route in §6) | Free tier; free API key gives higher limits ✅ | Current Next.js / Motion / ECharts docs instead of stale memory |
| P5 | **code-review** (official) | listed in the official marketplace per a read of `marketplace.json` ⚠️ — confirm in `/plugin` → Discover | Free | PR-style review before you merge each phase. Optional |

How the official marketplace works ✅: `claude-plugins-official` is registered automatically; if `/plugin install ...@claude-plugins-official` says "marketplace not found", run `/plugin marketplace add anthropics/claude-plugins-official`. Sources: https://designrevision.com/blog/official-claude-code-plugins , https://app.aitmpl.com/plugins/claude-plugins-official

Trust rule ✅ (from the official directory): *"Make sure you trust a plugin before installing."* All five above come from Anthropic, Google, Upstash, or an open repo you can read. Skim each `SKILL.md` once.

---

## 6. Best MCP servers (ranked)

MCP servers are **not** installed with `/plugin`. They are registered with `claude mcp add` or a project `.mcp.json`. Each server's tool list consumes context. Disable unused ones with `/mcp`.

### M1. Playwright MCP (Microsoft) — **install now**
1. URL: https://github.com/microsoft/playwright-mcp ✅ docs: https://playwright.dev/mcp/clients/claude-code
2. Does: lets Claude Code drive a real browser (navigate, click, screenshot) using accessibility snapshots ✅.
3. Why: **Claude Code must look at what it builds.** This is the single highest-value tool for frontend quality. Screenshot → critique → fix loop.
4. Cost: free, Apache-2.0 ✅.
5. Install (macOS/Linux form) ✅: `claude mcp add playwright npx @playwright/mcp@latest`
6. **Windows (native, not WSL) ✅**: `npx` needs a `cmd /c` wrapper or you get "Connection closed." Because `claude mcp add` can mangle `/c` into `C:/` ✅ (known issue), use the `.mcp.json` file in §9 instead of the CLI.
7. Also run: `npx playwright install chromium`
8. Verify: `/mcp` shows `playwright` as connected. Ask: "open http://localhost:3000 and take a screenshot."
9. CC usage: every UI phase ends with "screenshot at 1440×900 and 768×1024, critique against `design/identity.md`, fix, re-shoot."

### M2. shadcn MCP (official) — **install now**
1. URL: https://ui.shadcn.com/docs/mcp ✅
2. Does: Claude browses the shadcn registry and installs components correctly (no hallucinated props).
3. Config ✅: `.mcp.json` entry `{"command":"npx","args":["shadcn@latest","mcp"]}`; or `pnpm dlx shadcn@latest mcp init --client claude`. On Windows wrap with `cmd /c`.
4. Cost: free. Verify: `/mcp` → shadcn "Connected" ✅.
5. Needs: shadcn initialised in the Next app (Phase 4 does this) — register the server after Phase 4 scaffolds `web/`.
6. Use only the **official** one (see §8 for lookalikes).

### M3. Context7 (Upstash) — **install now**
1. URL: https://github.com/upstash/context7 ✅
2. Does: injects up-to-date library docs into context.
3. Why: Next.js and Tailwind change fast; Claude's memory of them is stale. Prevents broken scaffolds.
4. Cost: works without a key; free key recommended for rate limits ✅.
5. Install ✅: `claude mcp add --scope user context7 -- npx -y @upstash/context7-mcp` (Windows: put `cmd /c` before `npx`, or use the plugin P4).
6. Auto-use rule ✅: add to CLAUDE.md: "Use context7 for library/API docs and setup steps." (Prompt 00 does this.)

### M4. Chrome DevTools MCP (Google) — **install in Phase 12**
Installed via plugin P2. Gives performance traces (LCP etc.), console/network inspection ✅. Overlaps with Playwright for screenshots, so keep it for **performance and debugging only**.

### M5. Motion MCP — *optional, skip by default*
✅ motion.dev offers a free docs MCP at `https://mcp.motion.dev` (per Motion's README). Context7 already covers Motion docs. Add only if animation work stalls.

**Not MCP, still needed:** MLflow is read through your Python code via FastAPI. You do not need an MLflow MCP server.

---

## 7. Recommended frontend libraries & dependencies (these are npm/pip packages, not Claude tools)

| Layer | Pick | Why | Status |
|---|---|---|---|
| Framework | **Next.js (App Router) + TypeScript** | You already know it | ⚠️ Claude Code must fetch current scaffold flags via Context7 |
| Styling | **Tailwind CSS** + CSS variables from §3.3 | Tokens-first | ⚠️ |
| Components | **shadcn/ui** (Radix-based, copied into repo) | Accessible primitives, command palette (`Command`), no lock-in | ✅ official MCP exists |
| Animation | **Motion** — `npm i motion`, `import { motion } from "motion/react"` | Springs, layout animation, scroll; renamed from Framer Motion; needs React ≥ 18.2 ✅ https://motion.dev/docs/react-installation | Core is free; **Motion+ is a paid one-time add-on; do not buy it** ✅ |
| Icons | **lucide-react** | Consistent, tree-shakeable | ⚠️ |
| Telemetry charts | **Apache ECharts** (canvas) via thin wrapper | Handles thousands of points, brush/zoom, markAreas for anomaly bands | ⚠️ |
| Hero visuals | **Hand-built SVG + d3-scale / d3-shape** | Pulse Trace, Fleet Field, Schematic must be bespoke; this is what looks original | ⚠️ |
| Data fetching | **TanStack Query** + **zod** | Typed, cached, easy mode-switch | ⚠️ |
| Client state | **zustand** | Replay clock + selection | ⚠️ |
| Fonts | `next/font/google`: IBM Plex Sans, IBM Plex Mono, Instrument Serif | Free, self-hosted at build | ⚠️ |
| API | **FastAPI + uvicorn**, SSE via `StreamingResponse` | You already use FastAPI | ⚠️ |
| E2E / visual | **@playwright/test** with `toHaveScreenshot()` | Built-in visual regression, no paid service ✅ https://playwright.dev/docs/test-snapshots | ✅ |
| Accessibility | **@axe-core/playwright** | Automated a11y in tests ✅ https://playwright.dev/docs/accessibility-testing (automation catches only some issues; manual checks still needed) | ✅ |
| 3D (stretch only) | React Three Fiber | Only if all phases are done | skip by default |

Visual regression caveat ✅: Playwright warns screenshots differ across OS, browser version, headless mode and hardware. Generate and compare baselines **on the same laptop**.

---

## 8. Tools you should NOT install (and why)

| Tool | Why not |
|---|---|
| Figma MCP / Canva MCP | You have no design file; adds auth friction. The design system is code-first (§3). Revisit only if a teammate designs in Figma |
| `shadcn.io` MCP (Pro registry) | Third-party, not affiliated with shadcn/ui ✅ (its own page says so), Pro plans paid. Use the official one |
| `jpisnice/shadcn-ui-mcp-server` | Community duplicate of the official server; wants a GitHub token for rate limits ✅. Redundant |
| Puppeteer MCP | Redundant with Playwright |
| Second browser tool (Claude in Chrome) | Your constraint is Claude Code in VS Code. Playwright covers it |
| Motion+ (paid) | Not needed for this scope |
| MUI / Chakra / Ant Design | They produce the generic look you are trying to escape |
| Lottie packs, particle libs, Spline, animated-gradient kits | Decorative; against design rule 4 |
| Three.js / R3F by default | Risk > reward; SVG schematic wins on reliability |
| Large community skill mega-bundles | Context cost every turn ✅ |
| Hosting the live Python backend on a free tier for judging | Sleep/memory limits; use local + static snapshot |
| Any "AI UI generator" SaaS | Paid, off-repo, breaks your "all code through Claude Code locally" rule |

Also **do not** rewrite model code, re-train models just for the UI, or change MLflow tracking URIs.

---

## 9. Complete installation guide (PowerShell, exact order)

### 9.1 Preflight
```powershell
node -v          # need >= 20.19 (Chrome DevTools MCP requirement)
npm -v
python --version
git --version
claude --version
claude update    # get the current Claude Code
git checkout -b frontend-v2
```
If `claude` is not found, install per https://code.claude.com/docs (do not guess other sources).

### 9.2 Start Claude Code in the repo root
```powershell
cd C:\path\to\agentware
claude
```

### 9.3 Plugins (type these **inside** Claude Code)
```text
/plugin install frontend-design@claude-plugins-official
/plugin marketplace add nextlevelbuilder/ui-ux-pro-max-skill
/plugin install ui-ux-pro-max@ui-ux-pro-max-skill
/plugin install context7@claude-plugins-official
```
If the first line errors with "marketplace not found":
```text
/plugin marketplace add anthropics/claude-plugins-official
```
**Later, in Phase 12 only:**
```text
/plugin marketplace add ChromeDevTools/chrome-devtools-mcp
/plugin install chrome-devtools-mcp@chrome-devtools-plugins
```
Restart Claude Code after installs ✅ (the DevTools README says restart to load the MCP + skills).

### 9.4 Skills from Vercel (run in a normal PowerShell, repo root)
```powershell
npx skills add https://github.com/vercel-labs/agent-skills --skill web-design-guidelines
npx skills add vercel-labs/agent-skills
```
(Second command is interactive; tick `vercel-react-best-practices`.) These land in `.claude/skills/` for Claude Code ✅.

### 9.5 MCP servers — create `.mcp.json` in the repo root
Windows-safe (uses the `cmd /c` wrapper the official docs require on native Windows ✅):
```json
{
  "mcpServers": {
    "playwright": {
      "command": "cmd",
      "args": ["/c", "npx", "@playwright/mcp@latest"]
    },
    "context7": {
      "command": "cmd",
      "args": ["/c", "npx", "-y", "@upstash/context7-mcp"]
    }
  }
}
```
Add shadcn **after Phase 4** (once `web/` exists):
```json
    "shadcn": {
      "command": "cmd",
      "args": ["/c", "npx", "shadcn@latest", "mcp"]
    }
```
(If you installed the Context7 plugin P4, delete the `context7` entry to avoid a duplicate.)

Browsers for Playwright:
```powershell
npx playwright install chromium
```
Claude Code asks you to approve project-scoped MCP servers the first time ✅ — approve them.

### 9.6 Backend additions (Phase 4 will do this, listed for completeness)
```powershell
pip install fastapi uvicorn[standard]
```
Add to `requirements.txt`. Do not upgrade your existing pinned packages.

### 9.7 Frontend dependencies (Phase 4 does this inside `web/`)
```powershell
npm i motion lucide-react zustand @tanstack/react-query zod echarts d3-scale d3-shape
npm i -D @playwright/test @axe-core/playwright
```

---

## 10. Configuration & verification guide

Run these in order. **Do not proceed to Phase 3 until every row passes.**

| # | Check | How | Pass looks like |
|---|---|---|---|
| 1 | Claude Code version | `claude --version` | Prints a version; `claude update` says up to date |
| 2 | Plugins loaded | `/plugin` | frontend-design, ui-ux-pro-max, context7 listed as installed/enabled |
| 3 | Skills visible | `/skills` | Lists frontend-design, ui-ux-pro-max, web-design-guidelines, vercel-react-best-practices |
| 4 | MCP connected | `/mcp` | `playwright` and `context7` = connected |
| 5 | Playwright works | Prompt: "Open https://example.com and screenshot it" | A screenshot is returned |
| 6 | Context7 works | Prompt: "use context7: how do I scaffold a Next.js App Router project with Tailwind?" | Answer cites fetched docs |
| 7 | Extension cost sanity | `/doctor` | No red flags about excessive extension cost ✅ |
| 8 | Backend still runs | `streamlit run <your app>` | Existing app unchanged |

Troubleshooting:

- Server listed but never connects on Windows → missing `cmd /c` wrapper ✅.
- `/c` turned into `C:/` in saved config → edit `.mcp.json` by hand ✅ (known CLI quirk).
- Server timeouts on first run → first `npx` download is slow; retry. Setting `MCP_TIMEOUT` is a documented workaround ✅.
- Skill not appearing → restart Claude Code; check `.claude/skills/<name>/SKILL.md` exists ✅.

**Compatibility statement.** I cannot see your Claude Code version. Everything above matches the docs as retrieved on 2026-11-29. One relevant change ✅: from v2.1.198 the `/agents` interactive wizard was removed; define subagents by asking Claude to write the file or by creating `.claude/agents/*.md` directly (Prompt 00 does this).

---

## 11. Step-by-step Claude Code workflow

Working method for **every** phase:

1. `git checkout -b phase-N-name` (or commit before starting).
2. Start a **fresh** Claude Code session per phase (`/clear` or new terminal) so context stays clean. Each prompt re-reads the audit + design docs, so no memory is lost.
3. Paste the phase prompt. Let it work. Do not interrupt unless it touches forbidden files.
4. Run the phase's verification list yourself (2–5 minutes).
5. Commit. Move on. If a phase fails verification, fix **in that phase** before continuing.

| Phase | Output | Time (rough) | Risk |
|---|---|---|---|
| 1 Audit | `docs/frontend/00-audit.md` | 20 min | Low |
| 2 Install & verify | `.mcp.json`, `docs/frontend/01-tooling.md` | 20 min | Windows MCP quirks |
| 3 Design system | `design/identity.md`, tokens, project skill | 40 min | Over-design |
| 4 Architecture & shell | `api/`, `web/`, shell, replay clock, snapshot mode | 2–3 h | **Biggest phase.** Backend wiring |
| 5 Command Center | Fleet Field, Ledger, Horizon | 2 h | Perf with 100 engines |
| 6 Machine & telemetry | Machine page, Telemetry Explorer | 2 h | Chart perf |
| 7 RUL & anomaly | RUL hero, Schematic, Why drawer | 1.5 h | Data availability |
| 8 Work orders | Table, detail, Heal Moment | 1.5 h | State consistency |
| 9 Model Ops | Champion strip, drift, retrain | 2 h | Retrain duration |
| 10 Motion & polish | Choreography | 1.5 h | Over-animation |
| 11 Responsive & a11y | Breakpoints, contrast, keyboard | 1.5 h | Late layout bugs |
| 12 QA | Playwright tests, perf, baselines | 2 h | Flaky screenshots |
| 13 Demo optimisation | Snapshots, start script, script, backup video | 1.5 h | Skipping it |

Estimates are mine, not measured. If you have less time, **cut Phase 9's retrain button first, then Phase 7's schematic**, never Phases 4, 5, 8, 12, 13.

**Parallelism with subagents.** Subagents are documented ✅ (Explore, Plan, general-purpose built in; custom ones are Markdown files in `.claude/agents/`). Use them for independent work only: audits (Phase 1), review/critique, test writing. Do not parallelise edits to the same files.

---

## 14. Final testing & hackathon judging checklist

### 14.1 Scoring rubric (0–5 each; ship gate = no category below 3, average ≥ 4)

Score from **five viewpoints**. Have a teammate play each role for 5 minutes; Claude Code can run the same rubric via the `design-critic` subagent from screenshots.

| Category | World-class UI/UX designer | Principal frontend engineer | First-time user | Technical judge | Investor |
|---|---|---|---|---|---|
| Visual quality | Hierarchy, spacing, restraint | Pixel consistency, tokens used everywhere | "Looks professional" | Not generic | "Feels like a product" |
| Originality | Distinct identity, not template | Custom visuals, not just library defaults | Memorable | Signature element | Brand-able |
| Usability | Clear first action | Predictable interactions | Can find an engine in < 10 s | Can inspect a decision | Understands value in 30 s |
| Functional completeness | — | All routes load, no dead buttons | No confusing empty states | Loop works end-to-end | Demo shows closed loop |
| Real data integration | — | Zero hard-coded numbers (grep check) | — | Provenance visible | Credible |
| Animation quality | Purposeful, 60 fps | Reduced-motion honoured | Not distracting | — | — |
| Responsiveness | 1440 / 1024 / 390 clean | No horizontal scroll | Works on phone view | — | — |
| Performance | — | LCP < 2.5 s locally, no jank on stream | Feels instant | — | — |
| Accessibility | Contrast, focus rings | axe: 0 serious/critical | Keyboard works | — | — |
| Demo reliability | — | Snapshot mode verified | — | No blank states | No awkward waits |

### 14.2 Mechanical gates (run before every demo)

- [ ] `grep` shows no hard-coded engine/RUL/metric numbers in `web/src` (only labels).
- [ ] `npm run build` passes, `npm run lint` clean.
- [ ] `npx playwright test` passes (smoke + visual + a11y).
- [ ] Axe: no serious/critical violations on all 4 routes. Remember automation finds only part of the issues ✅.
- [ ] Live mode and **snapshot mode** both run the full demo script.
- [ ] Wi-Fi **off** → demo still runs (snapshot mode + local fonts).
- [ ] Streamlit fallback still launches.
- [ ] Backup screen-recording of the full demo exists on the desktop **and** a USB/phone.
- [ ] Browser zoom/resolution tested on the projector or a 1080p external monitor.
- [ ] Notifications off, bookmarks bar hidden, dark mode OS-level consistent.

### 14.3 Features that impress judges most (in order)

1. **Agent Ledger with "why"** — transparent autonomous decisions (technical judges).
2. **Heal Moment** — closed loop in one gesture (everyone).
3. **Failure Horizon with uncertainty** — shows you understand model confidence (ML-aware judges).
4. **Champion/Challenger retrain with promotion verdict** — real MLOps (investors, engineers).
5. **Command palette + hover cross-highlight** — production-grade feel.
6. **Snapshot-mode resilience** — mention it; engineers love it.

---

## 15. Recommended live demonstration sequence (5 minutes)

| Time | Screen | Say / do |
|---|---|---|
| 0:00–0:30 | Command Center (first-load sequence) | "Fleet of N turbofan engines from NASA C-MAPSS. Everything you see is real model output replayed in real time." |
| 0:30–1:15 | Fleet Field + Failure Horizon | Hover an amber engine: cross-highlight. "Random Forest predicts RUL; bars show uncertainty." |
| 1:15–2:00 | Agent Ledger | Press play on replay dock; an engine crosses threshold; ledger entry appears. Expand "why": "rules fired, evidence, thresholds. Fully auditable, no black box." |
| 2:00–3:00 | Machine detail | Click that engine. Schematic hotspot glows; telemetry shows anomaly band; RUL trajectory vs ground truth. "Isolation Forest flagged this sensor group N cycles before the RUL rule did." |
| 3:00–3:45 | Work Orders → **Simulate maintenance** | Heal Moment: pulse regularises, RUL resets. "Detect → decide → act → recover." |
| 3:45–4:30 | Model Ops | "Drift detected → retrain → challenger vs champion." Click Retrain (or replay a prior run); promotion verdict. |
| 4:30–5:00 | "How it works" overlay + close | Pipeline diagram; one-line stack; "Streamlit fallback and snapshot mode exist so this never fails." |

Rehearse three times. Have the **pre-chosen engine ID** written on a sticky note (the one whose replay produces the cleanest story). If anything breaks: switch `DATA_MODE=snapshot` → if that breaks, Streamlit → if that breaks, play the backup recording and keep talking.

---

## Sources

- Claude Code skills docs: https://code.claude.com/docs/en/skills
- Claude Code subagents docs: https://code.claude.com/docs/en/sub-agents
- Claude Code MCP docs (Windows `cmd /c`): https://docs.anthropic.com/en/docs/claude-code/mcp
- Official plugin marketplace: https://github.com/anthropics/claude-plugins-official
- Playwright MCP: https://github.com/microsoft/playwright-mcp , https://playwright.dev/mcp/clients/claude-code
- shadcn MCP: https://ui.shadcn.com/docs/mcp
- Context7: https://github.com/upstash/context7
- Chrome DevTools MCP: https://github.com/ChromeDevTools/chrome-devtools-mcp , https://developer.chrome.com/docs/devtools/agents/get-started
- ui-ux-pro-max: https://github.com/nextlevelbuilder/ui-ux-pro-max-skill
- Vercel agent skills: https://github.com/vercel-labs/agent-skills
- Motion for React: https://motion.dev/docs/react-installation
- Playwright visual comparisons / accessibility: https://playwright.dev/docs/test-snapshots , https://playwright.dev/docs/accessibility-testing
- Streamlit custom components & positioning: https://docs.streamlit.io/develop/concepts/custom-components/overview , https://docs.streamlit.io/get-started/why-streamlit.md
