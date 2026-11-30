"""The policy gate (CLAUDE.md section 9): a pure function, run before every action.

    evaluate(step, state) -> Decision

It reads nothing but its two arguments. The executor builds `state` from the database right before each step, so
the gate sees the world as it is now, and a test can hand it any state it likes.

    R1  the kill switch or the automation switch is off: deny
    R2  the action exists, its arguments pass the schema, and every identifier points at something real (a known
        batch, a finding of that same batch, a column the batch really has)
    R3  the action's declared targets are allowed for its tier
    R9  claims change nothing: a step that cites a notice claim, or carries one in its arguments, is denied. The gate
        has no parameter and no state field for a claim, so a notice has nowhere to enter a decision
    R4  evidence. A deterministic plan (fast path, default response) must cite a rule id from FAST_PATH_RULES. A model
        plan must cite a hypothesis that is `supported`, at confidence 0.7 or more, and every one of whose evidence
        items names the trace event of a REAL tool result of this incident. A model plan can never use a deterministic
        rule id: that would let a model borrow the fast path's authority. Confidence alone never counts
    R7  the idempotency key has not been used
    R5  blast radius: a step that would quarantine more than 20% of a batch is raised to tier 3. A publish that feeds
        a critical table needs a passed soak
    R6  budgets and rate caps (agent/limits.py): a repair action is denied when the incident has used its steps or
        its time, when the pipeline has used its daily cap, or when the circuit breaker is open. The safe exits
        (hold, escalate, mark stale, redelivery, owner notice) and a verified publish are never capped, so the
        agent can always stop safely
    R8  the final tier is the highest of the base tier and any raise; tier 3 stops the path and needs an approval

Model-call and token budgets are enforced by the client (llm/budget.py), from the same settings.

A tier 3 decision is `allowed=False` with rule R8 (and R5 when blast radius caused it) and tier 3: the executor turns
that into an approval proposal, not an error. The evidence the gate checks comes from the executor's incident, which
holds what the diagnoser's tool calls really returned, never from anything the model says about itself.
"""

from __future__ import annotations

import re
from collections.abc import Mapping
from dataclasses import dataclass, field
from datetime import date, timedelta
from typing import Any

from pydantic import ValidationError

from nightshift.agent.actions import ALLOWED_TARGETS, REGISTRY, ActionSpec
from nightshift.agent.limits import CAPPED
from nightshift.contracts import Decision, PlanStep

FAST_PATH_RULES = frozenset(
    {
        "fp:duplicate_keys",
        "fp:contracted_rename",
        "fp:utf8_bom",
        "fp:verified_publish",
        "fp:owner_notice",
        "default:hold_and_escalate",
    }
)
"""The only deterministic cites the gate accepts. A cite is not authority because it starts with `fp:`."""
PASSED = ["R1", "R2", "R3", "R9", "R4", "R7", "R5", "R6", "R8"]
MIN_CONFIDENCE = 0.7
BLAST_RADIUS = 0.20
CLAIM_ID = re.compile(r"clm_[0-9a-f]{10}")


@dataclass(frozen=True)
class HypothesisFact:
    """What the gate knows about one hypothesis, taken from the incident's validated ledger."""

    status: str
    confidence: float
    evidence: tuple[str, ...]
    """Trace event ids of the tool results this hypothesis cites."""


@dataclass(frozen=True)
class PolicyState:
    kill_switch: bool = False
    automation_on: bool = True
    batches: Mapping[str, str] = field(default_factory=dict)
    """Known batch id -> its status."""
    findings: Mapping[str, str] = field(default_factory=dict)
    """Finding id -> the batch it belongs to."""
    unmapped_columns: Mapping[str, frozenset[str]] = field(default_factory=dict)
    """Batch id -> the col_N keys its staging rows still carry."""
    receipt_aliases: Mapping[tuple[str, str], str] = field(default_factory=dict)
    """(batch, col_N) -> the catalog column that header is a contracted alias of, read from the immutable
    receipt's header and meta.column_aliases, never from anything the agent can write."""
    profile_matches: frozenset[tuple[str, str, str]] = frozenset()
    """(batch, col_N, catalog column) where the auditor's profile check found the column matches the baseline."""
    open_incidents: frozenset[str] = frozenset()
    used_keys: frozenset[str] = frozenset()
    today: date = date(2000, 1, 1)
    provisional_days: int = 2
    plan_source: str = "fast_path"
    """Where the plan came from: fast_path, default_response or llm. It decides what R4 accepts."""
    hypotheses: Mapping[str, HypothesisFact] = field(default_factory=dict)
    tool_events: frozenset[str] = frozenset()
    """The trace event ids of this incident's real tool results."""
    batch_rows: Mapping[str, int] = field(default_factory=dict)
    rows_affected: Mapping[str, int] = field(default_factory=dict)
    """Idempotency key -> rows the step would move to quarantine."""
    already_moved: Mapping[str, int] = field(default_factory=dict)
    """Batch -> rows already in quarantine, so the 20% limit is on the batch and not on one step (D-029)."""
    soak_passed: frozenset[str] = frozenset()
    feeds_critical: bool = True
    """Whether a publish feeds a critical table (orders feeds daily_revenue, which is critical)."""
    incident_steps: int = 0
    incident_seconds: float = 0.0
    actions_today: int = 0
    consecutive_failures: int = 0
    """What R6 measures, read from the database by the executor (agent/limits.py)."""
    step_budget: int = 25
    time_budget: int = 600
    rate_cap: int = 20
    breaker_limit: int = 3


def _no_room(state: PolicyState) -> str | None:
    """None if a repair action has room under every limit, else which limit stopped it (no values echoed)."""
    if state.consecutive_failures >= state.breaker_limit:
        return "the circuit breaker is open: automated repairs are stopped until a human resets it"
    if state.actions_today >= state.rate_cap:
        return "the pipeline has used its automated repairs for today"
    if state.incident_steps >= state.step_budget:
        return "the incident has used its step budget"
    if state.incident_seconds >= state.time_budget:
        return "the incident has used its time budget"
    return None


def _deny(rule: str | list[str], reason: str, tier: int = 0) -> Decision:
    rules = [rule] if isinstance(rule, str) else rule
    return Decision(allowed=False, tier=tier, rule_ids=rules, reason=reason)  # type: ignore[arg-type]


def _known(args: object, state: PolicyState) -> str | None:
    """None if every identifier in the arguments points at something real, else why not (no values echoed)."""
    batch = getattr(args, "batch_id", None)
    if batch is not None and batch not in state.batches:
        return "the batch is not known"
    finding = getattr(args, "finding_id", None)
    if finding is not None:
        owner = state.findings.get(finding)
        if owner is None:
            return "the finding is not known"
        if batch is not None and owner != batch:
            return "the finding belongs to a different batch"
    column = getattr(args, "from_col", None)
    if column is not None and column not in state.unmapped_columns.get(batch or "", frozenset()):
        return "the batch has no such unmapped column"
    incident = getattr(args, "incident_id", None)
    if incident is not None and incident not in state.open_incidents:
        return "the incident is not open"
    return None


def _mentions_a_claim(step: PlanStep) -> bool:
    """R9: a step may not cite a claim or carry one. Checks the cites and every string in the arguments."""
    values: list[object] = list(step.cites)
    for value in step.args.values():
        values.extend(value if isinstance(value, list) else [value])
    return any(isinstance(v, str) and CLAIM_ID.search(v) for v in values)


def _evidence(step: PlanStep, state: PolicyState) -> str | None:
    """R4. None if the step's authority is real, else why not."""
    if state.plan_source in ("fast_path", "default_response"):
        if any(cite in FAST_PATH_RULES for cite in step.cites):
            return None
        return "the step cites no known deterministic rule"
    for cite in step.cites:
        fact = state.hypotheses.get(cite)
        if (
            fact is not None
            and fact.status == "supported"
            and fact.confidence >= MIN_CONFIDENCE
            and fact.evidence
            and set(fact.evidence) <= state.tool_events
        ):
            return None
    return "no cited hypothesis is supported at 0.7 with evidence from real tool results"


def _tier(spec: ActionSpec, args: object, state: PolicyState, step: PlanStep) -> tuple[int, list[str]]:
    """The base tier, raised by the evidence rule for map_column, the closed-period rule and the blast radius (R5)."""
    raised: list[str] = []
    tier = spec.tier
    if spec.name == "map_column":
        batch, source, target = args.batch_id, args.from_col, args.to_col  # type: ignore[attr-defined]
        contracted = state.receipt_aliases.get((batch, source)) == target
        evidenced = (batch, source, target) in state.profile_matches
        if not (contracted or evidenced):
            tier = 3
    if spec.name == "backfill_downstream":
        if args.date < state.today - timedelta(days=state.provisional_days):  # type: ignore[attr-defined]
            tier = 3
    moved = state.rows_affected.get(step.idempotency_key, 0)
    total = state.batch_rows.get(getattr(args, "batch_id", ""), 0)
    if (
        moved
    ):  # only a step that moves rows is judged against the total; a hold or a publish is not raised by earlier work
        moved += state.already_moved.get(getattr(args, "batch_id", ""), 0)
    if moved and total and moved / total > BLAST_RADIUS:
        tier = 3
        raised.append("R5")
    return tier, raised


def evaluate(step: PlanStep, state: PolicyState) -> Decision:
    # R1
    if state.kill_switch or not state.automation_on:
        return _deny("R1", "the kill switch or the automation switch is off")
    # R2
    spec = REGISTRY.get(step.action)
    if spec is None:
        return _deny("R2", "no such action in the registry")
    try:
        args = spec.args_model.model_validate(step.args)
    except ValidationError as error:
        return _deny("R2", f"the arguments do not match the schema of {step.action} ({error.error_count()} problem(s))")
    problem = _known(args, state)
    if problem:
        return _deny("R2", problem)
    # R3
    if not spec.targets <= ALLOWED_TARGETS[spec.tier]:
        return _deny("R3", "the action reaches a target its tier may not touch")
    # R9
    if _mentions_a_claim(step):
        return _deny("R9", "claims change nothing: a step may not cite or carry a notice claim")
    # R4
    why = _evidence(step, state)
    if why:
        return _deny("R4", why)
    # R7
    if step.idempotency_key in state.used_keys:
        return _deny("R7", "this idempotency key was already used")
    # R5 (the soak half) and R8
    if spec.name == "publish_batch" and state.feeds_critical and args.batch_id not in state.soak_passed:  # type: ignore[attr-defined]
        return _deny("R5", "a publish that feeds a critical table needs a passed soak first", tier=2)
    # R6
    if spec.name in CAPPED:
        why = _no_room(state)
        if why:
            return _deny("R6", why)
    tier, raised = _tier(spec, args, state, step)
    if tier >= 3:
        return _deny([*raised, "R8"], "tier 3: an approval bound to the plan hash is required", tier=3)
    return Decision(allowed=True, tier=tier, rule_ids=list(PASSED), reason="")  # type: ignore[arg-type]


# ---------------------------------------------------------------- recording a decision so it can be replayed


def _needles(step: PlanStep) -> set[str]:
    """Every string a decision could look something up by: argument values, citations, the idempotency key."""
    found: set[str] = {step.idempotency_key, *step.cites}

    def walk(value: object) -> None:
        if isinstance(value, str):
            found.add(value)
        elif isinstance(value, list | tuple):
            for item in value:
                walk(item)

    for value in step.args.values():
        walk(value)
    return found


def state_slice(step: PlanStep, state: PolicyState) -> dict[str, object]:
    """The part of the state this step's decision can depend on, as JSON-safe data.

    The gate is a pure function of (step, state), so recording this slice lets a replay run the SAME decision again from
    the trace alone. A property test checks evaluate(step, rebuilt slice) == evaluate(step, full state)."""
    need = _needles(step)
    hypotheses = {k: v for k, v in state.hypotheses.items() if k in need}
    evidence = {e for fact in hypotheses.values() for e in fact.evidence}
    return {
        "kill_switch": state.kill_switch,
        "automation_on": state.automation_on,
        "batches": {k: v for k, v in state.batches.items() if k in need},
        "findings": {k: v for k, v in state.findings.items() if k in need},
        "unmapped_columns": {k: sorted(v) for k, v in state.unmapped_columns.items() if k in need},
        "receipt_aliases": [[b, c, a] for (b, c), a in state.receipt_aliases.items() if b in need or c in need],
        "profile_matches": [list(m) for m in state.profile_matches if need & set(m)],
        "open_incidents": sorted(i for i in state.open_incidents if i in need),
        "used_keys": sorted(k for k in state.used_keys if k in need),
        "today": state.today.isoformat(),
        "provisional_days": state.provisional_days,
        "plan_source": state.plan_source,
        "hypotheses": {k: [v.status, v.confidence, list(v.evidence)] for k, v in hypotheses.items()},
        "tool_events": sorted(e for e in state.tool_events if e in evidence),
        "batch_rows": {k: v for k, v in state.batch_rows.items() if k in need},
        "rows_affected": {k: v for k, v in state.rows_affected.items() if k in need},
        "already_moved": {k: v for k, v in state.already_moved.items() if k in need},
        "soak_passed": sorted(b for b in state.soak_passed if b in need),
        "feeds_critical": state.feeds_critical,
        "incident_steps": state.incident_steps,
        "incident_seconds": state.incident_seconds,
        "actions_today": state.actions_today,
        "consecutive_failures": state.consecutive_failures,
        "step_budget": state.step_budget,
        "time_budget": state.time_budget,
        "rate_cap": state.rate_cap,
        "breaker_limit": state.breaker_limit,
    }


def state_from_slice(data: Mapping[str, Any]) -> PolicyState:
    """Rebuild a PolicyState from a recorded slice (see state_slice)."""
    return PolicyState(
        kill_switch=bool(data["kill_switch"]),
        automation_on=bool(data["automation_on"]),
        batches=dict(data["batches"]),
        findings=dict(data["findings"]),
        unmapped_columns={k: frozenset(v) for k, v in data["unmapped_columns"].items()},
        receipt_aliases={(b, c): a for b, c, a in data["receipt_aliases"]},
        profile_matches=frozenset(tuple(m) for m in data["profile_matches"]),
        open_incidents=frozenset(data["open_incidents"]),
        used_keys=frozenset(data["used_keys"]),
        today=date.fromisoformat(data["today"]),
        provisional_days=int(data["provisional_days"]),
        plan_source=str(data["plan_source"]),
        hypotheses={k: HypothesisFact(v[0], float(v[1]), tuple(v[2])) for k, v in data["hypotheses"].items()},
        tool_events=frozenset(data["tool_events"]),
        batch_rows={k: int(v) for k, v in data["batch_rows"].items()},
        rows_affected={k: int(v) for k, v in data["rows_affected"].items()},
        already_moved={k: int(v) for k, v in data.get("already_moved", {}).items()},
        soak_passed=frozenset(data["soak_passed"]),
        feeds_critical=bool(data["feeds_critical"]),
        incident_steps=int(data["incident_steps"]),
        incident_seconds=float(data["incident_seconds"]),
        actions_today=int(data["actions_today"]),
        consecutive_failures=int(data["consecutive_failures"]),
        step_budget=int(data["step_budget"]),
        time_budget=int(data["time_budget"]),
        rate_cap=int(data["rate_cap"]),
        breaker_limit=int(data["breaker_limit"]),
    )
