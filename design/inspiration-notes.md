# Inspiration notes (principles only)

No layouts, assets, colours or copy are taken from any product. These are working principles, stated in our own words.

## Information density
- Show many facts at once, but in a strict grid: aligned mono columns, hairline separators, one baseline rhythm (4px base). Density comes from removing chrome (shadows, cards in cards, padding for its own sake), not from shrinking type below 12px.
- One idea per row. A row answers a question (what, by which rule, with what outcome), and its parts always appear in the same order so the eye learns the scan path.
- Progressive disclosure: collapsed rows show the decision; expand shows the evidence (`saw`, `decided`, `args`, `result`). Never hide a decision itself.
- Numbers are tabular and right-aligned; ids are mono and truncated from the middle or end, with the full value one keypress away.
- Whitespace is used to group, not to decorate. If a gap does not separate two groups, remove it.

## Keyboard-first
- Every screen is operable without a pointer: `Ctrl+K` palette, `g` then a letter for routes, `j` / `k` to move through rows, `Enter` to expand, `Esc` to close, `/` to filter. Show the key next to the label (`KeyHint`).
- Focus is always visible and never trapped; overlays return focus to the trigger. Focus order equals reading order.
- Shortcuts navigate and inspect. They never perform a state change. Approve, deny, kill and unkill need an explicit confirm panel with typed fields, so a stray key cannot act on the real pipeline.
- Provide a `?` overlay listing the shortcuts; it is reference text.

## Restraint
- Colour is a signal. If everything is highlighted, nothing is. A healthy idle screen is almost entirely graphite and bone text.
- Prefer a word to an icon, an icon beside a word to an icon alone, and neither to a decoration.
- Fewer type sizes, fewer weights, fewer radii. Six sizes, three weights (400, 500, 600), radii 2 to 6px.
- Motion is a message ("something just changed"), so it is rare, short and then still. Idle screens do not move.
- Honesty over polish: an empty state, a `not in API` label or a `truncated` tag looks plainer than a fabricated chart, and is the correct choice here.
- Trust is built by traceability: every key value is one click from its source event. The design shows its work.

## Tone targets (adjectives for critique)
Calm, exact, legible, serious, evidential. Not: playful, flashy, futuristic, sci-fi, "AI".
