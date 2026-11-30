"""A person turns an escalated rename into a contracted one; nothing else can (D-032, db/init/09_contract.sql)."""

from __future__ import annotations

from collections.abc import Iterator
from datetime import UTC, datetime
from pathlib import Path

import psycopg
import pytest

from helpers import Connect
from nightshift.control import contract
from test_end_to_end import Rig

pytestmark = [pytest.mark.db]

SCENARIO = "uncontracted_rename"


@pytest.fixture
def rig(connect: Connect, tmp_path: Path, seeded: None, clean_batches: None) -> Iterator[Rig]:
    made = Rig(connect, tmp_path)
    try:
        yield made
    finally:  # the contract is global state: put it back exactly as seeded
        made.admin.execute("DELETE FROM meta.column_aliases WHERE note LIKE 'approved by %'")
        made.finish()


def escalated(rig: Rig) -> tuple[str, contract.Candidate]:
    outcome = rig.run(SCENARIO)  # no recording and no signature: held and escalated, nothing repaired
    assert outcome.result == "escalated", outcome
    control = rig.connect("control")
    (found,) = [c for c in contract.candidates(control) if c.batch_id == outcome.batch_id]
    assert found.alias and found.missing_column == "customer_id"
    return outcome.batch_id, found


def test_a_person_agrees_the_rename_and_the_next_delivery_is_a_fast_path_with_no_model(rig: Rig) -> None:
    batch, found = escalated(rig)
    done = contract.add_alias(
        rig.connect("control"), rig.settings.traces_dir, batch=batch, alias=found.alias or "",
        canonical="customer_id", by="on-call data engineer", note="confirmed with the platform team",
    )  # fmt: skip
    row = rig.admin.execute(
        "SELECT canonical, note FROM meta.column_aliases WHERE alias = %s", (found.alias,)
    ).fetchone()
    assert row is not None and row[0] == "customer_id" and "on-call data engineer" in row[1] and batch in row[1]
    assert done["event"].startswith("run-")

    before = len(rig.events())
    again = rig.run(SCENARIO, hour=datetime(2026, 11, 30, 14, tzinfo=UTC))  # the same header arrives again
    assert again.result == "published", again
    events = rig.events()
    assert not any(e.tool == "chat_completion" for e in events[before:]), "contracted: no model needed"
    assert any(e.tool == "fast_path" and (e.result or {}).get("matched") for e in events[before:])
    # the person's decision is in the trace, by name
    added = [e for e in _control_events(rig) if e.tool == "contract_alias_added"]
    assert added and added[0].actor == "control" and added[0].args["approved_by"] == "on-call data engineer"


def refused(rig: Rig, default_batch: str, **override: str) -> str:
    args = {"batch": default_batch, "alias": "x", "canonical": "customer_id", "by": "a person", **override}
    with pytest.raises(contract.ContractRefused) as caught:
        contract.add_alias(rig.connect("control"), rig.settings.traces_dir, **args)  # type: ignore[arg-type]
    return str(caught.value)


def test_an_alias_that_is_not_a_header_of_that_batch_is_refused_and_traced(rig: Rig) -> None:
    batch, _ = escalated(rig)
    assert "not a header name" in refused(rig, batch, alias="invented_name")
    assert any(e.tool == "contract_alias_refused" and e.outcome == "denied" for e in _control_events(rig))
    assert rig.admin.execute("SELECT count(*) FROM meta.column_aliases").fetchone() == (1,)  # only the seeded one


def test_the_alias_must_be_the_real_header_not_the_sanitized_column_name(rig: Rig) -> None:
    batch, found = escalated(rig)
    assert "not a header name" in refused(rig, batch, alias=found.unknown_column)  # col_N is not in the file


@pytest.mark.parametrize(
    "override, reason",
    [
        ({"canonical": "not_a_column"}, "not a column of the feed catalog"),
        ({"canonical": "Customer ID"}, "identifiers"),
        ({"alias": "amount"}, "already a catalog column"),
        ({"alias": "customer_id"}, "itself"),
        ({"by": "  "}, "who approved"),
        ({"note": "x" * 201}, "at most 200"),
        ({"batch": "orders_2099010100"}, "no receipt"),
    ],
)
def test_each_check_in_the_function_refuses_what_it_should(rig: Rig, override: dict[str, str], reason: str) -> None:
    batch, found = escalated(rig)
    base = {"alias": found.alias or ""}
    got = refused(rig, batch, **{**base, **override})
    assert reason in got, got


def test_a_rename_the_auditor_did_not_find_in_that_batch_is_refused(rig: Rig) -> None:
    batch, found = escalated(rig)
    rig.admin.execute(
        "DELETE FROM staging.findings WHERE batch_id = %s AND check_name = 'schema_missing_column'", (batch,)
    )
    assert "did not find this rename" in refused(rig, batch, alias=found.alias or "")


def test_the_agent_role_cannot_call_the_function_or_write_the_table(rig: Rig) -> None:
    batch, found = escalated(rig)
    agent = rig.connect("agent")
    with pytest.raises(psycopg.errors.InsufficientPrivilege):
        agent.execute("SELECT control.add_column_alias(%s, %s, 'customer_id', 'the agent', '')", (batch, found.alias))
    with pytest.raises(psycopg.errors.InsufficientPrivilege):
        agent.execute("INSERT INTO meta.column_aliases VALUES ('orders', 'sneaky', 'customer_id', current_date, '')")
    with pytest.raises(psycopg.errors.InsufficientPrivilege):
        agent.execute("UPDATE meta.column_aliases SET canonical = 'amount'")


def test_even_the_database_owner_is_refused_because_only_the_control_plane_may_change_the_contract(rig: Rig) -> None:
    batch, found = escalated(rig)
    with pytest.raises(psycopg.errors.InsufficientPrivilege, match="only the control plane"):
        rig.admin.execute("SELECT control.add_column_alias(%s, %s, 'customer_id', 'admin', '')", (batch, found.alias))


def test_nothing_in_a_notice_can_add_an_alias() -> None:
    """Notices reach the reader and the diagnoser as claims; no action, tool or code path takes a claim into the contract."""
    source = Path("src/nightshift").rglob("*.py")
    users = [p.as_posix() for p in source if "add_column_alias" in p.read_text(encoding="utf-8")]
    assert users == ["src/nightshift/control/contract.py"], users


def _control_events(rig: Rig) -> list:
    from nightshift.control.trace import read_file_events

    out = []
    for path in sorted(rig.settings.traces_dir.glob("run-*.jsonl")):
        out += read_file_events(path)[0]
    return out
