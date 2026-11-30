# Frontend architecture (web/)

Built 2026-11-29 to 2026-11-30 on branch `frontend-v2`. Frontend only: nothing outside `web/`, `scripts/`, `docs/frontend/`, `design/`, `.claude/`, `.mcp.json` and `.gitignore` was changed. The control plane, database, Docker files, tests and `dashboard.html` are untouched (`GET /` on :8088 still returns 200).

## What it is

A Next.js 16 (App Router, TypeScript, Tailwind v4, ESLint, `src/`) app that reads the existing control-plane endpoints through a same-origin proxy and shows them in the "Chain of Custody" identity (`design/*`).

```
browser -> Next (web/) -- rewrite /ns/:path* --> control plane :8088 (unchanged)
               |  live mode:     fetch() + ReadableStream with X-NightShift-Token and X-NightShift headers
               |  snapshot mode: /snapshots/<file> route handler -> web/snapshots/*.json (captured real responses)
```

| Piece | File |
| --- | --- |
| Proxy and `compress: false` | `web/next.config.ts` |
| Token layer (imported, not copied) | `src/app/globals.css` imports `design/tokens.css`; Tailwind colours bound to tokens in `@theme inline` |
| Fonts (self-hosted) | `@fontsource/ibm-plex-sans`, `ibm-plex-mono`, `instrument-serif` imported in `src/app/layout.tsx` |
| Schemas from real shapes | `src/lib/api/schemas.ts` (zod, loose objects) |
| Derived values | `src/lib/api/derive.ts` (gate word, truncation rule, remaining time, meter level) |
| SSE parsing and stream with reconnect | `src/lib/api/sse.ts`, `src/lib/api/stream.ts` |
| Token check, snapshot loader | `src/lib/api/client.ts`, `src/lib/api/snapshot.ts` |
| State (zustand, nothing persisted) | `src/lib/store/index.ts` |
| Mode wiring | `src/lib/use-data-source.ts`, `src/lib/config.ts` (`NEXT_PUBLIC_DATA_MODE=live\|snapshot`, default snapshot) |
| Shell | `src/components/shell/*` (rail, state band, operator toggle and banner, token gate, command palette) |
| Panels and routes | `src/components/panels/index.tsx`, `src/components/pages.tsx`, `src/app/**/page.tsx` |

## Decisions (each came from evidence)

1. **`compress: false`** in `next.config.ts`. With compression, the proxy buffers SSE (lag 1.2 to 6.2 s). `tests/live-sse.spec.ts` fails if events arrive batched; proven to fail with `compress: true` (lags 5908, 4182, 2714, 1268 ms).
2. **`fetch()` streaming, not `EventSource`.** `EventSource` cannot send headers, which would put the token in the URL. ESLint bans `EventSource`.
3. **The token lives in memory only.** Typed into a password field, held in a zustand store with no `persist`. Not in a URL, storage, cookie, env var, the bundle or snapshots. A reload forgets it (tested, including a scan of every script the page loaded).
4. **Read-only.** There is no POST helper in the client. A live test fails if any non-GET request is sent.
5. **Operator mode is a store and a banner only.** Off at load, never persisted, live mode only, solid amber banner, typed `by` and `reason` required by `canWrite()`. No write buttons exist, because the approve, deny, kill and unkill response shapes were never observed.
6. **`cacheComponents` and `partialPrefetching` removed** from the generated config. With `cacheComponents` on, Next 16 dev logged a console error (`Could not validate that a segment in your UI has instant navigation`) and fired its stack-frame POST in live mode; this app is a client-rendered console and gains nothing from it.
7. **Rail width 196px** (`globals.css` override of `--rail-w`). `design/tokens.css` says 132px, which clipped "Decisions and approvals" and wrapped the key hints. `design/` was not edited for this; the override is documented here.
8. **`turbopack.root` is the repo root** so `design/tokens.css` can be imported from `web/src/app/globals.css`.
9. **Snapshots are served by a route handler** (`src/app/snapshots/[file]/route.ts`, allowlisted file names) from `web/snapshots/`, which stays gitignored. A fresh clone has none, so snapshot mode shows an error frame with the capture command. Un-ignoring them is a decision for the owner (scan: `node scripts/capture-snapshots.mjs scan web/snapshots`).

## Real-shape rules implemented

- Gate word: `allowed` gives `ALLOWED`; otherwise `NEEDS APPROVAL` only when an approval with the same `incident_id` and `action` is pending, `APPROVAL <status>` when it is not, else `DENIED`. `gate[].outcome` (`ok` or `denied`) is shown as received.
- `rule_ids`: allowed rows show one collapsed `R1-R9 checked` control; denied rows list only the failing rules.
- Truncation: a value is cut only if it is a **string ending in `...`**; complete `args` and `result` are objects.
- Approval `evidence[]` items are event summaries with real event ids (`evt <id>` chips); `plan_steps[]` are `{step_id, action, args, cites}`.
- A gate row links to its `evaluate` trace event only on exact equality of `ts`, `incident_id` and `action`; otherwise it says `no source in API`.
- Expired approvals (`status: "expired"`, observed live) show `EXPIRED` and `expired: denied`.

## Running it

- `powershell -File scripts/start-frontend-demo.ps1 -Mode snapshot|live [-Port 3000]` builds, starts and prints health; `-Stop` stops it. Run it from a PowerShell prompt, not piped through another process (the hidden server inherits the caller's output handle).
- `node scripts/capture-snapshots.mjs capture --label incident` captures and scans before writing.
- `node scripts/check-frontend.mjs [--bundle]` greps the source (and the build for the token) for banned patterns.
- `node scripts/screenshot-routes.mjs --base <url> --prefix <name> [--size 768x1024] [--token-file f] [--operator]`.
- `cd web && npm run lint`, `npx tsc --noEmit`, `npx playwright test` (live tests need `NS_TEST_TOKEN` or `NS_TEST_TOKEN_FILE` and the stack; without it they are skipped with a message).
- Offline proof: `NODE_OPTIONS="--require <repo>/scripts/block-network.cjs" node node_modules/next/dist/bin/next build` refuses every non-loopback connection and logs it.

## Blocked or not built (needs a backend change or an observation that does not exist)

| Item | Why |
| --- | --- |
| Approve, deny, kill and unkill buttons | Response shapes never observed (no state change was made); the Operator store gates them but no button exists |
| Hash chain and verification | The live stream carries no `hash` or `prev_hash`; saved-trace verification (`/trace` from `traces/examples`) is not built in this phase |
| Replay dock in snapshot mode | Not built; snapshot mode shows the final captured state and the recorded events at once |
| `/report` saved files (morning report, scenarios, Trap Pack) | Not loaded; they are files outside `web/` and need a read path decided by the owner |
| Incident history, correlator groups, journal, DB-vs-file trace agreement | Not exposed by any endpoint |
| Rule glossary on focus | Not built |

## Engagement pass (Console timeline, marks, replay) - 2026-11-30

- **IncidentTimeline** (`src/components/timeline/index.tsx`, logic in `src/lib/timeline.ts`): a horizontal track built from REAL trace events. Phase grouping is a deterministic map from each event's own `actor` and `tool` (detect, hypothesise, gate, approval, act, report); gate nodes are one per `evaluate` event with tier and failed rule ids; the approval node follows the real approval status, with a countdown ring only when `requested_at` and `expires_at` exist (a replay never has a ring). New nodes use `ns-enter` (240 ms, transform and opacity) and the newest keeps a 1.2 s highlight; reduced motion removes both and keeps a static 2px marker.
- **`run_id` is the agent PROCESS, not the incident.** The first live run showed one "Detect, 60 events" node because later unrelated events share the run id. The timeline now filters by `incident_id` plus the detect events that immediately precede the incident's first event (test: injected same-run events add no nodes; fails against the old filter). If the incident's events are older than the 60 the stream replays, only its real approval is shown, with a note.
- **Replay** reads the saved example runs through read-only routes (`src/app/replay`, files in `traces/examples/`, never modified). It is separate from live data: the band shows `REPLAY`, a banner says "REPLAY OF A RECORDED RUN ... steps are paced, not real time", and the data below the timeline is labelled as not part of the replay. It is reused on the Trace chain page as a hash-sealed chain (stored `prev_hash` against the previous stored `hash`; no recompute in the browser).
- **Marks:** summary header strip from received fields only, four numerals, hypothesis confidence bars, gate-outcome strip with counts, compact budgets, Evidence panel ("N saved runs, M events" counted from the files).
- **Colour discipline changes after the critic:** a full budget bar on a closed incident and the supported-hypothesis bar no longer use alarm or state colour; opacity dimming was tried for the "not part of the replay" area and removed because it failed axe colour contrast.
- **Dev note:** `next dev` reloads continuously while a tool writes files under the repo root (Turbopack root is the repo, for the token import). Use production builds (`scripts/start-frontend-demo.ps1`) for screenshots.

## Dashboard, route map, icons, fixtures (2026-11-30)

- **Routes:** `/` is the **Dashboard** (home); the live incident view is the **Console** at `/console`. Query strings (`?snapshot=`, `?run=`) are read by whichever page they land on. Shortcuts: `g h` Dashboard, `g c` Console.
- **Dashboard data rules:** only `/api/state` and `/api/events` (accumulated in memory and labelled "since page load"; the backlog the stream replays on connect is not counted: the control plane sends a snapshot, then the backlog, then the next snapshot), ledger counts and `approvals` from the API, and the saved example traces labelled "recorded runs". There is no incident-history endpoint, so there is no history, trend or "last 7 days" (a test fails if such wording appears). Each chart states its source and window in its panel; each has a "View as table" control and a text alternative. Charts are hand-built SVG with `d3-scale` for the maths; labels are HTML text at a fixed size (an earlier all-SVG version rendered labels at 7-8 px). The gate chart's axis is visible and runs 0..max(4, largest tier count), so one decision is never a full bar.
- **Focal point:** when an approval is pending, a wide amber card at the top shows action, tier, failed rules, countdown ring and the evidence link; otherwise nothing is tinted and the KPI band and gate chart lead. Closed approvals (expired) are neutral history.
- **Money:** one figure everywhere: the API's own leading figure from `cost.label` (`$0.0000` before any model call, `$0` after). **Over-limit budgets** on a closed incident read `over limit (n / max)` neutrally with "value reported by the API".
- **Icons:** `scripts/generate-icons.mjs` writes `src/app/icon.svg`, `icon1.png` (32), `apple-icon.png` (180) and `favicon.ico` (16/32/48 PNGs) from one geometry and the token colours, and prints the contrast (bone 15.10:1, agent 7.95:1, tile edge 3.70:1 against the tile). `title.template` is `%s · NightShift`; the home route sets an absolute title because the template does not apply to a page in the layout's own segment. `theme-color` is `--bg-0`. `docs/frontend/icon-preview.html` is the static preview (not an app route).
- **Fixture control plane:** `web/tests/fixtures/fake-control.mjs` replays responses CAPTURED from the real control plane (a pending approval, which the running stack no longer has). It is not a live stream: every response carries `X-Fixture: captured-response-not-live`. `NS_CONTROL_URL` (tests only) points the proxy at it; `scripts/start-fixture-demo.ps1` runs it; `scripts/screenshot-pending-fixture.mjs` takes screenshots that carry a visible FIXTURE banner.
- **Test projects:** `snapshot`, `live` (needs the stack and a token), `fixture`, `prod` (against a running production build, default :3300).

## Trace Chain: in-browser hash-chain verification (2026-11-30)

**Result on all 99 events (4 recorded runs): every run verifies.** The browser check, the authoritative `python -m nightshift verify-trace`
and an independent Node check (the canonical body cut from the line, no canonicaliser) agree. A one-character edit is caught by the
browser and by `verify-trace` at the same event (seq 4, line 5). Full output: `docs/frontend/verify-trace-result.md`.

- **Evidence bundles:** `scripts/sync-evidence.mjs` copies `traces/examples/*.jsonl` byte for byte into `web/public/evidence/` (sha256
  checked after writing; the originals are only read), writes `manifest.json` (events, bytes, sha256, head hash per run), and a
  `.gitattributes` that keeps line endings untouched. `/replay` also reads these copies now.
- **The check** (`web/src/lib/chain/`): `canonical.ts` mirrors `src/nightshift/canonical.py` (sorted keys by code point, ASCII-only
  strings with Python's escapes including DEL, plain-decimal numbers, refusal of non-finite numbers and of integers beyond 2^53);
  `verify.ts` mirrors the file-level `verify-trace`: each line's own hash `sha256(prev_hash + canonical_json(event without hash))`, the
  line being exactly the canonical JSON of the event, then seq 0..n-1, run id = file stem, genesis `prev_hash`, and every link. Faults are
  reported in the backend's order and wording ("line N hash does not match its contents"; the UI adds "(seq N-1)").
- **Proof the canonicalisation matches:** byte-for-byte canonical-form equality on all 99 lines; mutations of the canonicaliser (key
  order, float formatting, non-ASCII escaping) each make the real data fail; `scripts/verify-canonical-parity.mjs` runs the real
  `canonical_json` against the browser code on 39 tricky values: 37 identical, 2 integers beyond 2^53 refused by the browser by design.
- **Honest limits, shown in the UI:** "Browser check. `verify-trace` is the authoritative check." It proves internal consistency, not
  authorship: a rewrite that re-seals every later hash verifies, which only an anchored head hash exposes (the manifest column; the real
  anchor is git history or another copy). It does not run the backend's schema validation. The live stream has no hashes, so nothing
  live is verified (the lower panel says so).
- **Visual:** the link is a hairline carrying the 8-character `prev_hash`, the only element that changes colour on verification; rows have
  fixed integer heights (1px rules at fractional positions had anti-aliased unevenly, so identical links looked different). A broken link
  is a 2px vermilion rule labelled "chain broken at seq N"; later events are neutral and say "unverified after break" once. A re-sealed
  copy keeps a neutral rail, marks the head, and shows both head hashes.
- **Tamper demonstration (copy in memory, never the file):** edit only (that event fails its own hash); edit and recompute that event's
  hash (the next link breaks); edit and re-seal every later hash (verifies internally; head hash differs from the manifest, never green).
  A sticky "DEMONSTRATION ON A COPY" label; Reset restores the real chain.
- **Sweep:** 600 ms in total however long the chain, stopping at the first break; instant with reduced motion.
- **Back-links:** gate rows link to their `evaluate` trace event (`/trace?event=`), trace events link back to the gate row
  (`/gate#gate-<event id>`, exact ts + incident + action join) and to the approval that cites them (`/gate#approval-<id>`).
- **Video** `docs/frontend/videos/trace-chain-verify-tamper-1440.webm` (about 45 s, snapshot mode, production build): the all-runs table
  (4 of 4 verified, 99 events); the chain of run `run-20261129T103631Z-71fe12`; **Verify chain** pressed, links taking their result one
  after another; event seq 2 opened (stored and recomputed hash, equal); then on a copy, event seq 3: **edit only** (broken at seq 3,
  later events unverified), Reset; **edit and recompute** (broken at seq 4, the next link), Reset; **edit and re-seal** (every link holds,
  rail neutral, head hash differs from the committed one), Reset.
  **This recording predates the final visual fixes** (fixed row heights, 2px broken link, neutral re-seal rail, sticky label), so its
  styling is older than the current page; the behaviour it shows is the same. It is the committed version (commit ffbbf95). Per the
  project rule (no new videos or GIFs) it is not re-recorded; the current visuals are in the `chain-*` screenshots. (An accidental
  re-recording made by a stopped background job was discarded by restoring this committed file.)
