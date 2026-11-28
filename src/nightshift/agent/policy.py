"""The policy gate (CLAUDE.md section 9): a pure function, run before every action.

    evaluate(step, state) -> Decision

It reads nothing but its two arguments. The executor builds `state` from the database right before
each step, so the gate sees the world as it is now, and a test can hand it any state it likes.

Rules working in this version:

    R1  the kill switch or the automation switch is off: deny
    R2  the action exists, its arguments pass the schema, and every identifier points at something
        real (a known batch, a finding of that same batch, a column the batch really has)
    R3  the action's declared targets are allowed for its tier
    R4  (fast-path half only) the step cites a deterministic rule id. A hypothesis with tool-result
        evidence at confidence 0.7 arrives with the planner; until then a step that cites neither is denied
    R7  the idempotency key has not been used
    R8  the final tier is the highest of the base tier and any raise; tier 3 stops the path and needs an approval

Not yet: R5 (blast radius) and R6 (budgets and rate caps) arrive with the planner and the budgets.
R9 holds by construction: the gate takes no notice text, claim or model output, only a step and a state.

Every decision names its rule ids. An allowed decision lists the rules it passed; a denial lists the
rule that denied it. A tier 3 decision is `allowed=False` with rule R8 and tier 3: the executor turns
that into an approval proposal, not an error.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field
from datetime import date, timedelta

from pydantic import ValidationError

from nightshift.agent.actions import ALLOWED_TARGETS, REGISTRY, ActionSpec
from nightshift.contracts import Decision, PlanStep

FAST_PATH_RULE_PREFIXES = ("fp:", "default:")
PASSED = ["R1", "R2", "R3", "R4", "R7", "R8"]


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


def _deny(rule: str, reason: str, tier: int = 0) -> Decision:
    return Decision(allowed=False, tier=tier, rule_ids=[rule], reason=reason)  # type: ignore[arg-type]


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


def _tier(spec: ActionSpec, args: object, state: PolicyState) -> int:
    """The base tier, which the evidence rule for map_column and the closed-period rule can raise."""
    if spec.name == "map_column":
        batch, source, target = args.batch_id, args.from_col, args.to_col  # type: ignore[attr-defined]
        contracted = state.receipt_aliases.get((batch, source)) == target
        evidenced = (batch, source, target) in state.profile_matches
        return spec.tier if contracted or evidenced else 3
    if spec.name == "backfill_downstream":
        closed = args.date < state.today - timedelta(days=state.provisional_days)  # type: ignore[attr-defined]
        return 3 if closed else spec.tier
    return spec.tier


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
    # R4, the fast-path half
    if not any(cite.startswith(FAST_PATH_RULE_PREFIXES) for cite in step.cites):
        return _deny("R4", "the step cites no deterministic rule, and hypothesis evidence is not supported yet")
    # R7
    if step.idempotency_key in state.used_keys:
        return _deny("R7", "this idempotency key was already used")
    # R8
    tier = _tier(spec, args, state)
    if tier >= 3:
        return _deny("R8", "tier 3: an approval bound to the plan hash is required", tier=3)
    return Decision(allowed=True, tier=tier, rule_ids=list(PASSED), reason="")  # type: ignore[arg-type]
