"""Budgets, rate caps and the circuit breaker (gate rule R6, agent/limits.py)."""

from __future__ import annotations

import dataclasses
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Any

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st

from conftest import prod_fingerprint
from helpers import Connect
from nightshift.agent.limits import BREAKER_FLAG, CAPPED, Limits, consecutive_failures, load_usage
from nightshift.agent.policy import PASSED, evaluate
from nightshift.cli import main
from nightshift.contracts import PlanStep
from test_end_to_end import Rig, rig  # noqa: F401  (the fixture)
from test_policy import BATCH, FINDING, step, world

# a representative capped action that passes every other rule in the test world
REPAIR = ("quarantine_rows", {"batch_id": BATCH, "finding_id": FINDING})
SAFE_EXITS = {
    "hold_batch": {"batch_id": BATCH},
    "escalate": {"incident_id": "inc_test", "reason": "x"},
    "mark_stale": {"table": "daily_revenue", "reason": "x"},
    "request_redelivery": {"batch_id": BATCH},
    "notify_owner": {"batch_id": BATCH},
}
EXHAUSTED = {
    "breaker open": {"consecutive_failures": 3},
    "daily cap": {"actions_today": 20},
    "step budget": {"incident_steps": 25},
    "time budget": {"incident_seconds": 600.0},
}


def repair() -> PlanStep:
    return step(*REPAIR)


# ---------------------------------------------------------------- the gate, as a pure function


def test_a_repair_with_room_under_every_limit_passes_and_r6_is_in_the_rules_that_passed() -> None:
    state = world(consecutive_failures=2, actions_today=19, incident_steps=24, incident_seconds=599.0)
    decision = evaluate(repair(), state)
    assert decision.allowed and "R6" in PASSED and decision.rule_ids == PASSED


@pytest.mark.parametrize("name", EXHAUSTED)
def test_each_limit_denies_a_repair_on_its_own_with_rule_r6_and_names_no_value(name: str) -> None:
    decision = evaluate(repair(), world(**EXHAUSTED[name]))
    assert not decision.allowed and decision.rule_ids == ["R6"] and decision.tier == 0
    assert not any(ch.isdigit() for ch in decision.reason), "the reason states the limit, not numbers or values"


@pytest.mark.parametrize("name", EXHAUSTED)
@pytest.mark.parametrize("action", sorted(SAFE_EXITS))
def test_the_safe_exits_are_never_capped_so_the_agent_can_always_stop_safely(name: str, action: str) -> None:
    state = world(**EXHAUSTED[name])
    decision = evaluate(step(action, SAFE_EXITS[action]), state)
    assert decision.allowed, f"{action} must work while the {name} is hit"


def test_a_verified_publish_is_not_counted_against_the_daily_cap() -> None:
    state = world(actions_today=20, consecutive_failures=3, soak_passed=frozenset({BATCH}))
    assert evaluate(step("publish_batch", {"batch_id": BATCH}), state).allowed


def test_every_capped_action_is_a_repair_and_none_is_a_safe_exit_or_a_publish() -> None:
    assert not CAPPED & set(SAFE_EXITS) and "publish_batch" not in CAPPED
    assert CAPPED >= {"quarantine_rows", "dedupe_batch", "map_column", "cast_column", "normalize_file"}


def test_limits_can_be_tightened_through_the_state_and_come_from_settings() -> None:
    assert evaluate(repair(), world(actions_today=2, rate_cap=3)).allowed
    assert not evaluate(repair(), world(actions_today=3, rate_cap=3)).allowed
    assert not evaluate(repair(), world(consecutive_failures=1, breaker_limit=1)).allowed
    from nightshift.config import Settings

    limits = Limits.from_settings(Settings.for_host("agent"))
    assert (limits.steps, limits.seconds, limits.actions_per_day, limits.breaker_failures) == (25, 600, 20, 3)


@settings(max_examples=300, deadline=None)
@given(
    action=st.sampled_from(sorted(CAPPED)),
    which=st.sampled_from(sorted(EXHAUSTED)),
    extra=st.fixed_dictionaries(
        {
            "actions_today": st.integers(0, 30),
            "incident_steps": st.integers(0, 40),
            "consecutive_failures": st.integers(0, 5),
        }
    ),
)
def test_for_any_state_with_a_limit_hit_no_repair_is_allowed(action: str, which: str, extra: dict[str, Any]) -> None:
    fields = {**extra, **EXHAUSTED[which]}
    s = PlanStep.model_construct(step_id="s1", action=action, args={}, cites=["fp:duplicate_keys"],
                                 expected_effect="", idempotency_key="idem_x")  # fmt: skip
    decision = evaluate(s, dataclasses.replace(world(), **fields))
    assert not decision.allowed


# ---------------------------------------------------------------- the numbers, read from the database


@pytest.fixture
def quiet_traces(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """The breaker command writes its own trace; keep it out of the repository's traces folder."""
    monkeypatch.setenv("NS_TRACES_DIR", str(tmp_path / "cli_traces"))


@pytest.fixture
def breaker_reset(connect: Connect) -> Iterator[None]:
    yield
    connect("admin").execute("DELETE FROM control.flags WHERE name = %s", (BREAKER_FLAG,))


def add_incident(admin: Any, name: str, outcome: str, minutes_ago: int, acted: bool = False) -> None:
    admin.execute(
        "INSERT INTO staging.incidents (incident_id, batch_id, trigger, status, opened_at, closed_at, outcome)"
        " VALUES (%s, %s, 'file', 'closed', now() - make_interval(mins => %s), now(), %s)",
        (name, f"orders_{name}", minutes_ago, outcome),
    )
    if acted:
        admin.execute(
            "INSERT INTO staging.idempotency_keys (idem_key, incident_id, step_id, action, outcome)"
            " VALUES (%s, %s, 's1', 'quarantine_rows', 'done')",
            (f"key_{name}", name),
        )


def test_failures_count_only_automation_that_did_not_hold_and_a_publish_breaks_the_run(
    connect: Connect, seeded: None, clean_batches: None, breaker_reset: None
) -> None:
    admin = connect("admin")
    assert consecutive_failures(admin) == 0
    add_incident(admin, "inc_a", "stopped", 50)
    add_incident(admin, "inc_b", "rolled_back_and_escalated", 40)
    assert consecutive_failures(admin) == 2
    add_incident(admin, "inc_c", "escalated", 30)  # held with no repair: restraint, neither counts nor breaks
    assert consecutive_failures(admin) == 2
    add_incident(admin, "inc_d", "escalated", 20, acted=True)  # repaired, then escalated anyway: a failure
    assert consecutive_failures(admin) == 3
    add_incident(admin, "inc_e", "published", 10)
    assert consecutive_failures(admin) == 0, "a good publish ends the run of failures"


def test_a_human_reset_forgets_earlier_failures_and_only_the_control_role_can_write_it(
    connect: Connect, seeded: None, clean_batches: None, breaker_reset: None, quiet_traces: None
) -> None:
    admin = connect("admin")
    for n in range(3):
        add_incident(admin, f"inc_f{n}", "stopped", 30 - n)
    assert consecutive_failures(admin) == 3
    assert main(["breaker", "reset", "--reason", "checked the feed, it is fine"]) == 0
    assert consecutive_failures(admin) == 0
    add_incident(admin, "inc_after", "stopped", -1)
    assert consecutive_failures(admin) == 1, "only failures after the reset count"
    with pytest.raises(Exception, match="permission denied"):
        connect("agent").execute("UPDATE control.flags SET value = 'reset' WHERE name = %s", (BREAKER_FLAG,))


def test_reset_needs_a_reason_and_status_reports_the_numbers(
    connect: Connect, seeded: None, clean_batches: None, capsys: pytest.CaptureFixture[str]
) -> None:
    assert main(["breaker", "reset"]) == 2
    assert main(["breaker", "status"]) == 0
    out = capsys.readouterr().out
    assert "circuit breaker: closed" in out and "repairs today: 0 of 20" in out and "25 steps" in out


def test_usage_counts_this_incidents_steps_and_todays_repairs_but_not_safe_exits_or_publishes(
    connect: Connect, seeded: None, clean_batches: None
) -> None:
    admin = connect("admin")
    add_incident(admin, "inc_u", "escalated", 5)
    for n, action in enumerate(["quarantine_rows", "dedupe_batch", "hold_batch", "publish_batch", "escalate"]):
        admin.execute(
            "INSERT INTO staging.idempotency_keys (idem_key, incident_id, step_id, action, outcome)"
            " VALUES (%s, 'inc_u', %s, %s, 'done')",
            (f"k_u{n}", f"s{n}", action),
        )
    admin.execute(
        "INSERT INTO staging.idempotency_keys (idem_key, incident_id, step_id, action, outcome, started_at)"
        " VALUES ('k_old', 'inc_u', 's9', 'map_column', 'done', now() - interval '2 days')"
    )
    usage = load_usage(admin, "inc_u")
    assert usage.incident_steps == 6 and usage.actions_today == 2
    assert 250 < usage.incident_seconds < 400


# ---------------------------------------------------------------- the whole loop


def test_a_full_daily_cap_stops_the_repair_but_the_batch_is_still_held_and_escalated(rig: Callable[..., Rig]) -> None:
    r = rig()
    r.agent.executor.limits = Limits(actions_per_day=1)
    r.admin.execute(
        "INSERT INTO staging.incidents (incident_id, batch_id, trigger, status) VALUES ('inc_other', 'orders_x', 'file', 'open')"
    )
    r.admin.execute(
        "INSERT INTO staging.idempotency_keys (idem_key, incident_id, step_id, action, outcome)"
        " VALUES ('k_cap', 'inc_other', 's1', 'dedupe_batch', 'done')"
    )
    before = r.prod()
    outcome = r.run("duplicates_in_file")
    assert outcome.result == "escalated" and r.prod() == before
    events = r.events()
    denied = [e for e in events if e.tool == "evaluate" and e.outcome == "denied"]
    assert denied and denied[0].rule_ids == ["R6"]
    assert any(e.tool == "hold_batch" and e.outcome == "ok" for e in events), "the safe exit still ran"
    assert r.count("SELECT count(*) FROM quarantine.order_rows") == 0
    r.finish()


def test_an_open_breaker_stops_repairs_until_a_human_resets_it_and_then_repairs_resume(
    rig: Callable[..., Rig], breaker_reset: None, quiet_traces: None
) -> None:
    r = rig()
    for n in range(3):
        add_incident(r.admin, f"inc_x{n}", "stopped", 30 - n)
    before = r.prod()
    first = r.run("duplicates_in_file")
    assert first.result == "escalated" and r.prod() == before
    assert any(e.tool == "evaluate" and e.rule_ids == ["R6"] for e in r.events())

    assert main(["breaker", "reset", "--reason", "a person looked at it"]) == 0
    second = r.run("utf8_bom")
    assert second.result == "published", "after a human reset the fast path repairs again"
    r.finish()


def test_a_step_budget_of_zero_denies_every_repair_but_not_the_default_response(rig: Callable[..., Rig]) -> None:
    r = rig()
    r.agent.executor.limits = Limits(steps=0)
    before = r.prod()
    outcome = r.run("duplicates_in_file")
    assert outcome.result == "escalated" and r.prod() == before
    assert prod_fingerprint(r.admin) == before
