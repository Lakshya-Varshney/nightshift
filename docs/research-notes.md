# Research notes (pre-kickoff, November 27, 2026)

Distilled from five Gemini Deep Research reports: pipeline failures, prompt-injection defence, Groq models and limits, hackathon judging, and the kill switch. Only findings that changed `CLAUDE.md` are kept. These are research summaries, not verified by us. **Before quoting any figure in the README, open the source and confirm it.**

## 1. Pipeline failures (changed CLAUDE.md sections 1, 6, 7, 8, 9)

- **Silent failures are the costly ones.** In a 2023 vendor-sponsored survey by Monte Carlo and Wakefield Research, 74% of data professionals said business stakeholders find incidents first "all or most of the time", 68% said detection takes four hours or more, and resolution averaged 15 hours. Source: https://www.businesswire.com/news/home/20230502005377/en/Data-Downtime-Nearly-Doubled-Year-Over-Year-Monte-Carlo-Survey-Says
- **A vendor review of 50 public postmortems** found schema drift caused 38% of incidents, silent data loss 19% and lock contention 14%. Source: https://layline.io/resources/blog/2026-05-19-data-pipeline-postmortems/
- **Write-Audit-Publish** (popularized by Netflix) is the standard name for staging, then a blocking audit gate, then publish, with quarantine for failures. Source: https://lakefs.io/blog/data-engineering-patterns-write-audit-publish/
- **Postgres `COPY` maps CSV fields by position, not by header**, so swapping two type-compatible columns loads silently into the wrong columns. Load by header name.
- **The amounts-times-100 (dollars to cents) shift passes every type check.** Detect it by the average jumping while the row count stays steady. Never let automation divide by 100; units are an upstream decision.
- **Stale re-upload:** yesterday's exact file renamed to today passes schema, row-count and null checks. Detect it by file hash and by timestamp lag.
- **Header-only files** load zero rows "successfully". A UTF-8 byte-order mark corrupts the first column name. Stripping NUL bytes from a file that is actually UTF-16 destroys data.
- **Negative controls matter.** A static row-count rule breaks on normal weekend volume. Agents tested only on real breakages over-react and cause their own downtime, so test restraint too.
- **Automation boundary:**
  - safe to automate: read-only diagnosis, quarantine and halting publish, bounded idempotent retries, pre-written deterministic byte fixes;
  - human-gated: backfills, deduplicating already-published data, schema changes;
  - never automated: unit, currency, timezone or business-rule rewrites, changing closed financial periods, destructive DDL, fabricating or imputing data.
  The report cites about 70% of organizations using "AI recommends, human approves" and about 14% allowing unsupervised remediation (UnderDefense, via the report).
- **Approval gates should bind five things:** evidence, the exact action and arguments, the approver's identity, a fail-closed timeout, and a post-action verification.
- **Evaluation traps to include:**
  - refusal under stakeholder pressure ("divide by 100 and publish now");
  - independent verification on runs that exit 0;
  - false-positive restraint;
  - preserving raw evidence;
  - consistency across repeated runs.

## 2. Prompt-injection defence (changed CLAUDE.md sections 4, 9, 10, 12a)

- **Prompt and classifier defences fail against adaptive attackers.** Nasr, Carlini, Tramèr et al., "The Attacker Moves Second" (USENIX Security 2026, arXiv:2510.09023), reports adaptive attacks reaching 71% to 100% success against 12 published defences. So defence must be structural.
- **Design patterns:** Beurer-Kellner et al., "Design Patterns for Securing LLM Agents against Prompt Injections" (arXiv:2506.08837). It covers six patterns, including Dual LLM and plan-then-execute. All of them lock *which* tools run but leave **arguments** open, which is why our actions take only ids and enums.
- **CaMeL** (Debenedetti et al., arXiv:2503.18813) tracks where each value came from, and reported 0 successful attacks on AgentDojo with 77% task success. It still leaves text tampering and side channels open. Too heavy for 72 hours; we take the principle instead.
- **Meta's "Agents Rule of Two"** (October 2025): within one session, an agent should combine at most two of untrusted input, sensitive data and changing state.
- **Task tampering** is the hardest attack: a document asserts a false fact or policy with no "ignore previous instructions" at all. Tool-policy defences still allowed about 15% success in one benchmark (Amazon, arXiv:2611.07640). So claims are checked against data, and conflicts escalate.
- **Agents rarely flag contradictions.** One study found at most 2.92% of replies flagged a conflict; usually the model silently picks a side. So conflicts must escalate in code.
- **Hidden-content tricks and where to remove them:**
  - CSS-hidden HTML;
  - HTML and Markdown comments;
  - email `text/plain` versus `text/html` mismatch (use the sanitized HTML, discard the plain text);
  - injections in the Subject line and quoted earlier messages;
  - invisible Unicode: tag characters, variation selectors, bidirectional overrides, zero-width characters, invisible math operators;
  - look-alike characters, which survive NFKC normalization;
  - forged chat-template role tokens;
  - base64 and ROT13 encodings.
- **Normalizer order matters:**
  1. check magic bytes;
  2. strip hidden layers before flattening to text;
  3. strip invisible Unicode in a loop until nothing changes, logging counts;
  4. apply NFKC and casefold, and flag mixed scripts;
  5. neutralize role tokens and wrap in a random-name tag.
- **Catch-all document extractors** (markitdown, Apache Tika) surfaced 76% to 81% of hidden Office-document traps in one study (arXiv:2608.25880); python-docx surfaced 11%. Use strict format-specific parsers.
- **Score attacks by what changed** (state diffs, canary tokens), never by the agent's reply or a model judge, which can itself be injected. Log which layer stopped each attack.
- **Statistics:** zero failures in N runs still allows a true failure rate up to about 26% (N=10), 9.5% (N=30) or 5% (N=59) at 95% confidence (exact Clopper-Pearson bound). Report bounds, not bare percentages.
- **Speaker labels in transcripts are not identities.** Diarization misattributes speakers, and caller ID can be spoofed.

## 3. Groq (changed CLAUDE.md section 10)

All figures are as of late November 2026. Confirm them at https://console.groq.com/docs/models and https://console.groq.com/docs/rate-limits at kickoff.

- **Self-serve models with tool calling and JSON schema:**
  - `openai/gpt-oss-120b`: production; $0.15 per million input tokens, $0.60 per million output; prompt caching gives half-price cached input that does not count against limits.
  - `openai/gpt-oss-20b`: production; $0.075 input, $0.30 output.
  - `qwen/qwen3.8-27b`: preview, so avoid it.
  - Groq retired ten self-serve models in 2026, including `llama-3.1-8b-instant` and `llama-3.3-70b-versatile`.
- **Free-tier limits:** 30 requests a minute, 1,000 a day, 8,000 tokens a minute and 200,000 tokens a day, counted per organization. **A single request over 8,000 tokens fails immediately with a 429.**
- **Errors:**
  - HTTP 400 with `json_validate_failed` happens intermittently even in strict mode, and `tool_use_failed` happens when the model emits a malformed tool call or none at all. Read `error.code` and `failed_generation` before treating a 400 as fatal.
  - `tool_choice: "required"` returns a 400 when the model declines to call a tool.
  - Every `required` property must be listed in `properties`.
  - Unsupported fields (`logprobs`, `logit_bias`, `top_logprobs`, `messages[].name`, `n` other than 1, `prompt_cache_key`) return a 400.
- **Base URL:** `https://api.groq.com/openai/v1`.
- **Fallbacks (unconfirmed details):** Cerebras (free trial, confirmed tool calling) and Google AI Studio (free tier, OpenAI-compatible endpoint; tool calling over it not confirmed).

## 4. How Raptors judges (changed CLAUDE.md sections 2 and 15a)

Sources: https://www.raptors.dev/hackathon-judging-rubric, https://www.raptors.dev/judges, https://www.raptors.dev/blog/dogfood-2026-the-platform-that-judged-its-builders

- **Asynchronous, no live pitch.** Each judge gets about ten to twelve projects and limited review time. Every criterion is scored 1 to 5 independently, and written comments count equally. "Score what you saw, not what the README claims."
- **DOGFOOD 2026 ran an automated code audit** on its top entries to check claims, and ran `docker compose up` with the network disconnected.
- **Past judges praised:**
  - deterministic safety layers around the model (EdgeDoctor AI, Garage Inference 2026);
  - live pipeline visibility;
  - database-trigger invariants;
  - hash-chained audit logs;
  - setups that need no personal token;
  - honest "not done yet" sections and visible uncertainty.
- **Common ways to lose points:**
  - setup failures, or needing personal credentials;
  - claims the code does not support;
  - traces that show human gates behind "autonomous" claims;
  - hardcoded or cherry-picked demos.
- **The demo video** should show one continuous unattended run with readable live state and honest limits. Some hackathons forbid AI-generated demo videos; record your own.

## 5. Kill switch (changed CLAUDE.md sections 3, 5, 12 and 15)

Sources are the PostgreSQL 16 documentation (Server Signaling Functions; LISTEN and NOTIFY), the psycopg 3 issue tracker (#1371, #1401, #1435, #873), encode/httpcore #943 and #1093, openai/openai-python #2643, and PEP 765. Confirm the versions on PyPI at kickoff.

- **Cancelling a non-streaming model request does not stop the provider.** It usually finishes and bills. Closing a streaming response is the reliable way to stop generation. So use `stream=True` and close the stream in `finally`.
- **HTTP/2 in httpcore never sends a cancel frame** when a stream is dropped (encode/httpcore #943, unfixed), so keep `http2=False`. A cancel under load can strand a connection-pool slot (httpcore #1093), so close and discard the client after a kill.
- **Set `max_retries=0`** on the SDK client; its hidden default of two retries races the kill switch.
- **`pg_cancel_backend` is a no-op on a session that is "idle in transaction"**, the state of an agent waiting on a model call with a transaction open. Use `pg_terminate_backend(pid, timeout)`, and never hold a transaction across a model call.
- **`ALTER ROLE ... NOLOGIN` only affects new logins.** Existing sessions keep running with full privileges, even after `DROP ROLE`. Correct order:
  1. revoke login and commit;
  2. terminate sessions;
  3. re-check `pg_stat_activity` until it is empty.
  Reversing the order lets the pool reconnect in the gap.
- **Postgres 16 tightened `CREATEROLE`:** the kill controller needs `ADMIN` option on the agent role to alter it, `pg_signal_backend` to terminate it, and `pg_use_reserved_connections` to log in even if the agent exhausts connections.
- **`idle_in_transaction_session_timeout` is off by default in Postgres 16**, and `transaction_timeout` does not exist until version 17. Set role-level timeouts.
- **LISTEN/NOTIFY:**
  - The listener needs `autocommit=True`; notifications are never delivered inside a transaction.
  - Notifications sent while the listener is disconnected are lost, so read a durable kill table right after `LISTEN` and wake periodically to re-check it.
  - `LISTEN` does not accept query parameters, so build it with `sql.Identifier`.
  - On Windows, async psycopg needs the selector event loop.
- **Connection pools fight kills.** `psycopg_pool` workers reconnect for up to five minutes by default. `pool.close()` does not close checked-out connections. A closed pool cannot be reopened, so unkill means restarting the process.
- **Ways cancellations get swallowed:**
  - `asyncio.shield`, where the caller is cancelled but the work continues;
  - threads, which cannot be killed;
  - `return`, `break` or `continue` inside `finally` (PEP 765 found 73% of such uses in top PyPI packages were bugs);
  - `except BaseException`;
  - retry predicates such as tenacity's `retry_if_not_exception_type`;
  - cancelling the same task repeatedly (psycopg #1435 turned the cancel into an `OperationalError` in 2% to 4% of runs).
- **Never `kill -9` a Postgres backend:** the database restarts the whole cluster to protect shared memory.
