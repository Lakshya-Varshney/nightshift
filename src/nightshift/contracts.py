"""The data contracts every part of NightShift shares (CLAUDE.md section 11).

Do not change these without updating every user and the tests. All models are immutable and
reject unknown fields, so a typo or an injected extra key fails loudly instead of passing through.
"""

from __future__ import annotations

from datetime import datetime
from enum import StrEnum
from typing import Annotated, Any, Literal

from pydantic import (
    AwareDatetime,
    BaseModel,
    ConfigDict,
    Field,
    StringConstraints,
    model_validator,
)

from nightshift.canonical import canonical_json, sha256_hex

# ---------------------------------------------------------------- shared types

IDENT_PATTERN = r"^[a-z_][a-z0-9_]{0,62}$"
"""The only shape a catalog identifier or an action name may have (policy gate rule 2)."""

Identifier = Annotated[str, StringConstraints(pattern=IDENT_PATTERN)]
"""A catalog identifier, action name or column name. Never free text."""

EntityId = Annotated[str, StringConstraints(pattern=r"^[A-Za-z0-9_.:\-]{1,80}$")]
"""An id of an incident, finding, hypothesis, plan, step, run or trace event."""

Sha256Hex = Annotated[str, StringConstraints(pattern=r"^[0-9a-f]{64}$")]

Tier = Literal[0, 1, 2, 3]
Severity = Literal["info", "warning", "critical"]
Criticality = Literal["critical", "normal", "low"]
IncidentStatus = Literal[
    "open",
    "diagnosing",
    "planned",
    "executing",
    "verifying",
    "awaiting_approval",
    "resolved",
    "escalated",
    "rolled_back",
    "stopped",
]
HypothesisStatus = Literal["proposed", "supported", "rejected", "unknown"]
ApprovalStatus = Literal["pending", "approved", "denied", "expired", "consumed"]
Outcome = Literal["ok", "denied", "error", "skipped", "stopped"]

Metric = int | float | str | bool
ArgValue = str | int | bool | list[str]
"""An action argument. Ids, enums, numbers and lists of ids; free text never belongs here."""


class FailureClass(StrEnum):
    """The six failure classes of CLAUDE.md section 7."""

    SCHEMA_DRIFT = "schema_drift"
    DUPLICATES = "duplicates"
    NULLS_BAD_RANGES = "nulls_bad_ranges"
    TRUNCATED_CORRUPT = "truncated_corrupt"
    LATE_MISSING = "late_missing"
    BROKEN_REFERENCES = "broken_references"


class _Contract(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


# ---------------------------------------------------------------- findings and incidents


class Finding(_Contract):
    """One deterministic audit result. The auditor computes it; the model never writes one."""

    id: EntityId
    check: Identifier
    column: Identifier | None = None
    severity: Severity
    metrics: dict[str, Metric] = Field(default_factory=dict)
    row_count: int = Field(ge=0)


class Trigger(_Contract):
    type: Literal["cron", "file", "alert", "notice"]
    ref: str = Field(min_length=1, max_length=200)


class Incident(_Contract):
    id: EntityId
    opened_at: AwareDatetime
    trigger: Trigger
    pipeline: Identifier
    batch_ids: list[EntityId] = Field(default_factory=list)
    findings: list[Finding] = Field(default_factory=list)
    notice_ids: list[EntityId] = Field(default_factory=list)
    correlated_incident_ids: list[EntityId] = Field(default_factory=list)
    criticality: Criticality
    status: IncidentStatus


# ---------------------------------------------------------------- hypotheses


class Evidence(_Contract):
    """One piece of evidence. It counts only if it cites the trace event of a real tool result."""

    trace_event_id: EntityId
    note: str = Field(default="", max_length=300)


class Hypothesis(_Contract):
    id: EntityId
    failure_class: FailureClass
    params: dict[str, Metric] = Field(default_factory=dict)
    evidence_for: list[Evidence] = Field(default_factory=list)
    evidence_against: list[Evidence] = Field(default_factory=list)
    confidence: float = Field(ge=0.0, le=1.0)
    status: HypothesisStatus

    @model_validator(mode="after")
    def _supported_needs_evidence(self) -> Hypothesis:
        if self.status == "supported" and not self.evidence_for:
            raise ValueError("a supported hypothesis must cite at least one piece of evidence")
        return self


# ---------------------------------------------------------------- plans


class PlanStep(_Contract):
    step_id: EntityId
    action: Identifier
    args: dict[str, ArgValue] = Field(default_factory=dict)
    cites: list[EntityId] = Field(default_factory=list)
    """Hypothesis ids the step relies on, or a fast-path rule id."""
    expected_effect: str = Field(default="", max_length=300)
    idempotency_key: EntityId


class Plan(_Contract):
    """A fixed, validated sequence of typed steps.

    hash covers the incident, the source and every step (not the plan id), so an approval bound
    to a hash cannot be reused for a changed plan. Build one with Plan.create().
    """

    id: EntityId
    incident_id: EntityId
    source: Literal["fast_path", "default_response", "llm"]
    """fast_path: an exact known signature. default_response: no signature matched, so hold and escalate.
    It repairs nothing. llm: the planner (not built yet)."""
    steps: list[PlanStep] = Field(min_length=1)
    hash: Sha256Hex

    @staticmethod
    def compute_hash(incident_id: str, source: str, steps: list[PlanStep]) -> str:
        body = {"incident_id": incident_id, "source": source, "steps": steps}
        return sha256_hex(canonical_json(body))

    @classmethod
    def create(
        cls,
        *,
        id: str,
        incident_id: str,
        source: Literal["fast_path", "default_response", "llm"],
        steps: list[PlanStep],
    ) -> Plan:
        return cls(
            id=id,
            incident_id=incident_id,
            source=source,
            steps=steps,
            hash=cls.compute_hash(incident_id, source, steps),
        )

    @model_validator(mode="after")
    def _check_steps_and_hash(self) -> Plan:
        step_ids = [step.step_id for step in self.steps]
        if len(set(step_ids)) != len(step_ids):
            raise ValueError("step ids must be unique within a plan")
        if self.hash != self.compute_hash(self.incident_id, self.source, self.steps):
            raise ValueError("plan hash does not match the plan contents")
        return self


# ---------------------------------------------------------------- gate decisions and approvals


class Decision(_Contract):
    allowed: bool
    tier: Tier
    rule_ids: list[str] = Field(default_factory=list)
    reason: str = Field(default="", max_length=500)

    @model_validator(mode="after")
    def _denial_names_its_rule(self) -> Decision:
        if not self.allowed and not self.rule_ids:
            raise ValueError("a denial must name the rule that denied it")
        return self


class ApprovalRequest(_Contract):
    """A tier 3 approval. Binds the evidence, the exact action (via plan_hash), the approver, an
    expiry that fails closed, and a verification after the action runs. Consumed once."""

    id: EntityId
    plan_hash: Sha256Hex
    step_id: EntityId
    action: Identifier
    args: dict[str, ArgValue] = Field(default_factory=dict)
    evidence_event_ids: list[EntityId] = Field(default_factory=list)
    requested_at: AwareDatetime
    expires_at: AwareDatetime
    status: ApprovalStatus = "pending"
    decided_by: EntityId | None = None
    post_check_event_id: EntityId | None = None

    @model_validator(mode="after")
    def _check_times_and_decider(self) -> ApprovalRequest:
        if self.expires_at <= self.requested_at:
            raise ValueError("an approval must expire after it is requested")
        if self.status in ("approved", "denied", "consumed") and not self.decided_by:
            raise ValueError(f"a {self.status} approval must say who decided it")
        return self

    def effective_status(self, now: datetime) -> ApprovalStatus:
        """Expiry fails closed: an approval that has not been used by expires_at is expired."""
        if self.status in ("pending", "approved") and now >= self.expires_at:
            return "expired"
        return self.status

    def usable_for(self, plan_hash: str, now: datetime) -> bool:
        """True only for an approved, unexpired, unconsumed approval of exactly this plan."""
        return self.effective_status(now) == "approved" and self.plan_hash == plan_hash


# ---------------------------------------------------------------- trace


class TraceEventBody(_Contract):
    """Everything in a trace event except its hash."""

    id: EntityId
    run_id: EntityId
    incident_id: EntityId | None = None
    seq: int = Field(ge=0)
    ts: AwareDatetime
    actor: Identifier
    saw: str
    decided: str
    tool: Identifier | None = None
    args: dict[str, Any] | None = None
    result: dict[str, Any] | None = None
    outcome: Outcome
    rule_ids: list[str] = Field(default_factory=list)
    tokens: dict[str, int] = Field(default_factory=dict)
    latency_ms: int = Field(default=0, ge=0)
    prev_hash: Sha256Hex


class TraceEvent(TraceEventBody):
    """One step: what the agent saw, what it decided, which tool it called, what came back.

    hash = sha256(prev_hash + canonical_json(event without hash)). Build one with seal(); loading
    an event whose hash does not match its contents raises, so tampering is caught on read.
    """

    hash: Sha256Hex

    def compute_hash(self) -> str:
        body = self.model_dump(mode="python", exclude={"hash"})
        return sha256_hex(self.prev_hash + canonical_json(body))

    @classmethod
    def seal(cls, **fields: Any) -> TraceEvent:
        """Validate the fields, compute the hash from the validated values, return the event."""
        body = TraceEventBody(**fields)
        values = body.model_dump(mode="python")
        digest = sha256_hex(body.prev_hash + canonical_json(values))
        return cls(**values, hash=digest)

    @model_validator(mode="after")
    def _hash_matches(self) -> TraceEvent:
        if self.hash != self.compute_hash():
            raise ValueError("trace event hash does not match its contents")
        return self
