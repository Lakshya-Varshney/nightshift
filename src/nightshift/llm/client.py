"""The model client (CLAUDE.md sections 10 and 12).

An OpenAI-compatible client, Groq by default, with three modes (NS_LLM_MODE):

    mock    replay cassettes keyed by the sha256 of the canonical request; a miss raises MockMiss and the caller
            falls back to the no-LLM path (hold and escalate). No key, no network, cost $0. The default.
    record  call live, and save the response as a cassette (an existing cassette for the same request is overwritten).
    record_missing  replay a request that has a cassette; call live and record only the requests that have none.
    live    call live only.

Rules built in, each one from the section named:

* every call streams (`stream=True`) and the stream is closed in `finally`, so a cancelled call stops generating
  at the provider instead of finishing and billing (section 12). Structured output is never strict json_schema,
  because Groq does not stream it; JSON arrives through JSON mode or tool-call arguments and is validated by pydantic
  on our side (D-002). Neither Groq's streaming of tool calls nor of JSON mode is confirmed until a live call:
  `python -m nightshift up-check --llm` probes both.
* `max_retries=0` and `http2=False` on the HTTP client; our own retry loop checks the kill latch at the top of
  every attempt. On a cancelled call the HTTP client is closed and discarded, never reused.
* a 429 is retried at most 3 times, honouring `retry-after`, else exponential backoff with jitter. 5xx and
  connection errors are retried the same way. Each call has a 30 second timeout (`asyncio.timeout`, not wait_for).
* a 400 (or an error event in a 200 stream) with `error.code` json_validate_failed, tool_use_failed or
  output_parse_failed is retried ONCE with our own short message fed
  back (the code only: never `failed_generation`, which can carry injected text); a second one raises BadGeneration
  and the incident escalates. `failed_generation` is kept, redacted, in the trace.
* `tool_choice` is "auto"; unsupported fields (logprobs, logit_bias, top_logprobs, `name` in messages, n other
  than 1, prompt_cache_key) are never sent. A request over NS_MAX_CALL_TOKENS (prompt plus max tokens, estimated at
  3 characters a token) is refused before any network, because a single request over 8,000 tokens fails at once.
* every call runs as its own task so the kill switch can cancel it mid-request, and every call writes ONE trace
  event holding the redacted request, the full response, tokens, estimated cost and what happened.
* a call never starts inside an open database transaction (`idle_guard`).
"""

from __future__ import annotations

import asyncio
import math
import random
import time
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime
from decimal import Decimal
from typing import Any, Literal

import openai

from nightshift.canonical import canonical_json
from nightshift.config import Settings
from nightshift.control.trace import TraceWriter
from nightshift.intake.redact import redact_data
from nightshift.llm.budget import (
    KILL_LATCH,
    BadGeneration,
    BudgetExceeded,
    CallTooLarge,
    IncidentBudget,
    Killed,
    KillLatch,
    LlmError,
    MockMiss,
    NoKey,
)
from nightshift.llm.cassettes import Cassette, CassetteStore, request_key

try:  # openai 3.x runs on httpx2; older releases on httpx
    import httpx2 as _http
except ImportError:  # pragma: no cover
    import httpx as _http  # type: ignore[no-redef]

Role = Literal["planner", "diagnoser", "reader"]
TIMEOUT_SECONDS = 30.0
MAX_RETRIES = 3
# output_parse_failed: what Groq sent on 2026-11-30 when the model answered in plain text
# where a tool call or JSON was needed.
BAD_GENERATION_CODES = frozenset({"json_validate_failed", "tool_use_failed", "output_parse_failed"})
CHARS_PER_TOKEN = 3
ALLOWED_REQUEST_FIELDS = frozenset(
    {
        "model",
        "messages",
        "tools",
        "tool_choice",
        "response_format",
        "max_completion_tokens",
        "temperature",
        "reasoning_effort",
    }
)
FEEDBACK = (
    "Your previous reply was rejected by the API ({code}). Reply again, with only valid output of the kind that was "
    "asked for: either a valid tool call with every required argument, or a single valid JSON object."
)
Sleep = Callable[[float], Awaitable[None]]


@dataclass(frozen=True)
class Call:
    role: Role
    purpose: str
    messages: list[dict[str, Any]]
    tools: list[dict[str, Any]] | None = None
    json_mode: bool = False
    max_tokens: int = 1200
    temperature: float = 0.0


@dataclass(frozen=True)
class ToolCall:
    id: str
    name: str
    arguments: str


@dataclass(frozen=True)
class Completion:
    content: str
    tool_calls: tuple[ToolCall, ...]
    finish_reason: str
    input_tokens: int
    output_tokens: int
    tokens_estimated: bool
    model: str
    source: Literal["cassette", "live"]
    cassette_key: str
    cost_micro_usd: int
    attempts: int = 1

    def response_dict(self) -> dict[str, Any]:
        return {
            "content": self.content,
            "tool_calls": [{"id": t.id, "name": t.name, "arguments": t.arguments} for t in self.tool_calls],
            "finish_reason": self.finish_reason,
            "usage": {"input": self.input_tokens, "output": self.output_tokens, "estimated": self.tokens_estimated},
        }


# ---------------------------------------------------------------- building the request


def validate_tool_schemas(tools: list[dict[str, Any]]) -> None:
    """Groq rejects a schema whose `required` names a property that is not in `properties`. Catch it here."""

    def walk(schema: Any, where: str) -> None:
        if not isinstance(schema, dict):
            return
        properties = schema.get("properties", {})
        for name in schema.get("required", []):
            if name not in properties:
                raise ValueError(f"{where}: required property {name!r} is not in properties")
        for key, value in properties.items():
            walk(value, f"{where}.{key}")
        walk(schema.get("items"), f"{where}[]")

    for tool in tools:
        function = tool["function"]
        walk(function.get("parameters", {}), function["name"])


def build_request(call: Call, model: str, reasoning_effort: str | None = None) -> dict[str, Any]:
    if call.tools and call.json_mode:
        raise ValueError("a call uses tools or JSON mode, not both")
    messages = [{key: value for key, value in message.items() if key != "name"} for message in call.messages]
    request: dict[str, Any] = {
        "model": model,
        "messages": messages,
        "max_completion_tokens": call.max_tokens,
        "temperature": call.temperature,
    }
    if call.tools:
        validate_tool_schemas(call.tools)
        request["tools"] = call.tools
        request["tool_choice"] = "auto"
    if call.json_mode:
        request["response_format"] = {"type": "json_object"}
    if reasoning_effort:
        request["reasoning_effort"] = reasoning_effort
    assert set(request) <= ALLOWED_REQUEST_FIELDS
    return request


def estimate_tokens(request: dict[str, Any]) -> int:
    """A deliberately high estimate of the prompt: messages and tool schemas at three characters a token."""
    text = canonical_json({"messages": request["messages"], "tools": request.get("tools", [])})
    return math.ceil(len(text) / CHARS_PER_TOKEN)


def _clean(value: Any) -> Any:
    """Make model output safe for the trace: no NUL, no lone surrogates (Postgres cannot store them)."""
    if isinstance(value, str):
        return value.replace("\x00", "").encode("utf-8", "replace").decode("utf-8")
    if isinstance(value, dict):
        return {key: _clean(inner) for key, inner in value.items()}
    if isinstance(value, list | tuple):
        return [_clean(inner) for inner in value]
    return value


# ---------------------------------------------------------------- reading the stream


@dataclass
class _Accumulator:
    content: list[str] = field(default_factory=list)
    tools: dict[int, dict[str, str]] = field(default_factory=dict)
    finish: str = ""
    usage: tuple[int, int] | None = None

    def add(self, chunk: Any) -> None:
        data = chunk.model_dump()
        for choice in data.get("choices") or []:
            delta = choice.get("delta") or {}
            if delta.get("content"):
                self.content.append(delta["content"])
            for part in delta.get("tool_calls") or []:
                slot = self.tools.setdefault(part.get("index", 0), {"id": "", "name": "", "arguments": ""})
                function = part.get("function") or {}
                slot["id"] = part.get("id") or slot["id"]
                slot["name"] += function.get("name") or ""
                slot["arguments"] += function.get("arguments") or ""
            if choice.get("finish_reason"):
                self.finish = choice["finish_reason"]
        usage = data.get("usage") or ((getattr(chunk, "model_extra", None) or {}).get("x_groq") or {}).get("usage")
        if isinstance(usage, dict):
            given = usage.get("prompt_tokens", usage.get("input_tokens"))
            made = usage.get("completion_tokens", usage.get("output_tokens"))
            if given is not None and made is not None:
                self.usage = (int(given), int(made))


# ---------------------------------------------------------------- the client


class LlmClient:
    def __init__(
        self,
        settings: Settings,
        *,
        trace: TraceWriter | None = None,
        store: CassetteStore | None = None,
        latch: KillLatch | None = None,
        transport: Any = None,
        sleep: Sleep = asyncio.sleep,
        jitter: Callable[[], float] = random.random,
        idle_guard: Callable[[], None] | None = None,
        mode: str | None = None,
    ) -> None:
        self.settings = settings
        self.mode = mode or settings.llm_mode
        self.trace = trace
        self.store = store or CassetteStore()
        self.latch = latch or KILL_LATCH
        self._transport = transport
        self._sleep = sleep
        self._jitter = jitter
        self._idle_guard = idle_guard
        self._http: Any = None
        self._client: openai.AsyncOpenAI | None = None
        self._tasks: set[asyncio.Task[Completion]] = set()
        self._key_index = 0

    # -------------------------------------------------------- public

    def model_for(self, role: Role) -> str:
        return self.settings.reader_model if role == "reader" else self.settings.planner_model

    def cost_micro_usd(self, role: Role, input_tokens: int, output_tokens: int) -> int:
        """Dollars per million tokens equal micro-dollars per token, so the cost is a whole number of micro-dollars."""
        reader = role == "reader"
        price_in = self.settings.reader_price_input if reader else self.settings.price_input
        price_out = self.settings.reader_price_output if reader else self.settings.price_output
        return int((Decimal(input_tokens) * price_in + Decimal(output_tokens) * price_out).to_integral_value())

    async def complete(
        self, call: Call, *, incident_id: str | None = None, budget: IncidentBudget | None = None
    ) -> Completion:
        """Run one model call as its own task, so cancelling the caller (or `cancel_all`) stops it mid-request."""
        task = asyncio.create_task(self._run(call, incident_id, budget))
        self._tasks.add(task)
        task.add_done_callback(self._tasks.discard)
        try:
            return await task
        except asyncio.CancelledError:
            task.cancel()
            raise

    def cancel_all(self) -> int:
        """The kill switch's hook: cancel every call in flight. Returns how many."""
        pending = [task for task in self._tasks if not task.done()]
        for task in pending:
            task.cancel()
        return len(pending)

    async def aclose(self) -> None:
        await self._discard_client()

    # -------------------------------------------------------- one call

    async def _run(self, call: Call, incident_id: str | None, budget: IncidentBudget | None) -> Completion:
        model = self.model_for(call.role)
        request = build_request(call, model, self.settings.reasoning_effort)
        key = request_key(request)
        started = time.monotonic()
        meta: dict[str, Any] = {"attempts": 0, "bad_generation": None}
        try:
            if self.latch.is_set():
                raise Killed("the kill latch is set")
            estimated = estimate_tokens(request)
            if estimated + call.max_tokens > self.settings.max_call_tokens:
                raise CallTooLarge(
                    f"{estimated} prompt tokens plus {call.max_tokens} output exceed NS_MAX_CALL_TOKENS "
                    f"({self.settings.max_call_tokens})"
                )
            if budget is not None:
                budget.check(estimated + call.max_tokens)
            if self.mode == "mock" or (self.mode == "record_missing" and self.store.load(key) is not None):
                completion = self._replay(call, request, key, model)
            else:
                completion = await self._live(call, request, key, model, estimated, meta)
                if self.mode in ("record", "record_missing"):
                    self._record(call, request, completion)
            if budget is not None:
                budget.charge(completion.input_tokens + completion.output_tokens, completion.cost_micro_usd)
            self._trace(call, request, key, completion, "ok", None, started, incident_id, meta)
            return completion
        except asyncio.CancelledError:
            await self._discard_client()
            self._trace(call, request, key, None, "stopped", "cancelled", started, incident_id, meta)
            raise
        except LlmError as error:
            if isinstance(error, Killed):
                await self._discard_client()
            if self.mode in ("record", "record_missing") and isinstance(error, BadGeneration):
                self._record_failure(call, request, key, meta)
            outcome = "skipped" if isinstance(error, MockMiss | BudgetExceeded | CallTooLarge) else "error"
            self._trace(call, request, key, None, outcome, error.code, started, incident_id, meta)
            raise

    # -------------------------------------------------------- mock and record

    def _replay(self, call: Call, request: dict[str, Any], key: str, model: str) -> Completion:
        cassette = self.store.load(key)
        if cassette is None:
            raise MockMiss(f"no cassette for request {key[:12]} ({call.purpose})")
        r = cassette.response
        if r.get("error") == "bad_generation":  # a recorded failure replays as the same failure
            raise BadGeneration(f"the API rejected the model's output twice ({r.get('code')}) [recorded]")
        usage = r.get("usage", {})
        return Completion(
            content=r.get("content", ""),
            tool_calls=tuple(ToolCall(t["id"], t["name"], t["arguments"]) for t in r.get("tool_calls", [])),
            finish_reason=r.get("finish_reason", "stop"),
            input_tokens=int(usage.get("input", 0)),
            output_tokens=int(usage.get("output", 0)),
            tokens_estimated=bool(usage.get("estimated", False)),
            model=model,
            source="cassette",
            cassette_key=key,
            cost_micro_usd=0,  # replaying costs nothing, and the trace says so
        )

    def _record_failure(self, call: Call, request: dict[str, Any], key: str, meta: dict[str, Any]) -> None:
        """A call the API rejected twice is also a fact worth replaying: without it, mock mode would report a missing
        recording where the live run reported a malformed generation. Only the error code is kept, never the output."""
        redacted, _ = redact_data(request, canary=self.settings.canary)
        failed = meta.get("bad_generation") or {}
        info = {
            "model": self.model_for(call.role),
            "recorded_by": "live-recording",
            "recorded_at": datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ"),
            "purpose": call.purpose,
            "role": call.role,
            "attempts": meta.get("attempts", 0),
        }
        response = {"error": "bad_generation", "code": failed.get("code")}
        self.store.save(Cassette(key, redacted, response, info))

    def _record(self, call: Call, request: dict[str, Any], completion: Completion) -> None:
        redacted, _ = redact_data(request, canary=self.settings.canary)
        meta = {
            "model": completion.model,
            "recorded_by": "live-recording",
            "recorded_at": datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ"),
            "purpose": call.purpose,
            "role": call.role,
            "attempts": completion.attempts,
        }
        self.store.save(Cassette(completion.cassette_key, redacted, completion.response_dict(), meta))

    # -------------------------------------------------------- live

    def _kill_check(self) -> None:
        if self.latch.is_set():
            raise Killed("the kill latch is set")

    def _get_client(self) -> openai.AsyncOpenAI:
        if self._client is None:
            options: dict[str, Any] = {"http2": False, "timeout": TIMEOUT_SECONDS}
            if self._transport is not None:
                options["transport"] = self._transport
            self._http = _http.AsyncClient(**options)
            self._client = openai.AsyncOpenAI(
                api_key=self._current_key(),
                base_url=self.settings.llm_base_url,
                max_retries=0,
                timeout=TIMEOUT_SECONDS,
                http_client=self._http,
            )
        return self._client

    def _current_key(self) -> str:
        keys = self.settings.llm_api_keys
        return keys[self._key_index % len(keys)] if keys else "none"

    async def _rotate_key(self) -> None:
        """Move to the next key (one per account) with a fresh client. The key itself is never traced or logged."""
        self._key_index = (self._key_index + 1) % max(1, len(self.settings.llm_api_keys))
        await self._discard_client()

    async def _discard_client(self) -> None:
        """Close and throw away the client after a cancel or a kill: a cancelled request can leave a pool slot stuck."""
        http, self._client, self._http = self._http, None, None
        if http is not None:
            try:
                await http.aclose()
            except Exception:  # noqa: BLE001  (closing a half-dead connection must not mask the real error)
                pass

    def _delay(self, error: openai.APIStatusError | None, attempt: int) -> float:
        if error is not None:
            header = error.response.headers.get("retry-after")
            try:
                if header is not None:
                    return min(60.0, max(0.0, float(header)))
            except ValueError:
                pass
        return min(30.0, 2.0**attempt + self._jitter())

    async def _live(
        self, call: Call, request: dict[str, Any], key: str, model: str, estimated: int, meta: dict[str, Any]
    ) -> Completion:
        if not self.settings.llm_api_key:
            raise NoKey("no model key is configured (set NS_LLM_API_KEY in .env)")
        payload = dict(request)
        retries = 0
        bad = 0
        rotations = 0
        spare = len(self.settings.llm_api_keys) - 1
        while True:
            self._kill_check()  # the top of every attempt
            meta["attempts"] += 1
            if self._idle_guard is not None:
                self._idle_guard()
            try:
                acc = await self._stream_once(payload)
                break
            except openai.RateLimitError as error:
                if rotations < spare:  # another account's key has its own limits: try it before waiting
                    rotations += 1
                    meta["key_rotations"] = rotations
                    await self._rotate_key()
                    continue
                retries += 1
                if retries > MAX_RETRIES:
                    raise LlmError("rate limited after 3 retries", "rate_limited") from error
                await self._sleep(self._delay(error, retries))
            except openai.APIStatusError as error:
                body = error.body if isinstance(error.body, dict) else {}
                code = body.get("code")
                if error.status_code == 400 and code in BAD_GENERATION_CODES:
                    bad += 1
                    meta["bad_generation"] = {"code": code, "failed_generation": body.get("failed_generation")}
                    if bad > 1:
                        raise BadGeneration(f"the API rejected the model's output twice ({code})") from error
                    payload["messages"] = [
                        *payload["messages"],
                        {"role": "user", "content": FEEDBACK.format(code=code)},
                    ]
                    continue
                if error.status_code in (401, 403) and rotations < spare:  # this key was refused; try the next
                    rotations += 1
                    meta["key_rotations"] = rotations
                    await self._rotate_key()
                    continue
                if error.status_code >= 500:
                    retries += 1
                    if retries > MAX_RETRIES:
                        raise LlmError(f"server error {error.status_code}", "server_error") from error
                    await self._sleep(self._delay(error, retries))
                    continue
                raise LlmError(
                    f"the API refused the request (HTTP {error.status_code}, {code})", f"http_{error.status_code}"
                ) from error
            except openai.APIConnectionError as error:
                retries += 1
                if retries > MAX_RETRIES:
                    raise LlmError("the model did not answer in time", "timeout") from error
                await self._sleep(self._delay(None, retries))
            except (
                openai.APIError
            ) as error:  # an error event inside a stream carries no HTTP status (seen live on Groq)
                body = error.body if isinstance(error.body, dict) else {}
                code = getattr(error, "code", None) or body.get("code")
                if code not in BAD_GENERATION_CODES:
                    raise LlmError(f"the stream reported an error ({code})", "stream_error") from error
                bad += 1
                meta["bad_generation"] = {"code": code, "failed_generation": body.get("failed_generation")}
                if bad > 1:
                    raise BadGeneration(f"the API rejected the model's output twice ({code})") from error
                payload["messages"] = [*payload["messages"], {"role": "user", "content": FEEDBACK.format(code=code)}]
            except TimeoutError as error:
                retries += 1
                if retries > MAX_RETRIES:
                    raise LlmError("the model did not answer in time", "timeout") from error
                await self._sleep(self._delay(None, retries))
        content = "".join(acc.content)
        calls = tuple(ToolCall(t["id"], t["name"], t["arguments"]) for _, t in sorted(acc.tools.items()))
        if acc.usage is not None:
            given, made, guessed = acc.usage[0], acc.usage[1], False
        else:
            given = estimated
            made = math.ceil((len(content) + sum(len(c.arguments) + len(c.name) for c in calls)) / CHARS_PER_TOKEN)
            guessed = True
        return Completion(
            content=content,
            tool_calls=calls,
            finish_reason=acc.finish or "stop",
            input_tokens=given,
            output_tokens=made,
            tokens_estimated=guessed,
            model=model,
            source="live",
            cassette_key=key,
            cost_micro_usd=self.cost_micro_usd(call.role, given, made),
            attempts=meta["attempts"],
        )

    async def _stream_once(self, payload: dict[str, Any]) -> _Accumulator:
        client = self._get_client()
        acc = _Accumulator()
        async with asyncio.timeout(TIMEOUT_SECONDS):
            stream = await client.chat.completions.create(**payload, stream=True)
            try:
                async for chunk in stream:
                    acc.add(chunk)
                    self._kill_check()
            finally:
                await stream.close()
        return acc

    # -------------------------------------------------------- the trace

    def _trace(
        self,
        call: Call,
        request: dict[str, Any],
        key: str,
        completion: Completion | None,
        outcome: str,
        error_code: str | None,
        started: float,
        incident_id: str | None,
        meta: dict[str, Any],
    ) -> None:
        if self.trace is None:
            return
        canary = self.settings.canary
        redacted_request, masked_in = redact_data(_clean(request), canary=canary)
        result: dict[str, Any] = {"cassette_key": key, "attempts": meta["attempts"], "mode": self.mode}
        tokens: dict[str, int] = {}
        masked_out = 0
        if completion is not None:
            response, masked_out = redact_data(_clean(completion.response_dict()), canary=canary)
            result.update(
                response=response,
                source=completion.source,
                tokens_estimated=completion.tokens_estimated,
                cost_usd=f"{completion.cost_micro_usd / 1_000_000:.6f}",
                cost_note="mock replay costs nothing"
                if completion.source == "cassette"
                else "estimated from list prices",
            )
            tokens = {
                "input": completion.input_tokens,
                "output": completion.output_tokens,
                "cost_micro_usd": completion.cost_micro_usd,
            }
        if error_code:
            result["error"] = error_code
        if meta.get("bad_generation"):
            bad, _ = redact_data(_clean(meta["bad_generation"]), canary=canary)
            result["bad_generation"] = bad
        result["redactions"] = masked_in + masked_out
        self.trace.append(
            actor="llm",
            saw=f"{call.role} call {call.purpose}",
            decided={"ok": "answered", "stopped": "cancelled mid-request", "skipped": "not sent", "error": "failed"}[
                outcome
            ],
            tool="chat_completion",
            args={"role": call.role, "purpose": call.purpose, "model": request["model"], "request": redacted_request},
            result=result,
            outcome=outcome,  # type: ignore[arg-type]
            tokens=tokens,
            latency_ms=int((time.monotonic() - started) * 1000),
            incident_id=incident_id,
        )
