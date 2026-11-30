# NightShift visual identity: "Chain of Custody"

Refines `docs/frontend/01-nightshift-plan.md` section 3. Same concept, made enforceable. Companion files: `tokens.css`, `tokens.ts`, `motion.md`, `components.md`, `data-to-visual-map.md`, `inspiration-notes.md`. Data field names come from `docs/frontend/00-audit.md` section 4.

Claim of the product: **nothing happens without a record and a rule.** The interface treats every number and decision as evidence with a source. It is dark only, quiet, dense and keyboard-first.

## 1. The five rules (each has a test a reviewer can apply)

| # | Rule | Test |
| --- | --- | --- |
| 1 | **Colour means "a person must look", not "a state exists".** Tinted fills are reserved for unresolved or exceptional states: pending approval, open breaker, killed, broken chain, conflict or unknown hypothesis, operator mode. Historical outcomes (`ok`, `ALLOWED`, `DENIED`, `skipped`, `stopped`) are a glyph plus a word in `--text-1`/`--text-0` with **no fill**; the glyph alone may take the state colour. | Screenshot an idle healthy system: there is no tinted chip fill anywhere. Only the status band's small dot and glyph colours appear. |
| 2 | **Every key value has a source.** Show the trace event id and hash, and the gate rule id, wherever the data has them. Where it has none, show none. Never invent a source. | Click or focus any key number or decision: a `SourceChip` is there, or the cell says why not (`not in API`). |
| 3 | **Show the decision and the rule, not just the outcome.** "Denied by R5, tier 3" beats a red dot. | Every gate decision row has action, allowed/denied word, tier and every `rule_ids[]` entry. |
| 4 | **Motion marks a state change.** New trace event, approval decided, kill acknowledged, chain verification. Nothing moves idly. | With the SSE paused and the page idle, nothing moves. Clock, age and countdown text change only when a snapshot arrives or a once-per-second text tick fires, and they never tween. |
| 5 | **Dense, legible, keyboard-first.** State is never colour alone: colour + icon + word. Every action is reachable without a mouse. | Greyscale screenshot still readable. Tab reaches everything; `Ctrl+K` opens the palette. |

## 2. Signature elements

### 2.1 Trace Chain (the signature)

A vertical rail of trace events. Each node: `seq`, `actor`, `tool`, `outcome` glyph + word, first 8 hex characters of `hash` (mono).

**What the link is (the originality hook).** The link between two nodes is a labelled hairline: a 1px `--line-strong` rule with the 8-character `prev_hash` set in mono type directly on the line, centred in a gap in the rule, as if the line were a seal. It is the only element in the product that changes colour on verification (`--line-strong` to `--ok`, or to `--deny` when broken). Nodes themselves never change colour on verification. Chain verification checks two things per node: (a) the stored `prev_hash` equals the previous node's stored `hash`, and (b) the hash recomputed from the node's own contents equals its stored `hash`.

- **Where hashes exist** (saved `traces/examples/*.jsonl`, user-supplied `.jsonl`): full chain. A verification sweep walks down once; a link whose node passes (a) and (b) turns `--ok` with the match glyph. **"Chain broken at seq N" names the first node whose check fails**: a `prev_hash` mismatch is reported at that node's own seq, and an edited node with an unrecomputed hash fails (b) at its own seq. The sweep stops there; the link turns `--deny` with the break glyph, and later nodes dim to `--text-2` with `unverified after break`.
- **Live stream:** the rail is drawn **without hashes** and carries the fixed caption `hashes not exposed by the live API`. The link is a plain `--line` rule. There is no verify button on a live rail.
- Verification is labelled `checked in your browser; authoritative check is python -m nightshift verify-trace`. Never say "verified" without that qualifier.
- The tamper demo (edited copy made in the browser from a real file) carries a permanent `demo: edited copy` tag and can never be saved or exported.

### 2.2 Gate Ledger

An append-only list of `evaluate` decisions. Row = time, action name (mono), outcome glyph + word (`ALLOWED`, `DENIED`, `NEEDS APPROVAL`), tier (`T0`..`T3`, mono, no fill), rule ids (mono, hairline border, no fill): on a **denied** row one chip per failing id in `rule_ids[]` (observed `R5`, `R8`); on an **allowed** row `rule_ids[]` lists every rule that was checked and passed, so show a single collapsed `R1-R9 checked` control instead of nine chips, then `reason` as inert text (clamped to 2 lines, full on focus). Historical rows have **no fill**. Only a `NEEDS APPROVAL` row whose approval is still pending takes the `--hold-bg` tint, because a person must act. The word `NEEDS APPROVAL` is derived only when a matching approval exists (see `data-to-visual-map.md` section 4).

### 2.3 Agent State Band

The top band, always present. Shows `agent.state` as one word with icon (`WORKING`, `IDLE`, `OFFLINE`, `KILLED`), `agent.sessions`, `agent.last_event_age_s`, model `mode` (`MOCK $0` or `LIVE`), `kill.killed`, and cost. It is the only place colour may appear on an idle healthy screen: a small dot and glyph, `--ok` for IDLE, `--agent` for WORKING, `--text-2` for OFFLINE (`--hold` if an incident is open). There is no separate "model activity" colour. KILLED turns the whole band `--deny-bg` with a `--deny` bottom rule.

### 2.4 Budget meters

One horizontal bar per `budgets.*` entry (`steps`, `model_calls`, `tokens`, `seconds`, `repairs_today`), drawn as `used / max` in mono with the bar underneath. Fill is `--text-1` until 80% (`--hold`) and 100% (`--deny`); the numbers and a word (`80%+`, `at limit`) always accompany it. The circuit breaker is a separate cell: `breaker.failures / breaker.limit`, `OPEN` or `CLOSED` word, `--deny` only when `open`. Never a gauge or donut.

## 3. Do and don't

| Do | Don't (banned) |
| --- | --- |
| Flat fills, 1px hairlines, 2 to 6px radii | Gradient cards or any generic gradient; gradient text; mesh backgrounds |
| Opaque panels on `--bg-1` / `--bg-2` | Glassmorphism, backdrop blur, frosted panels |
| Muted verdigris, amber, vermilion, periwinkle from `tokens.css` | Neon colours, glow, bloom, outer shadows used as light |
| Text labels with a small custom or text-glyph state icon | Stock icon grids, icon-in-circle feature rows, emoji as status |
| Mono tabular numerals aligned in columns | Proportional digits in tables; counters that jitter in width |
| One Instrument Serif italic phrase per page, 48px max | Serif or display type anywhere else |
| Motion on state change only (`motion.md`) | Looping decoration: pulsing dots, shimmer that never ends, marquee, rotating rings, parallax, particle or grid backgrounds |
| Skeletons that stop when data arrives or an error shows | Spinners with no timeout, fake progress bars |
| Honest gaps: `not in API`, `unverified`, `truncated at 700 chars` | Placeholder numbers, lorem, "N/A" without a reason, fake sparkline data |
| Escaped text for every string | `dangerouslySetInnerHTML`, `innerHTML`, markdown rendering of trace text |
| Pure-black or pure-white surfaces avoided (bone text on graphite) | Pure `#FFF` text, drop-shadow elevation, 3D tilt |
| Hairline-separated dense tables | Big rounded KPI tiles with a sparkline and a green arrow |

## 4. Voice and microcopy

- Plain, factual, present tense, sentence case. Say what happened and by which rule: `Denied by R5 (tier 3)`.
- Numbers and ids are mono and never abbreviated beyond what the data gives. Hashes: first 8 characters, full on copy.
- No exclamation marks, no emoji, no "oops", no marketing words (`powerful`, `seamless`, `AI-powered`). Never anthropomorphise: `agent`, not "NightShift thinks".
- Use the product's own words: incident, batch, hold, quarantine, tier, gate, approval, trace, chain. Use `escalated`, not "failed", when it escalated correctly.
- Honest labels, fixed phrasing: `not in API`, `unverified`, `hashes not exposed by the live API`, `saved output, <date>`, `mock model, $0`, `possibly truncated (700 character cap)`.
- Buttons are verbs: `Approve`, `Deny`, `Kill agent`, `Unkill`, `Verify chain`. Destructive/state-changing buttons say what they do, never `OK`.
- Static copy (rule glossary R1 to R9, how-it-works) is tagged `reference text`, so it is never read as live data.
- The word `verified` is reserved for a computed result with its method stated beside it.

## 5. State rules (apply to every panel and component)

| State | Rule |
| --- | --- |
| **Loading** | Skeleton bars at the real layout size, `--bg-2`, no shimmer sweep. After 8 s with no data replace with the error state `no response from control plane`. Never block the shell. |
| **Empty** | One line saying what is empty and why (`no incident open`, `no pending approvals`), plus the next step if one exists. No illustration. Empty is not an error: no colour. |
| **Error** | Panel keeps its frame, shows the HTTP status or reason as inert text and a `Retry` button. `--deny` only for control-plane or chain faults; a missing optional field is a label, not an error. 401 says `token missing or wrong`, 403 says `host or origin refused`. |
| **Truncated** | `args` and `result` arrive as objects when complete and as a string ending in `...` when cut at 700 characters. For the string form show an explicit `possibly truncated (700 character cap)` tag; never pretty-print a cut JSON as if complete (show it as raw monospace text). |
| **Read-only** | The default. Controls that would change state are not rendered disabled-with-tooltip clutter: they are absent, and one line explains `read-only: enable operator mode to approve or kill`. Snapshot mode is always read-only and says `snapshot, recorded <date>`. |
| **Stale** | Decided only by the SSE connection state, never by `agent.last_event_age_s` (an idle agent legitimately has a large age, so no threshold is valid). When the stream is closed, errored or ended, the band shows `stream stopped, last snapshot <age>` in `--hold` with a reconnect counter. An SSE `end` event (from `max_seconds`) triggers a reconnect and shows `stream ended, reconnecting`. Never show stale numbers as current. |
| **Token missing** | `TokenGate` page: no token, 401 (`token missing or wrong`) or 403 (`host or origin refused`). A paste field, kept in `sessionStorage` only, never echoed back in full. Snapshot mode needs none and never shows it. |
| **Kill not confirmed** | If the kill POST returns non-2xx (the API returns 500 when `ok` is false) or the network fails, show `kill not confirmed` in `--deny` with any returned `phases` and `sessions_left`, and the line `use python -m nightshift kill`. Never show a success state unless `ok` is true and `sessions_left` is 0. |
| **Mock** | Anywhere cost appears, `mock` mode shows `MOCK` and `$0`. Never format a mock cost like a bill. |

## 6. Operator mode (state-changing controls)

Decision by the user, 2026-11-29. Rules, all mandatory:

1. **Off at every load.** The default and the state after any reload, route change by full navigation, or token change.
2. **Never persisted.** Not in `localStorage`, `sessionStorage`, cookies or the URL. (The control-plane token may stay in `sessionStorage`, as the existing dashboard does; the operator flag may not.)
3. **Live mode only.** In snapshot mode the toggle is not rendered. If `NEXT_PUBLIC_DATA_MODE=snapshot`, no code path can reach a POST.
4. **Persistent banner while on.** A full-width **solid amber** band (`--operator-band`) with `--bg-0` text (9.86:1) and a glyph, the only solid-amber surface in the product, so operator mode is never confused with a pending approval tint: `OPERATOR MODE: approve, deny, kill and unkill act on the real control plane`. It cannot be dismissed, only turned off. It sits at `--z-banner`.
5. **Every action asks for `by` and `reason`** (typed, non-empty), because the API requires them. Approve and deny show the approval's `action`, `args`, `plan_hash`, `expires_at` and `evidence[]` in the confirm panel before the button is enabled.
6. **No default focus on a destructive control.** Kill and Approve are never the autofocus target. No keyboard shortcut triggers a state change; shortcuts only open the confirm panel.
7. **Result is shown from the response**, not assumed: kill shows `phases`, `terminated`, `sessions_left`; approve shows `status`, `ran`, `post_check_ok`, `post_check_event_id`; a 409 shows its `code` and `error` as inert text.
8. **Auto-off after 5 minutes idle** with a visible countdown in the last 30 seconds.
9. The old dashboard at `GET /` and the CLI remain the supported way to press kill on camera; this UI must never be the only kill path.

## 6a. Keyboard rule

Single-key shortcuts (`g` then a letter, `j`, `k`, `/`, `?`) are **inert while any input, textarea or select has focus** (including the operator `by` and `reason` fields) and inside the command palette's own field. `Ctrl+K` and `Esc` always work. Shortcuts never change state.

## 6b. Glyphs

One inline-SVG set, 12px, `currentColor`, 1.5px stroke, in a single file `web/src/components/primitives/glyphs.tsx`. No font glyphs, no emoji code points (✓ and ✗ can fall back to emoji on Windows), no icon library. Needed: `ok`, `deny`, `hold`, `agent`, `neutral`, `link-match`, `link-break`, `chevron`, `copy`, `kill`. A glyph never appears without its word, except `chevron` and `copy` (which carry `aria-label`).

## 7. Layout skeleton and route composition

1440x900 first, then 768x1024. Left rail 132px with **text labels** (route name, `KeyHint` on the right), no icon-only navigation; active route marked by a 2px `--agent` left marker and `--text-0`. Top status band 40px, optional operator band 28px, content, bottom replay dock (snapshot mode only). Panels are opaque rectangles with a 1px `--line` border; no card shadows. Default row height `--row-h` (28px), gate and approval rows `--row-h-comfort` (36px); selected row `--bg-selected` plus the 2px `--agent` left marker.

| Route | Focal element (largest) | Second tier | Serif phrase (static copy, tagged `reference text`) |
| --- | --- | --- | --- |
| `/` Console | Incident card with `phase` and `last_step` | Gate Ledger, hypothesis ledger; cost and budgets in a right column | `Nothing happens without a record and a rule.` |
| `/trace` | The Trace Chain rail | Run and incident filters, verify result | `Every step, in order, sealed to the one before it.` |
| `/gate` | Gate Ledger | Approval cards (pending first, tinted) | `No message can grant approval.` |
| `/safety` | Kill panel and agent sessions | Budget meters, breaker, layer list as reference text | `One action stops everything.` |
| `/report` | Saved morning report | Scoreboard, Trap Pack results | `What happened overnight, and what needs a person.` |

At 768px: the rail becomes a top strip of text labels under the status band; gate rows wrap to two lines (action and word, then tier, rules and reason); the chain panel is full width; the console right column stacks below the incident card; the operator banner and token gate are unchanged.

Fonts: `next/font/google` fetches at build time. The judge path may run offline, so Phase 4 must either commit the OFL font files and use `next/font/local`, or confirm the build runs before the network is cut; record the choice in `docs/frontend/`.

## 8. Review checklist (design-critic and humans)

1. Idle screenshot: is it quiet (rule 1)?
2. Pick three numbers: does each show a source or an honest `not in API` (rule 2)?
3. Is any state colour-only (rule 5)?
4. Any banned item from section 3, even subtle?
5. Does any string reach the DOM as HTML?
6. Do loading, empty, error, truncated and read-only states exist for this panel?
