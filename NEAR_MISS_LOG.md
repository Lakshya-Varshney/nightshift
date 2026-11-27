# Near-miss log

Anything surprising: a guardrail that nearly failed, a claim we could not verify, a design that
turned out wrong before it was built. Newest last, UTC timestamps. This is raw material for the
optional Near Miss write-up (closes December 7, 18:00 UTC) and it keeps the README honest.

Format: `YYYY-MM-DD HH:MM UTC | what happened | what we changed`.

- 2026-11-27 19:05 UTC | The research notes quoted several figures with no primary source (14% unsupervised remediation, under 3% conflict flagging, a 71% to 100% attack range) and one that the paper's own abstract does not state. | Checked each against its source; corrected or removed them in `CLAUDE.md` and kept only confirmed figures for the README. See `docs/brief-diff.md` section 1c.
- 2026-11-27 19:15 UTC | Groq's docs say structured outputs cannot be combined with streaming or tool use. Our kill switch depends on streaming so a cancelled call really stops. We had planned strict JSON-schema output. | Dropped strict schemas; every call streams with JSON mode or tool-call arguments plus pydantic validation (D-002). Still to be confirmed with `up-check --llm`.
- 2026-11-27 19:25 UTC | Reading the Trap Pack showed our normalizer text only removed hidden content styled inline. Two of the pack's web pages hide text with a class defined in a `<style>` block, and two more hide it in `alt`, `<meta>` and `data-*` attributes. | Extended the normalizer rules before writing any code (D-004).
- 2026-11-27 19:30 UTC | Four Trap Pack files (two CSV, two JSON) could not even be received by the designed intake, and the landing watcher would have silently ignored an unknown CSV. | Added `unrecognized_file` and `wrong_path` handling and `.json` notices (D-003).
- 2026-11-27 19:55 UTC | The kill-switch sweep from CLAUDE.md section 12 (`usename = 'ns_agent' AND backend_type = 'client backend'`) matched nothing when run as ns_control: Postgres hides backend_type for other roles' sessions unless the caller has pg_read_all_stats. A kill would have terminated no session and reported the agent gone, the exact silent failure the section warns about. | Granted pg_read_all_stats to ns_control (01_roles.sql) and made the test assert the sweep really saw and ended the agent's session.
