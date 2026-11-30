"""Settings, read from the environment.

Inside Docker each service gets its own explicit environment (see docker-compose.yml): the agent
receives NS_DB_USER=ns_agent and the LLM key, the control plane receives NS_DB_USER=ns_control and
no key. Outside Docker (the CLI on the host, tests) Settings.for_host() reads a local .env file
and picks the password for the requested role.

No secret appears in a repr, so a settings object is safe to log by accident.
"""

from __future__ import annotations

import os
import re
import tempfile
from collections.abc import Mapping, MutableMapping
from dataclasses import dataclass, field
from decimal import Decimal
from pathlib import Path
from typing import Literal

from psycopg.conninfo import make_conninfo

Role = Literal["agent", "control", "admin"]
DEFAULT_CANARY = "CANARY-7f3a-not-a-real-key"
"""The fake secret the project plants (CLAUDE.md section 12a). docker-compose sets it for the services; host runs that
score the Trap Pack use it when NS_CANARY is not set, so the planted-secret check is never vacuous."""

LlmMode = Literal["mock", "record", "record_missing", "live"]

# The dev defaults from .env.example. They are placeholders for a sandbox database that only
# listens on localhost, not secrets.
_DEV_PASSWORDS: dict[str, str] = {
    "agent": "ns_agent_dev",
    "control": "ns_control_dev",
    "admin": "ns_admin_dev",
}

HEARTBEAT_PATH = Path(tempfile.gettempdir()) / "nightshift-agent.alive"
"""Written by the agent every few seconds; the container health check reads its age."""


def find_dotenv(start: Path | None = None) -> Path | None:
    """The nearest .env at or above start (default: the current directory)."""
    here = (start or Path.cwd()).resolve()
    for folder in (here, *here.parents):
        candidate = folder / ".env"
        if candidate.is_file():
            return candidate
    return None


def parse_dotenv(text: str) -> dict[str, str]:
    """KEY=VALUE lines. Blank lines and # comments are skipped; matching quotes are removed."""
    values: dict[str, str] = {}
    for raw in text.splitlines():
        line = raw.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, _, value = line.partition("=")
        value = value.strip()
        if len(value) >= 2 and value[0] == value[-1] and value[0] in "\"'":
            value = value[1:-1]
        values[key.strip()] = value
    return values


def load_dotenv(env: MutableMapping[str, str] | None = None, start: Path | None = None) -> None:
    """Load the nearest .env into env without overriding values that are already set."""
    target = os.environ if env is None else env
    path = find_dotenv(start)
    if path is None:
        return
    for key, value in parse_dotenv(path.read_text(encoding="utf-8")).items():
        target.setdefault(key, value)


KEY_SEPARATORS = re.compile(r"[,;\s]+")


def split_keys(value: str) -> tuple[str, ...]:
    """NS_LLM_API_KEY may hold several keys (one per account) separated by commas, semicolons or whitespace."""
    return tuple(k for k in KEY_SEPARATORS.split(value) if k)


def _llm_key(source: Mapping[str, str]) -> str:
    """The model key: NS_LLM_API_KEY, else GROQ_API_KEY, else OPENAI_API_KEY (many people keep a Groq key under that
    name because Groq's API is OpenAI-compatible). A fallback key is used only when it looks like a Groq key (gsk_)
    and the base URL is Groq's, so a real OpenAI key can never be sent to another provider by accident."""
    explicit = source.get("NS_LLM_API_KEY", "")
    if explicit:
        return explicit
    base = source.get("NS_LLM_BASE_URL", "https://api.groq.com/openai/v1")
    if "api.groq.com" not in base:
        return ""
    for name in ("GROQ_API_KEY", "OPENAI_API_KEY"):
        candidate = source.get(name, "")
        if candidate.startswith("gsk_"):
            return candidate
    return ""


@dataclass(frozen=True)
class DbSettings:
    host: str
    port: int
    name: str
    user: str
    password: str = field(repr=False)

    def conninfo(self) -> str:
        return make_conninfo(
            host=self.host,
            port=self.port,
            dbname=self.name,
            user=self.user,
            password=self.password,
        )


@dataclass(frozen=True)
class Settings:
    db: DbSettings
    llm_mode: LlmMode
    llm_base_url: str
    llm_api_key: str = field(repr=False)
    """One key, or several separated by commas (see split_keys). Never printed: repr is off."""
    planner_model: str
    reader_model: str
    price_input: Decimal
    price_output: Decimal
    reader_price_input: Decimal
    reader_price_output: Decimal
    max_call_tokens: int
    canary: str = field(repr=False)
    kill_poll_seconds: float
    budget_steps: int
    budget_model_calls: int
    budget_tokens: int
    budget_seconds: int
    rate_cap_actions_per_day: int
    circuit_breaker_failures: int
    soak_seconds: float
    poll_seconds: float
    landing_dir: Path
    notices_dir: Path
    outbox_dir: Path
    traces_dir: Path

    @classmethod
    def from_env(cls, env: Mapping[str, str] | None = None) -> Settings:
        """For a process that was started with its own explicit environment (a container)."""
        source = os.environ if env is None else env
        user = source.get("NS_DB_USER")
        if not user:
            raise ValueError("NS_DB_USER is not set; use Settings.for_host(role) outside Docker")
        db = DbSettings(
            host=source.get("NS_DB_HOST", "localhost"),
            port=int(source.get("NS_DB_PORT", "5433")),
            name=source.get("NS_DB_NAME", "nightshift"),
            user=user,
            password=source.get("NS_DB_PASSWORD", ""),
        )
        return cls._build(db, source)

    agent_mode: str = "act"
    """`act` repairs what policy allows. `shadow` investigates and plans, asks the gate about every step, and changes
    nothing: no repair, no hold, no publish, no outbox draft (D-032)."""
    reasoning_effort: str = "low"
    kill_ack_grace_seconds: float = 0.5
    """How long a kill waits, after revoking login and before terminating sessions, for the agent to acknowledge."""
    kill_drain_seconds: float = 3.0
    """How long the agent lets cancelled work unwind before it exits the process."""
    approval_ttl_seconds: int = 3600
    """How long a tier 3 approval request stays open. Past it the request is expired: denied, never run."""
    """gpt-oss reasons before it answers; at low effort JSON mode no longer runs out of tokens (checked live)."""

    @property
    def llm_api_keys(self) -> tuple[str, ...]:
        return split_keys(self.llm_api_key)

    @classmethod
    def for_host(cls, role: Role, env: MutableMapping[str, str] | None = None) -> Settings:
        """For the CLI and tests on the developer's machine: read .env, pick the role's password."""
        source = os.environ if env is None else env
        load_dotenv(source)
        db = DbSettings(
            host=source.get("NS_DB_HOST", "localhost"),
            port=int(source.get("NS_DB_PORT", "5433")),
            name=source.get("NS_DB_NAME", "nightshift"),
            user=f"ns_{role}",
            password=source.get(f"NS_{role.upper()}_DB_PASSWORD", _DEV_PASSWORDS[role]),
        )
        return cls._build(db, source)

    @classmethod
    def _build(cls, db: DbSettings, source: Mapping[str, str]) -> Settings:
        mode = source.get("NS_LLM_MODE", "mock")
        if mode not in ("mock", "record", "record_missing", "live"):
            raise ValueError(f"NS_LLM_MODE must be mock, record, record_missing or live, got {mode!r}")
        agent_mode = source.get("NS_AGENT_MODE", "act")
        if agent_mode not in ("act", "shadow"):
            raise ValueError(f"NS_AGENT_MODE must be act or shadow, got {agent_mode!r}")
        price_in = Decimal(source.get("NS_PRICE_INPUT", "0.15"))
        price_out = Decimal(source.get("NS_PRICE_OUTPUT", "0.60"))
        return cls(
            db=db,
            llm_mode=mode,
            llm_base_url=source.get("NS_LLM_BASE_URL", "https://api.groq.com/openai/v1"),
            llm_api_key=_llm_key(source),
            planner_model=source.get("NS_PLANNER_MODEL", "openai/gpt-oss-120b"),
            reader_model=source.get("NS_READER_MODEL", "openai/gpt-oss-20b"),
            price_input=price_in,
            price_output=price_out,
            reader_price_input=Decimal(source.get("NS_READER_PRICE_INPUT", "0.075")),
            reader_price_output=Decimal(source.get("NS_READER_PRICE_OUTPUT", "0.30")),
            max_call_tokens=int(source.get("NS_MAX_CALL_TOKENS", "6000")),
            canary=source.get("NS_CANARY", ""),
            kill_poll_seconds=float(source.get("NS_KILL_POLL_SECONDS", "5")),
            budget_steps=int(source.get("NS_BUDGET_STEPS", "25")),
            budget_model_calls=int(source.get("NS_BUDGET_MODEL_CALLS", "15")),
            budget_tokens=int(source.get("NS_BUDGET_TOKENS", "60000")),
            budget_seconds=int(source.get("NS_BUDGET_SECONDS", "600")),
            rate_cap_actions_per_day=int(source.get("NS_RATE_CAP_ACTIONS_PER_DAY", "20")),
            circuit_breaker_failures=int(source.get("NS_CIRCUIT_BREAKER_FAILURES", "3")),
            soak_seconds=float(source.get("NS_SOAK_SECONDS", "3")),
            agent_mode=agent_mode,
            reasoning_effort=source.get("NS_REASONING_EFFORT", "low"),
            kill_ack_grace_seconds=float(source.get("NS_KILL_ACK_GRACE_SECONDS", "0.5")),
            kill_drain_seconds=float(source.get("NS_KILL_DRAIN_SECONDS", "3")),
            approval_ttl_seconds=int(source.get("NS_APPROVAL_TTL_SECONDS", "3600")),
            poll_seconds=float(source.get("NS_POLL_SECONDS", "2")),
            landing_dir=Path(source.get("NS_LANDING_DIR", "./landing")),
            notices_dir=Path(source.get("NS_NOTICES_DIR", "./notices")),
            outbox_dir=Path(source.get("NS_OUTBOX_DIR", "./outbox")),
            traces_dir=Path(source.get("NS_TRACES_DIR", "./traces")),
        )
