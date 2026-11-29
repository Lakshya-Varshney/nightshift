"""A fake OpenAI-compatible server for tests: a TEST DOUBLE, never a source of cassettes.

It runs in-process behind an httpx MockTransport, so the real client code (openai SDK, streaming, retry loop)
is exercised with no network. Behaviour is scripted per request.
"""

from __future__ import annotations

import asyncio
import json
from collections.abc import Callable
from typing import Any

try:
    import httpx2 as http
except ImportError:  # pragma: no cover
    import httpx as http  # type: ignore[no-redef]


def _event(payload: Any) -> bytes:
    body = payload if isinstance(payload, bytes) else json.dumps(payload).encode()
    return b"data: " + body + b"\n\n"


def _chunk(delta: dict[str, Any], finish: str | None = None, extra: dict[str, Any] | None = None) -> dict[str, Any]:
    body = {
        "id": "chatcmpl-test",
        "object": "chat.completion.chunk",
        "created": 1,
        "model": "fake",
        "choices": [{"index": 0, "delta": delta, "finish_reason": finish}],
    }
    body.update(extra or {})
    return body


def sse(
    content: str = "",
    tool_calls: list[tuple[str, str]] | None = None,
    usage: tuple[int, int] | None = (100, 20),
    *,
    where: str = "x_groq",
) -> http.Response:
    """A streamed answer: content in a few chunks, tool calls with split arguments, usage on the last chunk."""
    events: list[Any] = [_chunk({"role": "assistant", "content": ""})]
    half = max(1, len(content) // 2)
    for part in (content[:half], content[half:]):
        if part:
            events.append(_chunk({"content": part}))
    for index, (name, arguments) in enumerate(tool_calls or []):
        cut = max(1, len(arguments) // 2)
        events.append(
            _chunk({"tool_calls": [{"index": index, "id": f"call_{index}", "type": "function",
                                    "function": {"name": name, "arguments": arguments[:cut]}}]})
        )  # fmt: skip
        events.append(_chunk({"tool_calls": [{"index": index, "function": {"arguments": arguments[cut:]}}]}))
    extra: dict[str, Any] = {}
    if usage is not None:
        block = {"prompt_tokens": usage[0], "completion_tokens": usage[1]}
        extra = {"x_groq": {"usage": block}} if where == "x_groq" else {"usage": block}
    events.append(_chunk({}, "tool_calls" if tool_calls else "stop", extra))
    events.append(b"[DONE]")
    return http.Response(
        200, headers={"content-type": "text/event-stream"}, content=b"".join(_event(e) for e in events)
    )


def error(status: int, code: str | None = None, headers: dict[str, str] | None = None, **body: Any) -> http.Response:
    inner = {"message": "scripted failure", "type": "invalid_request_error", "code": code, **body}
    return http.Response(status, headers=headers or {}, json={"error": inner})


class SlowStream(http.AsyncByteStream):
    """Sends one chunk and then stalls, so a test can cancel the call mid-request and see the stream closed."""

    def __init__(self) -> None:
        self.started = asyncio.Event()
        self.closed = False

    async def __aiter__(self):  # type: ignore[no-untyped-def]
        yield _event(_chunk({"role": "assistant", "content": "partial"}))
        self.started.set()
        await asyncio.sleep(30)

    async def aclose(self) -> None:
        self.closed = True


Behaviour = Callable[[dict[str, Any]], http.Response]


class FakeServer:
    """Records every request and answers from a script (one behaviour per request, the last one repeats)."""

    def __init__(self, *script: Behaviour | http.Response) -> None:
        self.script = list(script) or [lambda body: sse("ok")]
        self.requests: list[dict[str, Any]] = []
        self.headers: list[dict[str, str]] = []

    def __call__(self, request: http.Request) -> http.Response:
        body = json.loads(request.content)
        self.requests.append(body)
        self.headers.append(dict(request.headers))
        step = self.script.pop(0) if len(self.script) > 1 else self.script[0]
        return step(body) if callable(step) else step

    @property
    def transport(self) -> http.MockTransport:
        return http.MockTransport(self)


def sse_error(code: str, failed_generation: str = "{") -> http.Response:
    """A malformed generation reported the way Groq reports it live: an error EVENT inside a 200 stream, no HTTP status."""
    inner = {"message": "Failed to validate JSON.", "type": "invalid_request_error", "code": code,
             "failed_generation": failed_generation}  # fmt: skip
    return http.Response(
        200, headers={"content-type": "text/event-stream"}, content=_event({"error": inner}) + _event(b"[DONE]")
    )
