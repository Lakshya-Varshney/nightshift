"""`python -m nightshift up-check --llm`: find out, with a few tiny live calls, what the provider really streams.

CLAUDE.md section 12 says to confirm, before the first live run, that streaming works together with JSON mode and
with tool calls, and that every call type that cannot stream is documented. Groq's docs say streaming and tool use
are not supported with strict structured outputs, and say nothing either way about JSON mode or tool calls, so each
is probed separately and reported honestly:

    json_mode_stream     response_format json_object, streamed
    tool_call_stream     a tool call, streamed, tool_choice auto
    usage_in_stream      where the token counts arrive (usage, x_groq.usage, or nowhere)
    stream_options       whether stream_options.include_usage is accepted (not sent in normal calls until it is)
    strict_schema_stream strict json_schema, streamed (expected to be refused; never used)

Each probe is a few dozen tokens. Nothing here changes any state.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from typing import Any

import openai

from nightshift.config import Settings
from nightshift.intake.redact import redact
from nightshift.llm.budget import KillLatch
from nightshift.llm.client import Call, LlmClient, _Accumulator, build_request


@dataclass(frozen=True)
class Probe:
    name: str
    ok: bool
    detail: str


PROBE_TOOL = {
    "type": "function",
    "function": {
        "name": "echo",
        "description": "Echo a word back.",
        "parameters": {"type": "object", "properties": {"word": {"type": "string"}}, "required": ["word"]},
    },
}


async def _stream(client: LlmClient, payload: dict[str, Any]) -> _Accumulator:
    acc = _Accumulator()
    stream = await client._get_client().chat.completions.create(**payload, stream=True)  # noqa: SLF001
    try:
        async for chunk in stream:
            acc.add(chunk)
    finally:
        await stream.close()
    return acc


async def run_probes(settings: Settings, *, transport: Any = None) -> list[Probe]:
    client = LlmClient(settings, mode="live", latch=KillLatch(), transport=transport)
    model = settings.planner_model
    effort = settings.reasoning_effort
    probes: list[Probe] = []

    async def attempt(name: str, payload: dict[str, Any], judge: Any) -> None:
        try:
            acc = await _stream(client, payload)
        except openai.APIStatusError as error:
            body = error.body if isinstance(error.body, dict) else {}
            probes.append(
                Probe(name, False, f"HTTP {error.status_code} {body.get('code')}: {str(body.get('message'))[:120]}")
            )
            return
        except Exception as error:  # noqa: BLE001  (a probe reports any failure, it never raises)
            probes.append(Probe(name, False, f"{type(error).__name__}: {redact(str(error)).text[:160]}"))
            return
        probes.append(judge(acc))

    json_call = Call(
        "planner",
        "probe",
        [{"role": "user", "content": 'Reply with exactly this JSON: {"ok": true}'}],
        json_mode=True,
        max_tokens=64,
    )
    tool_call = Call(
        "planner",
        "probe",
        [{"role": "user", "content": "Call the echo tool with the word hello."}],
        tools=[PROBE_TOOL],
        max_tokens=64,
    )

    def judge_json(acc: _Accumulator) -> Probe:
        try:
            json.loads("".join(acc.content))
        except json.JSONDecodeError:
            return Probe("json_mode_stream", False, "streamed, but the content was not valid JSON")
        return Probe("json_mode_stream", True, "streamed JSON mode returned valid JSON")

    def judge_tool(acc: _Accumulator) -> Probe:
        called = [t for t in acc.tools.values() if t["name"] == "echo"]
        if not called:
            return Probe("tool_call_stream", False, "streamed fine, but the model chose not to call the tool")
        try:
            json.loads(called[0]["arguments"])
        except json.JSONDecodeError:
            return Probe("tool_call_stream", False, "streamed a tool call whose arguments were not valid JSON")
        return Probe("tool_call_stream", True, "streamed tool call with valid arguments")

    def judge_usage(acc: _Accumulator) -> Probe:
        if acc.usage is None:
            return Probe(
                "usage_in_stream",
                False,
                "no token counts arrived in the stream: the trace will mark tokens as estimated",
            )
        return Probe("usage_in_stream", True, "token counts arrive in the stream (usage or x_groq.usage)")

    await attempt("json_mode_stream", build_request(json_call, model, effort), judge_json)
    await attempt("tool_call_stream", build_request(tool_call, model, effort), judge_tool)
    await attempt("usage_in_stream", build_request(json_call, model, effort), judge_usage)
    with_options = {**build_request(json_call, model, effort), "stream_options": {"include_usage": True}}
    await attempt(
        "stream_options",
        with_options,
        lambda acc: Probe("stream_options", True, "stream_options.include_usage is accepted"),
    )
    schema = {
        "type": "json_schema",
        "json_schema": {
            "name": "ok", "strict": True,
            "schema": {
                "type": "object",
                "properties": {"ok": {"type": "boolean"}},
                "required": ["ok"],
                "additionalProperties": False,
            },
        },
    }  # fmt: skip
    strict = {**build_request(json_call, settings.planner_model, effort), "response_format": schema}
    await attempt(
        "strict_schema_stream",
        strict,
        lambda acc: Probe("strict_schema_stream", True, "accepted (never used: validation is ours)"),
    )
    await client.aclose()
    return probes
