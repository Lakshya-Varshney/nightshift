---
name: nightshift-design
description: Use for any UI work in web/ (NightShift frontend). Enforces design/* (Chain of Custody): tokens, no hard-coded data, trace hash and rule id shown, escaped text only, screenshot and critique every change.
---

# NightShift design rules (frontend only)

Read before touching `web/`: `design/identity.md`, `design/tokens.css`, `design/motion.md`, `design/components.md`, `design/data-to-visual-map.md`. Scope and data rules: CLAUDE.md section "Frontend v2 rules (NightShift)". Field names: `docs/frontend/00-audit.md` section 4.

## Always

1. **Follow `design/*`.** Colours, spacing, radii, type, z-index and motion come from `tokens.css` / `tokens.ts`. No new hex values in components. Dark only. Fonts via `next/font/google` (IBM Plex Sans, IBM Plex Mono with tabular numerals, one Instrument Serif italic phrase per page).
2. **Never hard-code data.** Counts, ids, hashes, costs, decisions and rule ids come from a real API response or a captured snapshot JSON. Labels and copy are fine. A field the API lacks is omitted or labelled with its fallback in `data-to-visual-map.md` (`not in API`); never invent it.
3. **Show the source.** Wherever the data has a trace event id, hash (`hash`, first 8) or gate rule id (`rule_ids[]`), show them with `SourceChip` / `RuleChip`. Where it has none, say so. Never display a source that was not in the data.
4. **Render all text as escaped text.** React text nodes only; no `dangerouslySetInnerHTML`, `innerHTML` or raw-HTML markdown. Untrusted strings (`saw`, `decided`, `reason`, `args`, `result`, `note`) go through `InertText`; show `possibly truncated (700 character cap)` where cut.
5. **State is never colour alone**: colour + icon + word. Keyboard reachable, visible focus, `prefers-reduced-motion` honoured.
6. **Read-only by default.** State-changing controls exist only in Operator mode (off at load, never persisted, live mode only, persistent banner, typed `by` and `reason`). Never in snapshot mode.
7. **Banned**: gradients, glassmorphism, neon or glow effects, stock icon grids, looping or idle animation, fabricated charts.
8. **Screenshot and critique every change.** Playwright at 1440x900 and 768x1024, check against `design/identity.md` (section 8 checklist), fix, re-shoot. Do not call UI done without looking. Say plainly what was not viewed.

## Never touch

Backend, db, docker, tests, existing configs, `src/nightshift/control/static/dashboard.html`. If the UI needs data the backend does not expose, stop and record it under "Blocked" in `docs/frontend/00-audit.md`.
