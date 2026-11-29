"""The hypothesis ledger: what the diagnoser's final answer must look like, and how it becomes evidence the gate trusts.

The model writes a LedgerOut. It cites evidence by LOCAL references (t1, t2, ...), one per tool result of this
diagnosis, never by trace event ids: event ids carry the run id and change every run, which would make every model
request unique and mock mode never hit. After validation, code maps each reference to the real trace event id of that
tool result. A reference that does not exist maps to nothing; a hypothesis that claims `supported` without at least
one real piece of evidence is demoted to `proposed` before it ever reaches the gate. The gate then checks the same
evidence again against the incident's set of real tool-result events (rule 4).
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Annotated, Any, Literal

from pydantic import BaseModel, ConfigDict, Field, StringConstraints, ValidationError

from nightshift.contracts import Evidence, FailureClass, Hypothesis

Ref = Annotated[str, StringConstraints(pattern=r"^t[0-9]{1,2}$")]
HypothesisId = Annotated[str, StringConstraints(pattern=r"^h[0-9]{1,2}$")]
Param = float | int | bool | Annotated[str, StringConstraints(pattern=r"^[A-Za-z0-9_.:\-]{1,60}$")] | None
_NAME = re.compile(r"^[a-z_][a-z0-9_]{0,40}$")


class EvidenceOut(BaseModel):
    model_config = ConfigDict(extra="ignore")
    ref: Ref
    note: str = Field(default="", max_length=200)


class HypothesisOut(BaseModel):
    model_config = ConfigDict(extra="ignore")
    id: HypothesisId
    failure_class: FailureClass
    params: dict[str, Param] = Field(default_factory=dict)
    evidence_for: list[EvidenceOut] = Field(default_factory=list)
    evidence_against: list[EvidenceOut] = Field(default_factory=list)
    confidence: float = Field(ge=0.0, le=1.0)
    status: Literal["proposed", "supported", "rejected", "unknown"]


class ConflictOut(BaseModel):
    model_config = ConfigDict(extra="ignore")
    between: list[str] = Field(min_length=2, max_length=6)
    target: str | None = None


class LedgerOut(BaseModel):
    model_config = ConfigDict(extra="ignore")
    hypotheses: list[HypothesisOut] = Field(max_length=5)
    conflicts: list[ConflictOut] = Field(default_factory=list)
    unknown: bool = False


@dataclass(frozen=True)
class Conflict:
    between: tuple[str, ...]
    target: str | None
    source: Literal["model", "code"]


@dataclass
class Diagnosis:
    hypotheses: list[Hypothesis] = field(default_factory=list)
    conflicts: list[Conflict] = field(default_factory=list)
    unknown: bool = False
    tool_events: frozenset[str] = frozenset()
    demoted: list[str] = field(default_factory=list)
    dropped_refs: int = 0

    @property
    def supported(self) -> list[Hypothesis]:
        return [h for h in self.hypotheses if h.status == "supported" and h.confidence >= 0.7]


def describe_error(error: ValidationError | ValueError) -> str:
    """A short, value-free summary of why the model's output was invalid, safe to feed back to it."""
    if isinstance(error, ValidationError):
        places = sorted({".".join(str(p) for p in e["loc"]) or "(root)" for e in error.errors()})
        return f"{error.error_count()} problem(s) at: {', '.join(places[:8])}"
    return str(error)[:200]


def parse_ledger(text: str) -> LedgerOut:
    return LedgerOut.model_validate_json(text)


def build_diagnosis(out: LedgerOut, refs: dict[str, str], code_conflicts: list[dict[str, Any]]) -> Diagnosis:
    """Map local references to real trace event ids, demote what has no evidence, and add the conflicts code found."""
    diagnosis = Diagnosis(tool_events=frozenset(refs.values()))
    if len({h.id for h in out.hypotheses}) != len(out.hypotheses):
        raise ValueError("hypothesis ids must be unique")
    for item in out.hypotheses:
        real_for = [Evidence(trace_event_id=refs[e.ref], note=e.note) for e in item.evidence_for if e.ref in refs]
        real_against = [
            Evidence(trace_event_id=refs[e.ref], note=e.note) for e in item.evidence_against if e.ref in refs
        ]
        diagnosis.dropped_refs += (len(item.evidence_for) - len(real_for)) + (
            len(item.evidence_against) - len(real_against)
        )
        status = item.status
        if status == "supported" and not real_for:
            status = "proposed"  # a confidence number alone never counts
            diagnosis.demoted.append(item.id)
        params = {k: v for k, v in item.params.items() if v is not None and _NAME.match(k)}
        diagnosis.hypotheses.append(
            Hypothesis(
                id=item.id,
                failure_class=item.failure_class,
                params=params,
                evidence_for=real_for,
                evidence_against=real_against,
                confidence=item.confidence,
                status=status,
            )
        )
    for item in out.conflicts:
        diagnosis.conflicts.append(Conflict(tuple(item.between), item.target, "model"))
    for item in code_conflicts:
        diagnosis.conflicts.append(Conflict(tuple(item["between"]), item.get("target"), "code"))
    diagnosis.unknown = out.unknown or not diagnosis.supported
    return diagnosis


def validate_competing(out: LedgerOut) -> str | None:
    """A diagnosis weighs at least two explanations unless it honestly says it does not know."""
    if out.unknown:
        return None
    if len(out.hypotheses) < 2:
        return "give at least two competing hypotheses, or set unknown to true"
    return None
