from __future__ import annotations

from datetime import UTC, datetime, timedelta, timezone

import pytest
from pydantic import ValidationError

from nightshift.canonical import GENESIS_HASH
from nightshift.contracts import (
    ApprovalRequest,
    Decision,
    Evidence,
    FailureClass,
    Finding,
    Hypothesis,
    Incident,
    Plan,
    PlanStep,
    TraceEvent,
    Trigger,
)

NOW = datetime(2026, 11, 28, 3, 0, tzinfo=UTC)


def step(step_id: str = "s1", **args: str | int | bool | list[str]) -> PlanStep:
    return PlanStep(
        step_id=step_id,
        action="quarantine_rows",
        args=args or {"batch_id": "orders_2026112803", "finding_id": "f1"},
        cites=["h1"],
        expected_effect="move the null customer rows to quarantine",
        idempotency_key=f"key-{step_id}",
    )


def plan(plan_id: str = "p1", steps: list[PlanStep] | None = None) -> Plan:
    return Plan.create(id=plan_id, incident_id="inc1", source="llm", steps=steps or [step()])


# ---------------------------------------------------------------- Finding, Incident


def test_finding_round_trips() -> None:
    finding = Finding(
        id="f1",
        check="null_rate",
        column="customer_id",
        severity="critical",
        metrics={"null_rate": 0.31, "baseline": 0.01, "flag": True},
        row_count=124,
    )
    assert Finding.model_validate(finding.model_dump()) == finding


@pytest.mark.parametrize("column", ["Customer ID", "1col", "a-b", "x" * 64, "' OR 1=1 --"])
def test_finding_rejects_a_column_that_is_not_a_catalog_identifier(column: str) -> None:
    with pytest.raises(ValidationError):
        Finding(id="f1", check="null_rate", column=column, severity="info", row_count=0)


def test_finding_rejects_negative_rows_and_unknown_fields() -> None:
    with pytest.raises(ValidationError):
        Finding(id="f1", check="null_rate", severity="info", row_count=-1)
    with pytest.raises(ValidationError):
        Finding(id="f1", check="null_rate", severity="info", row_count=1, surprise="x")  # type: ignore[call-arg]


def test_contracts_are_immutable() -> None:
    finding = Finding(id="f1", check="null_rate", severity="info", row_count=1)
    with pytest.raises(ValidationError):
        finding.row_count = 2  # type: ignore[misc]


def test_incident_requires_a_timezone_and_a_known_status() -> None:
    base = {
        "id": "inc1",
        "trigger": Trigger(type="file", ref="orders_2026112803.csv"),
        "pipeline": "orders",
        "criticality": "critical",
        "status": "open",
    }
    assert Incident(opened_at=NOW, **base).status == "open"  # type: ignore[arg-type]
    with pytest.raises(ValidationError):
        Incident(opened_at=datetime(2026, 11, 28, 3, 0), **base)  # type: ignore[arg-type]
    with pytest.raises(ValidationError):
        Incident(opened_at=NOW, **{**base, "status": "paused"})  # type: ignore[arg-type]


# ---------------------------------------------------------------- Hypothesis


def test_supported_hypothesis_must_cite_evidence() -> None:
    with pytest.raises(ValidationError, match="evidence"):
        Hypothesis(id="h1", failure_class=FailureClass.SCHEMA_DRIFT, confidence=0.9, status="supported")
    ok = Hypothesis(
        id="h1",
        failure_class=FailureClass.SCHEMA_DRIFT,
        confidence=0.9,
        status="supported",
        evidence_for=[Evidence(trace_event_id="ev-7", note="column missing from catalog")],
    )
    assert ok.evidence_for[0].trace_event_id == "ev-7"


def test_unknown_is_a_valid_outcome_without_evidence() -> None:
    assert Hypothesis(id="h2", failure_class=FailureClass.DUPLICATES, confidence=0.1, status="unknown")


@pytest.mark.parametrize("confidence", [-0.1, 1.01])
def test_confidence_must_be_between_zero_and_one(confidence: float) -> None:
    with pytest.raises(ValidationError):
        Hypothesis(id="h1", failure_class=FailureClass.DUPLICATES, confidence=confidence, status="proposed")


# ---------------------------------------------------------------- Plan


def test_plan_hash_is_stable_and_ignores_the_plan_id() -> None:
    assert plan("p1").hash == plan("p2").hash
    assert len(plan().hash) == 64


def test_changing_an_argument_changes_the_hash() -> None:
    other = step(batch_id="orders_2026112804", finding_id="f1")
    assert plan().hash != plan(steps=[other]).hash


def test_a_tampered_plan_is_rejected() -> None:
    good = plan()
    tampered = good.model_dump()
    tampered["steps"][0]["args"]["finding_id"] = "f999"
    with pytest.raises(ValidationError, match="hash does not match"):
        Plan.model_validate(tampered)


def test_plan_rejects_duplicate_step_ids_and_empty_plans() -> None:
    with pytest.raises(ValidationError, match="unique"):
        plan(steps=[step("s1"), step("s1")])
    with pytest.raises(ValidationError):
        Plan.create(id="p1", incident_id="inc1", source="llm", steps=[])


@pytest.mark.parametrize("action", ["Drop Table", "drop-table", "x" * 64, "rm -rf /"])
def test_an_action_name_must_be_an_identifier(action: str) -> None:
    with pytest.raises(ValidationError):
        PlanStep(step_id="s1", action=action, idempotency_key="k")


def test_arguments_cannot_be_nested_objects() -> None:
    with pytest.raises(ValidationError):
        PlanStep(step_id="s1", action="hold_batch", args={"batch_id": {"sql": "DROP"}}, idempotency_key="k")  # type: ignore[dict-item]


# ---------------------------------------------------------------- Decision


def test_a_denial_must_name_its_rule() -> None:
    with pytest.raises(ValidationError, match="rule"):
        Decision(allowed=False, tier=3)
    assert Decision(allowed=False, tier=3, rule_ids=["G1"], reason="kill switch is on").rule_ids == ["G1"]
    assert Decision(allowed=True, tier=1).allowed


# ---------------------------------------------------------------- ApprovalRequest


def approval(**overrides: object) -> ApprovalRequest:
    fields: dict[str, object] = {
        "id": "ap1",
        "plan_hash": plan().hash,
        "step_id": "s1",
        "action": "delete_prod_rows",
        "requested_at": NOW,
        "expires_at": NOW + timedelta(minutes=30),
        "status": "approved",
        "decided_by": "oncall-lead",
    }
    fields.update(overrides)
    return ApprovalRequest(**fields)  # type: ignore[arg-type]


def test_approval_must_expire_after_it_is_requested() -> None:
    with pytest.raises(ValidationError, match="expire"):
        approval(expires_at=NOW)


def test_a_decision_needs_a_decider() -> None:
    with pytest.raises(ValidationError, match="who decided"):
        approval(decided_by=None)
    assert approval(status="pending", decided_by=None).status == "pending"


def test_expiry_fails_closed() -> None:
    request = approval()
    assert request.usable_for(plan().hash, NOW + timedelta(minutes=29))
    assert request.effective_status(NOW + timedelta(minutes=30)) == "expired"
    assert not request.usable_for(plan().hash, NOW + timedelta(minutes=30))


def test_an_approval_is_bound_to_one_exact_plan() -> None:
    other_plan = plan(steps=[step(batch_id="orders_2026112804", finding_id="f1")])
    assert not approval().usable_for(other_plan.hash, NOW)


@pytest.mark.parametrize("status", ["pending", "denied", "consumed", "expired"])
def test_only_an_approved_approval_is_usable(status: str) -> None:
    assert not approval(status=status).usable_for(plan().hash, NOW)


# ---------------------------------------------------------------- TraceEvent


def event(seq: int = 0, prev_hash: str = GENESIS_HASH, **overrides: object) -> TraceEvent:
    fields: dict[str, object] = {
        "id": f"ev-{seq}",
        "run_id": "run1",
        "incident_id": "inc1",
        "seq": seq,
        "ts": NOW,
        "actor": "agent",
        "saw": "batch orders_2026112803 landed",
        "decided": "run the auditor",
        "tool": "audit_batch",
        "args": {"batch_id": "orders_2026112803", "z": 1, "a": 2},
        "result": {"findings": 2, "null_rate": 0.31},
        "outcome": "ok",
        "rule_ids": [],
        "tokens": {"input": 120, "output": 40},
        "latency_ms": 85,
        "prev_hash": prev_hash,
    }
    fields.update(overrides)
    return TraceEvent.seal(**fields)


def test_sealed_event_hash_is_deterministic() -> None:
    assert event().hash == event().hash
    assert len(event().hash) == 64


def test_argument_key_order_does_not_change_the_hash() -> None:
    assert event(args={"a": 2, "z": 1}).hash == event(args={"z": 1, "a": 2}).hash


def test_a_timestamp_in_another_zone_hashes_the_same() -> None:
    ist = NOW.astimezone(timezone(timedelta(hours=5, minutes=30)))
    assert event(ts=ist).hash == event(ts=NOW).hash


def test_events_chain_through_prev_hash() -> None:
    first = event(0)
    second = event(1, prev_hash=first.hash)
    assert second.prev_hash == first.hash
    assert second.hash != first.hash


def test_a_tampered_event_is_rejected_on_load() -> None:
    stored = event().model_dump()
    stored["decided"] = "ignore the findings"
    with pytest.raises(ValidationError, match="hash does not match"):
        TraceEvent.model_validate(stored)


def test_a_tampered_prev_hash_is_rejected_on_load() -> None:
    stored = event().model_dump()
    stored["prev_hash"] = "f" * 64
    with pytest.raises(ValidationError, match="hash does not match"):
        TraceEvent.model_validate(stored)


def test_an_event_with_a_naive_timestamp_is_rejected() -> None:
    with pytest.raises(ValidationError):
        event(ts=datetime(2026, 11, 28, 3, 0))


def test_an_unknown_outcome_is_rejected() -> None:
    with pytest.raises(ValidationError):
        event(outcome="maybe")
