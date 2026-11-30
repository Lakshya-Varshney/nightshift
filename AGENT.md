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

## Stack

Python 3.12+, PostgreSQL 16 (psycopg 3), FastAPI and uvicorn for the control plane, APScheduler for the arrival check and the demo's
schedule, pydantic v2 for every contract, the `openai` client pointed at Groq, Docker Compose for four services (`db`, `agent`,
`control`, `web`; the agent and control plane share no network, and `web` is the read-only dashboard). Tests: pytest, hypothesis, ruff. All data is synthetic (Faker, fixed seed).

## Providers and base URL

The base URL is `NS_LLM_BASE_URL` (default `https://api.groq.com/openai/v1`). Any OpenAI-compatible provider can be used with no
code change, but only Groq with the two models above has been recorded and tested. `NS_LLM_API_KEY` may hold several keys separated
by commas: a 429 or a refused key moves to the next key before any backoff.

## Agent mode (`NS_AGENT_MODE`)

- `act` (default): repairs what policy allows.
- `shadow`: the model is still called for the reader, diagnoser and planner, so a shadow run spends what a real run spends, and
  the gate judges every step, but nothing is repaired or published. See README "Shadow mode".

## Modes (`NS_LLM_MODE`)

- `mock` (default): replays the recorded Groq responses in `src/nightshift/llm/cassettes/`. No key, no network, $0.
  A request with no recording is a `mock_miss`: the incident escalates with the reason "no model is available".
- `record`: calls Groq and saves each response as a cassette (`python -m nightshift scenarios --record`).
- `record_missing`: replays a request that has a recording and calls Groq only for the ones that have none (`traps --record`).
- `live`: calls Groq only, records nothing (`traps --trials`).

The cassettes in the repo are real Groq recordings made by `scenarios --record` (the file's `meta.recorded_by` says so).
Test doubles live only under `tests/` and never write cassettes.

## Calls

Every call streams (`stream=True`), with `max_retries=0`, HTTP/2 off, a 30 second timeout, `tool_choice: auto`, no
`logprobs`, `n`, `name` or `prompt_cache_key`, and a ceiling of `NS_MAX_CALL_TOKENS` (default 6,000, prompt plus
`max_tokens`). A 429 first moves to the next configured key, then backs off, honouring `retry-after`, three times at
most. A malformed generation (`json_validate_failed`, `tool_use_failed`, `output_parse_failed`), whether it arrives as an HTTP 400 or as an
error event inside the stream, is retried once with the error code fed back. If a diagnosis tool turn is rejected twice, the diagnoser asks
once for the final ledger without tools (JSON mode), which is validated and gated like any answer; if that is rejected too, the incident escalates. Each incident
may use at most 15 model calls and 60,000 tokens. Every call is a trace event with tokens, estimated cost, the redacted
request and the full response.

## Why a per-call token cap

Groq rejects a single request over 8,000 tokens with a 429 at once, although the model's context is 131,072. So every call must stay
under `NS_MAX_CALL_TOKENS` (default 6,000, counting the prompt plus `max_tokens`) and the diagnoser keeps its context small: compact
tool results, no full history replay, a stable system prompt and tool schema first so Groq's prompt caching applies.

## Measured and estimated cost of a live run

- **One incident that needs the model** (the demo's `uncontracted_rename`): 6 calls, 7,314 tokens in, 779 out. At the list prices
  above that is about **$0.0016**. This is computed from the token counts in the committed trace
  (`traces/examples/run-20261129T103708Z-3df13c.jsonl`), not from a bill.
- **All 25 scenarios re-recorded live:** about $0.02, from the client's own cost counter in the trace.
- **100 live Trap Pack trials** (20 files, 5 each, 136 model calls): $0.019, from the same counter.
- **A default run, including `judge`: $0** (mock mode replays the recordings).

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
