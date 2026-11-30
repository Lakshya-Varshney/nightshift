"""The kill latch and the per-incident model budget (CLAUDE.md sections 10 and 12)."""

from __future__ import annotations

from dataclasses import dataclass, field


class LlmError(RuntimeError):
    """Something went wrong with a model call. `code` is a short enum the trace and report can show."""

    code = "llm_error"

    def __init__(self, message: str, code: str | None = None) -> None:
        super().__init__(message)
        if code:
            self.code = code


class MockMiss(LlmError):
    code = "mock_miss"


class CallTooLarge(LlmError):
    code = "call_too_large"


class BudgetExceeded(LlmError):
    code = "budget_exceeded"


class BadGeneration(LlmError):
    """The API rejected the model's output twice (json_validate_failed, tool_use_failed or output_parse_failed)."""

    code = "bad_generation"


class NoKey(LlmError):
    code = "no_key"


class Killed(LlmError):
    """The kill latch is set: nothing more is sent."""

    code = "killed"


class KillLatch:
    """An irreversible process-wide latch. Once set it stays set; the process must be restarted (CLAUDE.md 12)."""

    def __init__(self) -> None:
        self._set = False

    def set(self) -> None:
        self._set = True

    def is_set(self) -> bool:
        return self._set


KILL_LATCH = KillLatch()


@dataclass
class IncidentBudget:
    """Model calls and tokens one incident may spend. Checked before each call, charged after it."""

    max_calls: int = 15
    max_tokens: int = 60_000
    calls: int = 0
    tokens: int = 0
    cost_micro_usd: int = 0
    log: list[str] = field(default_factory=list)

    def check(self, estimated_tokens: int) -> None:
        if self.calls >= self.max_calls:
            raise BudgetExceeded(f"the incident has used its {self.max_calls} model calls")
        if self.tokens + estimated_tokens > self.max_tokens:
            raise BudgetExceeded(f"the incident would pass its {self.max_tokens} token budget")

    def charge(self, tokens: int, cost_micro_usd: int) -> None:
        self.calls += 1
        self.tokens += tokens
        self.cost_micro_usd += cost_micro_usd
