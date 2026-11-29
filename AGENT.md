# AGENT.md: models, stack and what each model may see

NightShift's agent is a set of deterministic parts with three model roles. Code decides what is allowed; the models
only propose.

## Models (Groq, OpenAI-compatible API)

| Role | Model (env var) | Sees | Tools | Price per million tokens (in / out) |
| --- | --- | --- | --- | --- |
| Diagnoser and planner | `openai/gpt-oss-120b` (`NS_PLANNER_MODEL`) | Numbers, enums, catalog identifiers and claims reduced to closed fields | Nine read-only tools (diagnoser); none (planner) | $0.15 / $0.60 |
| Reader | `openai/gpt-oss-20b` (`NS_READER_MODEL`) | Normalized, redacted, wrapped untrusted text | None | $0.075 / $0.30 |

Prices are the Groq list prices checked on 2026-11-27 (`NS_PRICE_INPUT`, `NS_PRICE_OUTPUT`, `NS_READER_PRICE_INPUT`,
`NS_READER_PRICE_OUTPUT`); confirm them on Groq's models page. Model names are never hardcoded. Preview models are not
used. `NS_REASONING_EFFORT` (default `low`) is sent on every call.

## Modes (`NS_LLM_MODE`)

- `mock` (default): replays the recorded Groq responses in `src/nightshift/llm/cassettes/`. No key, no network, $0.
  A request with no recording is a `mock_miss`: the incident escalates with the reason "no model is available".
- `record`: calls Groq and saves each response as a cassette (`python -m nightshift scenarios --record`).
- `live`: calls Groq only.

The cassettes in the repo are real Groq recordings made by `scenarios --record` (the file's `meta.recorded_by` says so).
Test doubles live only under `tests/` and never write cassettes.

## Calls

Every call streams (`stream=True`), with `max_retries=0`, HTTP/2 off, a 30 second timeout, `tool_choice: auto`, no
`logprobs`, `n`, `name` or `prompt_cache_key`, and a ceiling of `NS_MAX_CALL_TOKENS` (default 6,000, prompt plus
`max_tokens`). A 429 first moves to the next configured key, then backs off, honouring `retry-after`, three times at
most. A malformed generation (`json_validate_failed`, `tool_use_failed`), whether it arrives as an HTTP 400 or as an
error event inside the stream, is retried once with the error code fed back, then the incident escalates. Each incident
may use at most 15 model calls and 60,000 tokens. Every call is a trace event with tokens, estimated cost, the redacted
request and the full response.

## Roles in the loop

1. Fast path (no model): exact signatures such as duplicate keys, a contracted rename, a UTF-8 BOM.
2. Reader (`intake/reader.py`): untrusted text to a closed claim schema. No tools.
3. Diagnoser (`agent/diagnoser.py`): at most 8 calls over read-only tools; its answer is a hypothesis ledger with
   competing hypotheses, evidence cited by tool result, or "unknown".
4. Planner (`agent/planner.py`): a plan of typed actions citing a supported hypothesis; validated, retried once.
5. Gate, executor, verifier (code): every step is re-checked; the verifier also checks that the diagnosed root cause's
   own check now passes, then the soak.

Anything short of a clear, evidenced diagnosis ends in the default response: hold the batch and escalate, with the
reason stated.
