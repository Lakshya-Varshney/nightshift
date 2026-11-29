"""A recorded gate decision can be replayed: evaluate(step, rebuilt slice) must equal evaluate(step, the full state)."""

from __future__ import annotations

import json
from typing import Any

from hypothesis import HealthCheck, given, settings
from hypothesis import strategies as st

from nightshift.agent.actions import REGISTRY
from nightshift.agent.policy import PolicyState, evaluate, state_from_slice, state_slice
from nightshift.contracts import PlanStep
from test_gate_v2 import CLAIM, _args, _states


@settings(max_examples=800, deadline=None, suppress_health_check=[HealthCheck.too_slow])
@given(
    action=st.one_of(st.sampled_from(sorted(REGISTRY)), st.text(max_size=8)),
    args=_args(),
    cites=st.lists(st.sampled_from(["h1", "h2", "fp:duplicate_keys", "fp:owner_notice", CLAIM, "junk"]), max_size=3),
    state=_states(),
    key=st.sampled_from(["idem_a", "idem_b"]),
)
def test_the_recorded_slice_decides_exactly_like_the_full_state(
    action: str, args: dict[str, Any], cites: list[str], state: PolicyState, key: str
) -> None:
    step = PlanStep.model_construct(
        step_id="s1", action=action, args=args, cites=cites, expected_effect="", idempotency_key=key
    )
    recorded = json.loads(json.dumps(state_slice(step, state)))  # through JSON, as the trace stores it
    rebuilt = state_from_slice(recorded)
    assert evaluate(step, rebuilt) == evaluate(step, state)
