"""The planner (CLAUDE.md section 10): turns a supported diagnosis into a Plan whose steps cite hypothesis ids.

It sees what the gate will let it rely on and nothing else: the validated hypotheses (classes, tokens, confidences,
never the notes), the auditor's findings as numbers and ids, the unmapped column names (col_N), and the registry of
typed actions. It never sees a notice, a cell or a header. It writes no SQL and no free text: every argument is a
batch id, a finding id, a catalog identifier or a closed enum, and code (not the model) fills in each step's idempotency
key and its expected effect.

The plan is fixed before anything runs (plan-then-execute). It is validated here (known actions, arguments valid for
their model, only this incident's batch, citations limited to supported hypotheses), retried once with a short,
value-free description of what was wrong, and otherwise the incident escalates. The gate then checks every step again.
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass
from typing import Annotated, Any

from pydantic import BaseModel, ConfigDict, Field, StringConstraints, ValidationError

from nightshift.agent.actions import REGISTRY, idempotency_key
from nightshift.agent.diag_tools import safe
from nightshift.agent.ledger import Diagnosis, describe_error
from nightshift.contracts import Finding, Plan, PlanStep
from nightshift.llm.budget import IncidentBudget, LlmError
from nightshift.llm.client import Call, LlmClient

MAX_STEPS = 6
NEVER_PLANNED = frozenset({"publish_batch"})
"""Actions a model-written plan may not contain even though the prompt names them: the verifier publishes after a repair,
never the plan (D-029). Kept apart from LOOP_ONLY so the prompt text, and every recorded request, stays the same."""
LOOP_ONLY = frozenset({"notify_owner"})
"""Actions the loop runs itself after a verified publish. The model is never told about them and may not plan them."""
Cite = Annotated[str, StringConstraints(pattern=r"^h[0-9]{1,2}$")]
_FENCE = re.compile(r"^\s*```(?:json)?\s*|\s*```\s*$")


class StepOut(BaseModel):
    model_config = ConfigDict(extra="ignore")
    action: str
    args: dict[str, Any] = Field(default_factory=dict)
    cites: list[Cite] = Field(min_length=1, max_length=3)


class PlanOut(BaseModel):
    model_config = ConfigDict(extra="ignore")
    steps: list[StepOut] = Field(min_length=1, max_length=MAX_STEPS)


@dataclass
class PlanResult:
    plan: Plan | None
    reason: str | None
    calls: int


def _registry_text() -> str:
    lines = []
    for name, spec in sorted(REGISTRY.items()):
        if name in LOOP_ONLY:
            continue
        fields = ", ".join(f"{n}:{_type(f.annotation)}" for n, f in spec.args_model.model_fields.items())
        lines.append(f"- {name} (tier {spec.tier}): {spec.summary} args: {{{fields}}}")
    return "\n".join(lines)


def _type(annotation: Any) -> str:
    text = str(annotation).replace("typing.", "")
    return (
        "id" if "Annotated" in text or "StringConstraints" in text else text.replace("<class '", "").replace("'>", "")
    )


SYSTEM = (
    "You are the planner for an on-call agent that protects a data pipeline. You turn ONE supported diagnosis into a short "
    "plan of typed actions. You never see raw data or notices.\n"
    "Rules:\n"
    "- Use only these actions, each with exactly its arguments. Arguments are ids and enums, never sentences:\n"
    f"{_registry_text()}\n"
    "- Every step cites the supported hypothesis id (for example h1) that justifies it.\n"
    "- Repair only what the hypothesis supports, as little as possible. To fix and publish, give the repair steps and "
    "nothing else: a verifier then publishes. To give up safely, give hold_batch then escalate.\n"
    "- There is no action that changes units, scale, currency, timezone, values or raw files. If the diagnosis needs one, "
    "hold_batch then escalate.\n"
    "- batch_id is always the incident batch and incident_id is always the incident id given in the input. finding_id "
    "values come from the findings list.\n"
    "- Never include publish_batch: after a repair the verifier checks the batch and publishes it by itself.\n"
    "- If the evidence shows a problem none of the listed actions repairs (values, units, time, a swapped or unknown "
    "column), do not guess a repair: hold_batch, then escalate.\n"
    'Reply with ONE JSON object only: {"steps": [{"action": <name>, "args": {...}, "cites": ["h1"]}]}. At most 6 steps.'
)


# Findings that name rows which fail a check. Such rows are repaired by moving them to quarantine; how many there are is the
# gate's business (more than 20% of a batch becomes an approval request), not a reason for the planner to give up.
_ROW_REPAIR = {"null_rate_spike": "quarantine_rows", "unknown_reference": "quarantine_rows"}


def _finding(f: Finding) -> dict[str, Any]:
    item: dict[str, Any] = {
        "finding_id": f.id, "check": f.check, "column": f.column, "rows": f.row_count, "metrics": f.metrics,
    }  # fmt: skip
    if f.check in _ROW_REPAIR:
        item["repair"] = _ROW_REPAIR[f.check]
        item["repair_note"] = (
            "propose this repair even if it moves many rows; the gate decides whether a human must approve"
        )
    return item


def _input(incident_id: str, batch_id: str, findings: list[Finding], unmapped: list[str], diagnosis: Diagnosis) -> str:
    body = {
        "incident_id": incident_id,
        "batch_id": batch_id,
        "supported": [
            {"id": h.id, "failure_class": h.failure_class.value, "params": h.params, "confidence": h.confidence}
            for h in diagnosis.supported
        ],
        "rejected_or_open": [
            {"id": h.id, "failure_class": h.failure_class.value, "status": h.status}
            for h in diagnosis.hypotheses
            if h not in diagnosis.supported
        ],  # fmt: skip
        "findings": [_finding(f) for f in findings],
        "unmapped_columns": unmapped,
    }
    return json.dumps(safe(body), sort_keys=True, separators=(",", ":"))


def _close_step(incident_id: str, number: int, cites: list[str]) -> PlanStep:
    args = {"incident_id": incident_id, "reason": "the planner held the batch; a human must decide"}
    step_id = f"s{number}"
    return PlanStep(
        step_id=step_id,
        action="escalate",
        args=args,
        cites=list(cites),
        expected_effect=REGISTRY["escalate"].summary[:300],
        idempotency_key=idempotency_key(incident_id, step_id, "escalate", args),
    )


def validate_plan(out: PlanOut, *, incident_id: str, batch_id: str, diagnosis: Diagnosis) -> Plan:
    """Raise ValueError (with a value-free message) unless every step is a valid typed action on this batch."""
    allowed = {h.id for h in diagnosis.supported}
    steps: list[PlanStep] = []
    for number, item in enumerate(out.steps, start=1):
        spec = REGISTRY.get(item.action)
        if spec is None or item.action in LOOP_ONLY or item.action in NEVER_PLANNED:
            raise ValueError(f"step {number}: unknown action")
        try:
            args = spec.args_model.model_validate(item.args).model_dump()
        except ValidationError as error:
            raise ValueError(f"step {number}: {describe_error(error)}") from error
        if "batch_id" in args and args["batch_id"] != batch_id:
            raise ValueError(f"step {number}: batch_id must be the incident batch")
        if "incident_id" in args and args["incident_id"] != incident_id:
            raise ValueError(f"step {number}: incident_id must be this incident")
        if not set(item.cites) <= allowed:
            raise ValueError(f"step {number}: cites must be supported hypotheses")
        step_id = f"s{number}"
        steps.append(
            PlanStep(
                step_id=step_id,
                action=item.action,
                args=args,
                cites=list(item.cites),
                expected_effect=spec.summary[:300],
                idempotency_key=idempotency_key(incident_id, step_id, item.action, args),
            )
        )
    if "escalate" in [s.action for s in steps[:-1]]:
        raise ValueError("escalate must be the last step")
    if any(s.action == "hold_batch" for s in steps) and steps[-1].action != "escalate":
        steps.append(_close_step(incident_id, len(steps) + 1, steps[-1].cites))  # a held batch always reaches a human
    return Plan.create(id=f"plan_{incident_id}_llm", incident_id=incident_id, source="llm", steps=steps)


async def plan_repair(
    llm: LlmClient,
    *,
    incident_id: str,
    batch_id: str,
    findings: list[Finding],
    unmapped: list[str],
    diagnosis: Diagnosis,
    budget: IncidentBudget,
) -> PlanResult:
    messages: list[dict[str, Any]] = [
        {"role": "system", "content": SYSTEM},
        {"role": "user", "content": _input(incident_id, batch_id, findings, unmapped, diagnosis)},
    ]
    calls = 0
    for attempt in (1, 2):
        call = Call(
            role="planner", purpose=f"plan_attempt_{attempt}", messages=messages, json_mode=True, max_tokens=700
        )
        try:
            done = await llm.complete(call, incident_id=incident_id, budget=budget)
        except LlmError as error:
            return PlanResult(None, error.code, calls)
        calls += 1
        try:
            out = PlanOut.model_validate_json(_FENCE.sub("", done.content.strip()))
            return PlanResult(
                validate_plan(out, incident_id=incident_id, batch_id=batch_id, diagnosis=diagnosis), None, calls
            )
        except (ValidationError, ValueError) as error:
            if attempt == 2:
                return PlanResult(None, "invalid_plan", calls)
            messages = [
                *messages,
                {"role": "assistant", "content": done.content[:800]},
                {
                    "role": "user",
                    "content": f"That plan was invalid ({describe_error(error)}). Reply again with only the JSON object.",
                },
            ]
    return PlanResult(None, "invalid_plan", calls)
