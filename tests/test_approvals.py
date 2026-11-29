"""Tier 3 approvals, end to end: proposal, decision, dispatch, and every way an approval must NOT run."""

from __future__ import annotations

import json
import threading
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import psycopg
import pytest

from conftest import prod_fingerprint
from helpers import Connect
from nightshift.audit.findings import finding_id
from nightshift.chaos.scenarios import SCENARIOS
from nightshift.cli import main
from nightshift.config import Settings
from nightshift.control import approvals
from nightshift.control.approvals import ApprovalRefused
from test_model_path import Model, hyp, ledger, sse, steps

pytestmark = [pytest.mark.db]


@pytest.fixture
def control(connect: Connect) -> psycopg.Connection:
    return connect("control")


@pytest.fixture
def quiet_traces(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("NS_TRACES_DIR", str(tmp_path / "control_traces"))
    monkeypatch.setenv("NS_OUTBOX_DIR", str(tmp_path / "control_outbox"))


@pytest.fixture
def proposal(
    connect: Connect, tmp_path: Path, seeded: None, clean_batches: None, quiet_traces: None
) -> Iterator[dict[str, Any]]:
    """A real tier 3 proposal: the model asks to quarantine 25% of a batch, the gate raises it, the agent escalates."""
    batch = f"orders_{SCENARIOS['null_customer_spike'].default_hour:%Y%m%d%H}"
    finding = finding_id(batch, "null_rate_spike", "customer_id")
    nulls = ledger(
        hyp("h1", "nulls_bad_ranges", "supported", 0.9, "null_rate_spike", ["t1"], [], column="customer_id"),
        hyp("h2", "schema_drift", "rejected", 0.1, "schema_missing_column", [], ["t1"]),
    )
    plan = steps(("quarantine_rows", {"batch_id": batch, "finding_id": finding}, ["h1"]))
    model = Model(
        connect, tmp_path,
        lambda body: sse("", [("null_rates_vs_baseline", "{}")]),
        lambda body: sse(nulls),
        lambda body: sse(plan),
    )  # fmt: skip
    outcome, before = model.run("null_customer_spike")
    assert outcome.result == "escalated"
    settings = Settings.for_host("control")
    admin = connect("control")
    added = approvals.ingest_proposals(admin)  # also picks up older runs' proposals: the trace keeps them all
    run_id = model.rig.agent.trace.run_id
    mine = []
    for approval_id in added:
        row = approvals.get(admin, approval_id)
        if row is not None and (row.proposal_event_id or "").startswith(f"{run_id}:"):
            mine.append(approval_id)
    assert len(mine) == 1
    yield {
        "id": mine[0],
        "batch": batch,
        "before": before,
        "model": model,
        "settings": settings,
        "admin": connect("admin"),
    }


def moved(admin: psycopg.Connection, batch: str) -> int:
    row = admin.execute("SELECT count(*) FROM quarantine.order_rows WHERE batch_id = %s", (batch,)).fetchone()
    return int(row[0]) if row else -1


# ---------------------------------------------------------------- the request


def test_a_proposal_becomes_a_pending_request_that_binds_the_evidence_the_plan_and_an_expiry(
    control: psycopg.Connection, proposal: dict[str, Any]
) -> None:
    row = approvals.get(control, proposal["id"])
    assert row is not None and row.request.status == "pending"
    request = row.request
    assert request.action == "quarantine_rows" and request.args["batch_id"] == proposal["batch"]
    assert len(request.plan_hash) == 64 and row.plan["hash"] == request.plan_hash
    assert request.expires_at > request.requested_at
    # the evidence: the gate decision, the diagnosis, and the real tool result the hypothesis cited
    kinds = {e.get("tool") for e in approvals.evidence_for(control, request.evidence_event_ids)}
    assert {"evaluate", "diagnosis", "null_rates_vs_baseline"} <= kinds
    shown = approvals.describe(control, row)
    assert shown["why_it_needs_approval"].startswith("denied by R5")
    assert shown["plan_steps"][0]["action"] == "quarantine_rows" and shown["evidence"]
    assert approvals.ingest_proposals(control) == [], "ingesting twice adds nothing"


def test_nothing_runs_until_a_named_person_approves(control: psycopg.Connection, proposal: dict[str, Any]) -> None:
    with pytest.raises(ApprovalRefused) as raised:
        approvals.run_approved(proposal["settings"], control, proposal["id"])
    assert raised.value.code == "pending"
    with pytest.raises(ApprovalRefused) as anonymous:
        approvals.decide(control, proposal["id"], "approve", by="   ")
    assert anonymous.value.code == "who"
    assert moved(proposal["admin"], proposal["batch"]) == 0


# ---------------------------------------------------------------- approve, run, verify, consume


def test_an_approved_action_runs_once_in_the_control_plane_with_a_snapshot_and_a_traced_post_check(
    control: psycopg.Connection, proposal: dict[str, Any]
) -> None:
    admin, batch = proposal["admin"], proposal["batch"]
    before_prod = prod_fingerprint(admin)
    decided = approvals.decide(control, proposal["id"], "approve", by="alice", note="looked at the rows")
    assert decided.request.status == "approved" and decided.request.decided_by == "alice"
    report = approvals.run_approved(proposal["settings"], control, proposal["id"])
    assert report.snapshot_rows > 0 and report.post_check_ok
    assert moved(admin, batch) > 0, "the approved quarantine ran"
    final = approvals.get(control, proposal["id"])
    assert final is not None and final.request.status == "consumed" and final.consumed_at is not None
    assert final.request.post_check_event_id == report.post_check_event_id
    snap = admin.execute(
        "SELECT tables FROM control.approval_snapshots WHERE approval_id = %s", (proposal["id"],)
    ).fetchone()
    assert snap is not None and len(snap[0]["staging.order_rows"]) > 0
    events = {
        r[0]: r
        for r in admin.execute(
            "SELECT tool, actor, outcome FROM control.trace WHERE actor = 'control' AND tool IN"
            " ('approval_consumed', 'approval_snapshot', 'quarantine_rows', 'post_check')"
        )  # fmt: skip
    }
    assert set(events) == {"approval_consumed", "approval_snapshot", "quarantine_rows", "post_check"}
    assert prod_fingerprint(admin) == before_prod, "an approval never publishes: the batch stays held"
    state = admin.execute("SELECT status FROM staging.batch_state WHERE batch_id = %s", (batch,)).fetchone()
    assert state == ("held",)


def test_a_reused_approval_is_refused_and_does_not_run_twice(
    control: psycopg.Connection, proposal: dict[str, Any]
) -> None:
    approvals.decide(control, proposal["id"], "approve", by="alice")
    approvals.run_approved(proposal["settings"], control, proposal["id"])
    first = moved(proposal["admin"], proposal["batch"])
    with pytest.raises(ApprovalRefused) as raised:
        approvals.run_approved(proposal["settings"], control, proposal["id"])
    assert raised.value.code == "consumed"
    assert moved(proposal["admin"], proposal["batch"]) == first


def test_two_dispatches_at_the_same_moment_run_the_action_exactly_once(
    connect: Connect, control: psycopg.Connection, proposal: dict[str, Any]
) -> None:
    approvals.decide(control, proposal["id"], "approve", by="alice")
    outcomes: list[str] = []
    gate = threading.Barrier(2)

    def dispatch() -> None:
        conn = psycopg.connect(proposal["settings"].db.conninfo(), autocommit=True)
        try:
            gate.wait(5)
            approvals.run_approved(proposal["settings"], conn, proposal["id"])
            outcomes.append("ran")
        except ApprovalRefused as error:
            outcomes.append(error.code)
        finally:
            conn.close()

    threads = [threading.Thread(target=dispatch) for _ in range(2)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(20)
    assert sorted(outcomes) == ["consumed", "ran"] or sorted(outcomes) == ["approved", "ran"], outcomes
    assert approvals.get(control, proposal["id"]).request.status == "consumed"  # type: ignore[union-attr]


# ---------------------------------------------------------------- deny, expire, change


def test_a_denied_approval_never_runs(control: psycopg.Connection, proposal: dict[str, Any]) -> None:
    approvals.decide(control, proposal["id"], "deny", by="bob", note="not safe")
    with pytest.raises(ApprovalRefused) as raised:
        approvals.run_approved(proposal["settings"], control, proposal["id"])
    assert raised.value.code == "denied"
    assert moved(proposal["admin"], proposal["batch"]) == 0
    with pytest.raises(ApprovalRefused):
        approvals.decide(control, proposal["id"], "approve", by="alice")  # a decided request cannot be re-decided


def test_an_approval_that_expires_before_dispatch_never_runs_and_cannot_be_decided(
    control: psycopg.Connection, proposal: dict[str, Any]
) -> None:
    approvals.decide(control, proposal["id"], "approve", by="alice")
    admin = proposal["admin"]
    admin.execute(
        "UPDATE control.approvals SET requested_at = now() - interval '2 hours', expires_at = now() - interval '1 hour'"
        " WHERE id = %s", (proposal["id"],),
    )  # fmt: skip
    with pytest.raises(ApprovalRefused) as raised:
        approvals.run_approved(proposal["settings"], control, proposal["id"])
    assert raised.value.code == "expired", "expiry fails closed: expired means denied"
    assert moved(admin, proposal["batch"]) == 0


def test_a_pending_request_that_expires_cannot_be_approved(
    control: psycopg.Connection, proposal: dict[str, Any]
) -> None:
    proposal["admin"].execute(
        "UPDATE control.approvals SET requested_at = now() - interval '2 hours', expires_at = now() - interval '1 hour'"
        " WHERE id = %s", (proposal["id"],),
    )  # fmt: skip
    with pytest.raises(ApprovalRefused) as raised:
        approvals.decide(control, proposal["id"], "approve", by="alice")
    assert raised.value.code == "expired"


@pytest.mark.parametrize(
    "tamper",
    [
        pytest.param(
            "UPDATE control.approvals SET plan = jsonb_set(plan, '{steps,0,args,finding_id}', '\"f_ffffffffffffffff\"')",
            id="the plan's arguments are changed",
        ),
        pytest.param(
            'UPDATE control.approvals SET args = \'{"batch_id": "orders_2099010100"}\'', id="the approved args differ"
        ),
        pytest.param("UPDATE control.approvals SET action = 'purge_quarantine'", id="the approved action differs"),
        pytest.param(
            "UPDATE control.approvals SET plan = jsonb_set(plan, '{source}', '\"fast_path\"')",
            id="the plan source changes",
        ),
    ],
)
def test_any_change_to_the_plan_invalidates_the_approval(
    control: psycopg.Connection, proposal: dict[str, Any], tamper: str
) -> None:
    approvals.decide(control, proposal["id"], "approve", by="alice")
    proposal["admin"].execute(tamper + " WHERE id = %s", (proposal["id"],))  # type: ignore[arg-type]
    with pytest.raises(ApprovalRefused) as raised:
        approvals.run_approved(proposal["settings"], control, proposal["id"])
    assert raised.value.code == "plan_changed"
    assert moved(proposal["admin"], proposal["batch"]) == 0
    assert approvals.get(control, proposal["id"]).request.status == "expired"  # type: ignore[union-attr]


def test_a_schema_change_is_never_run_by_an_approval() -> None:
    assert "alter_prod_schema" not in approvals.RUNNABLE_BY_CONTROL
    assert "publish_batch" not in approvals.RUNNABLE_BY_CONTROL


# ---------------------------------------------------------------- the command line


def test_the_command_line_lists_shows_approves_with_a_name_and_runs(
    proposal: dict[str, Any], capsys: pytest.CaptureFixture[str]
) -> None:
    assert main(["approvals", "list"]) == 0
    assert proposal["id"] in capsys.readouterr().out
    assert main(["approvals", "show", proposal["id"]]) == 0
    shown = json.loads(capsys.readouterr().out)
    assert shown["status"] == "pending" and shown["evidence"]
    assert main(["approvals", "approve", proposal["id"]]) == 1, "no --by: refused"
    assert "REFUSED (who)" in capsys.readouterr().err
    assert main(["approvals", "approve", proposal["id"], "--by", "carol"]) == 0
    out = capsys.readouterr().out
    assert "APPROVE" in out and "RAN" in out and "the batch stays held" in out
    assert main(["approvals", "run", proposal["id"]]) == 1, "already consumed"
    assert "REFUSED (consumed)" in capsys.readouterr().err
