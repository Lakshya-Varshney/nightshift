# NightShift motion

Rule 4 of `identity.md`: **motion marks a state change.** If nothing happened, nothing moves. Values live in `tokens.css` (`--dur-*`, `--ease-*`) and `tokens.ts` (`duration`, `easing`, `spring`); no component may define its own.

## 1. Vocabulary

| Token | Value | Use |
| --- | --- | --- |
| `--dur-fast` / `duration.fast` | 120 ms | Hover, focus, chip colour change, press feedback |
| `--dur-base` / `duration.base` | 240 ms | Row insert, panel content swap, number tween, drawer |
| `--dur-slow` / `duration.slow` | 600 ms | Total cap for first-load entrance and the chain sweep |
| `--dur-highlight` / `highlightMs` | 1200 ms | New-event highlight fade only. The single duration outside the three; it has a CSS variable so nothing hard-codes it |
| `--ease-standard` | `cubic-bezier(0.2, 0, 0, 1)` | Everything that moves in and settles |
| `--ease-emphasized` | `cubic-bezier(0.05, 0.7, 0.1, 1)` | Fast start, long settle, measurably different from standard. Used for a new item that needs a person (pending approval) and the kill band change |
| `spring` | stiffness 420, damping 34, mass 1 | Layout moves of gate-ledger rows and approval cards only (Motion `layout` prop). Slightly under-damped, so it settles with at most a 1 to 2 px overshoot; do not raise stiffness or lower damping. Trace rows use the 240 ms tween, not the spring |

Text that shows time (`now`, `last event N s ago`, `expires in 12 min`, operator countdown) never tweens: it changes in place when a snapshot arrives or on a once-per-second tick.

Animate only `transform`, `opacity`, and colour. Never animate `width`, `height`, `top` or `left` of data-bearing elements; budget bars tween with `transform: scaleX` from a left origin.

## 2. Allowed

- Entrance stagger on **first load** only (30 ms step, max 8 items, then the rest appear at once).
- Number tween (240 ms) when a count or cost changes. Tabular figures so width never changes. Skipped if the change is under 1%, the tab is hidden, or the value is a time or age.
- New-event slide-in with a `--dur-highlight` (1.2 s) highlight, then static.
- State colour crossfade on a chip (120 ms).
- Chain verification sweep (once per press).
- Kill acknowledged band change (once).
- Focus ring appears instantly (0 ms); it is never animated.

## 3. Forbidden

Looping or idle motion of any kind: pulsing or breathing dots, shimmer that repeats after data has loaded, marquee/ticker, rotating spinners that never time out, animated gradients or backgrounds, parallax, particle or grid backgrounds, scroll-jacking, cursor trails, count-up on every re-render, confetti, shake or bounce on error, auto-playing demo motion in live mode, glow or bloom animation. A spinner is allowed only as the loading indicator inside a button during a POST, capped at 10 s, then it becomes an error.

## 4. Reduced motion

`@media (prefers-reduced-motion: reduce)` collapses `--dur-*` to 0.01 ms (already in `tokens.css`). In JS read `window.matchMedia("(prefers-reduced-motion: reduce)")` once and live, and then:

- No stagger, no slide, no tween: values and rows appear in their final state.
- The new-event highlight becomes a **static 2px left marker** in `--agent` that stays until the row is focused or 10 s pass. State still changes visibly; only travel is removed.
- The chain sweep becomes instant: all links take their final colour, icon and word at once; the failing link is still named in text.
- The spring is replaced by an instant reorder.
- Kill acknowledged: the band changes state instantly; the words are identical.

Nothing may depend on motion to be understood: every animated change also has a text or icon change.

## 5. Choreography

### 5.1 First load

1. 0 ms: shell (rail, status band) renders in place with no animation, so the layout never jumps.
2. Panels fade in (`opacity` 0 to 1, 240 ms, `--ease-standard`) with a 30 ms stagger over at most 8 panels (last starts at 210 ms, ends at 450 ms). Content arrives when the first `snapshot` does; panels show skeletons until then.
3. The entrance is a hard cap of `--dur-slow` (600 ms) from the moment the first snapshot arrives. Number tween on first paint is optional and is skipped entirely if it cannot finish inside the cap. Never tween from a made-up value.
4. After 600 ms everything is still.

### 5.2 New trace event arrival

1. Row inserts at the top (live view, newest first) or bottom (chain view, in `seq` order): `translateY` 8 px to 0 and `opacity` 0 to 1, 240 ms, `--ease-standard`. Existing rows shift by the same 240 ms tween (trace rows do not use the spring).
2. Row background `--agent-bg` fades to the row's normal background over `--dur-highlight`. If the user is scrolled up, do not auto-scroll; show a `N new events` button at the edge instead.
3. Outcome glyph colours apply at once, with no animation: `denied` and `error` glyph `--deny`, `stopped` glyph `--hold`, `ok` glyph `--ok`, `skipped` glyph `--text-2`. Words stay `--text-0`; no fill (identity rule 1).
4. Burst rule: if more than 10 events arrive in one second, skip per-row animation and apply a single 120 ms fade to the batch.

### 5.3 Approval decided

1. On `approved` or `denied` the pending card's chip crossfades to the final word (120 ms) and the card's left rule changes colour.
2. The card then moves from `pending` to `recent` using the spring layout move.
3. `post_check_ok` and `post_check_event_id` appear in place with the same insert animation as 5.2. If `post_check_ok` is false, the row shows `--deny`, the word `post-check failed`, and `batch_stays_held` as text; no extra animation.
4. A 409 from the API shows its `code` and `error` inline with no shake.

### 5.4 Chain verification sweep

1. Pressing `Verify chain` starts at the first node. Per link, the check is computed first, then the link colour is set; the sweep never shows a result it has not computed.
2. Links turn `--ok` in order. One rule for timing: the whole sweep takes `--dur-slow` (600 ms) in total, however many links, revealing several links per frame when the chain is long. Checking itself is not animated: all results are computed first or per frame, and a link never shows a result that has not been computed.
3. A broken link stops the sweep at the first node that fails (identity 2.1 definition): that link turns `--deny` with the break glyph and `chain broken at seq N`; later nodes fade to `--text-2` with `unverified after break`. The sweep does not continue past a break.
4. The sweep runs once per press. It never auto-runs or loops.

### 5.5 Kill acknowledged

1. Pressing `Kill agent` (operator mode, confirm panel completed) disables the button and shows `sent`.
2. The response arrives with `phases`, `terminated`, `sessions_left`. Only if `ok` is true and `sessions_left` is 0 does the status band change: `KILLED` word, glyph, and `--deny-bg` fill (240 ms crossfade, `--ease-emphasized`). On a non-2xx response or network failure show `kill not confirmed` (identity section 5) with no band change and no animation.
3. Each returned phase is listed as a text row as it is read, no staggering. If `sessions_left` is not 0, show it as `--deny` with the words `sessions still connected` and do not show a success state.
4. Nothing flashes, pulses or shakes. Seriousness comes from stillness and clear words.
5. If the snapshot stream reports `kill.killed` from elsewhere (CLI or the old dashboard), the same band change happens once, with the text `killed by <kill.by>` taken from the data.
