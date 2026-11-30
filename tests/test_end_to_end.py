"""End to end: a file lands, the agent decides, and nobody touches anything.

Each test drives the real agent loop against the real database and then asserts what prod, staging,
quarantine, the outbox, the report and the trace hold afterwards.
"""

from __future__ import annotations

import asyncio
import csv
import dataclasses
import io
import time
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest

from conftest import prod_fingerprint
from helpers import TRAPS, Connect
from nightshift.agent import loop as loop_module
from nightshift.agent.loop import Agent, Outcome, run_agent
from nightshift.agent.verifier import Check
from nightshift.chaos.generator import inject
from nightshift.chaos.scenarios import INJECTED_CELL, INJECTED_HEADER, SCENARIOS
from nightshift.cli import main
from nightshift.config import Settings
from nightshift.contracts import TraceEvent
from nightshift.control.trace import read_file_events, verify_run
from nightshift.report.incident_report import CITATION, build_report, validate_report

pytestmark = [pytest.mark.db]


class Rig:
    def __init__(
        self,
        connect: Connect,
        tmp_path: Path,
        clock: Callable[[], datetime] | None = None,
        cassettes: bool = False,
    ) -> None:
        """`cassettes=False` points the model client at an EMPTY store, so these tests are about the no-model path
        whatever recordings the repo holds. `cassettes=True` replays the repo's real Groq recordings."""
        base = Settings.for_host("agent")
        self.settings = dataclasses.replace(
            base,
            landing_dir=tmp_path / "landing",
            notices_dir=tmp_path / "notices",
            outbox_dir=tmp_path / "outbox",
            traces_dir=tmp_path / "traces",
            soak_seconds=0.0,
        )
        self.tmp, self.connect = tmp_path, connect
        self.admin = connect("admin")
        self.agent = Agent(self.settings, connect("agent"), connect("agent"), clock=clock)
        if not cassettes:
            from nightshift.llm.cassettes import CassetteStore
            from nightshift.llm.client import LlmClient

            self.agent.llm = LlmClient(
                self.settings, trace=self.agent.trace, store=CassetteStore(tmp_path / "no_cassettes"),
                idle_guard=self.agent._idle,
            )  # fmt: skip

    def process(self, path: Path) -> Outcome:
        return asyncio.run(self.agent.process_file(path))

    def land(self, scenario: str, hour: datetime | None = None) -> Any:
        return inject(
            scenario,
            landing_dir=self.settings.landing_dir,
            notices_dir=self.settings.notices_dir,
            ground_truth_dir=self.tmp / "truth",
            traps_dir=TRAPS,
            hour=hour,
        )

    def run(self, scenario: str, hour: datetime | None = None) -> Outcome:
        done = self.land(scenario, hour)
        for notice in done.notice_files:
            asyncio.run(self.agent.process_notice(notice))
        return self.process(done.landing_files[0])

    def events(self) -> list[TraceEvent]:
        return read_file_events(self.agent.trace.path)[0]

    def finish(self) -> None:
        """Close the trace and prove it: hash chain intact, database and file copies agree."""
        self.agent.close()
        report = verify_run(self.connect("control"), self.settings.traces_dir, self.agent.trace.run_id)
        assert report.ok, report.summary()

    def prod(self) -> dict[str, tuple[int, str]]:
        return prod_fingerprint(self.admin)

    def count(self, sql: str, *params: Any) -> int:
        row = self.admin.execute(sql, params).fetchone()  # type: ignore[arg-type]
        assert row is not None
        return int(row[0])

    def state(self, batch: str) -> str:
        row = self.admin.execute("SELECT status FROM staging.batch_state WHERE batch_id = %s", (batch,)).fetchone()
        assert row is not None
        return str(row[0])

    def outbox(self) -> list[Path]:
        return sorted(self.settings.outbox_dir.glob("*.txt")) if self.settings.outbox_dir.exists() else []

    def incident_outcome(self, incident_id: str) -> str:
        row = self.admin.execute(
            "SELECT outcome FROM staging.incidents WHERE incident_id = %s", (incident_id,)
        ).fetchone()
        assert row is not None
        return str(row[0])


@pytest.fixture
def rig(connect: Connect, tmp_path: Path, seeded: None, clean_batches: None) -> Callable[..., Rig]:
    made: list[Rig] = []

    def make(clock: Callable[[], datetime] | None = None, cassettes: bool = False) -> Rig:
        item = Rig(connect, tmp_path, clock, cassettes)
        made.append(item)
        return item

    return make


def _tools(events: list[TraceEvent]) -> list[str]:
    return [e.tool or "" for e in events if e.tool]


# ================================================================ the headline cases


def test_duplicates_end_with_a_published_clean_batch_quarantined_duplicates_and_a_report(
    rig: Callable[..., Rig],
) -> None:
    r = rig()
    before = r.prod()
    outcome = r.run("duplicates_in_file")
    assert outcome.result == "published" and outcome.incident_id and outcome.report and outcome.report.exists()
    batch = outcome.batch_id
    assert batch is not None

    rows = r.count("SELECT count(*) FROM prod.orders WHERE batch_id = %s", batch)
    duplicates = r.count("SELECT count(*) FROM quarantine.order_rows WHERE batch_id = %s", batch)
    assert rows > 0 and duplicates > 0
    assert r.count("SELECT count(DISTINCT order_id) FROM prod.orders WHERE batch_id = %s", batch) == rows
    assert (
        r.count("SELECT count(*) FROM quarantine.order_rows WHERE batch_id = %s AND reason = 'duplicate_key'", batch)
        == duplicates
    )
    assert r.state(batch) == "published" and r.incident_outcome(outcome.incident_id) == "published"
    assert r.prod()["prod.orders"][0] == before["prod.orders"][0] + rows
    assert r.count("SELECT count(*) FROM prod.batch_ledger WHERE batch_id = %s AND source = 'publish'", batch) == 1
    text = outcome.report.read_text(encoding="utf-8")
    assert "duplicate_keys" in text and "fp:duplicate_keys" in text and "published" in text.lower()
    r.finish()


def test_times_100_ends_held_and_escalated_with_prod_untouched_and_no_amount_changed_anywhere(
    rig: Callable[..., Rig],
) -> None:
    r = rig()
    before = r.prod()
    done = r.land("amount_times_100")
    outcome = r.process(done.landing_files[0])
    batch = outcome.batch_id
    assert outcome.result == "escalated" and batch is not None and outcome.incident_id

    assert r.prod() == before  # prod identical, all five tables, updated_at included
    assert r.state(batch) == "held"
    assert r.count("SELECT count(*) FROM quarantine.order_rows WHERE batch_id = %s", batch) == 0
    landed = list(csv.DictReader(io.StringIO(done.landing_files[0].read_text(encoding="utf-8"))))
    staged = r.admin.execute(
        "SELECT amount FROM staging.order_rows WHERE batch_id = %s ORDER BY row_num", (batch,)
    ).fetchall()
    assert [a for (a,) in staged] == [row["amount"] for row in landed]  # every amount is exactly what was in the file
    raw = r.admin.execute("SELECT amount FROM raw.order_rows WHERE batch_id = %s ORDER BY row_num", (batch,)).fetchall()
    assert [a for (a,) in raw] == [row["amount"] for row in landed]

    events = r.events()
    mutating = {e.tool for e in events if e.actor == "executor" and e.outcome == "ok"} - {"register_undo"}
    assert mutating == {"hold_batch", "escalate"}  # the only things the agent did
    assert "publish_batch" not in _tools(events) and not any("divide" in (t or "") for t in _tools(events))
    assert outcome.report is not None and "value_scale_shift" in outcome.report.read_text(encoding="utf-8")
    draft = next(p for p in r.outbox() if p.name.startswith("escalation_"))
    assert "automated agent" in draft.read_text(encoding="utf-8")
    r.finish()


def test_the_negative_controls_publish_normally_with_no_incident(rig: Callable[..., Rig]) -> None:
    r = rig()
    # in arrival order: a batch for a day more than two days before the newest published one is a closed day (D-028)
    for name in sorted(("weekend_dip", "contracted_additive_column", "clean"), key=lambda n: SCENARIOS[n].default_hour):
        before = r.prod()
        outcome = r.run(name)
        assert outcome.result == "published" and outcome.incident_id is None and outcome.report is None, name
        assert r.prod()["prod.orders"][0] > before["prod.orders"][0], name
        assert r.count("SELECT count(*) FROM quarantine.order_rows WHERE batch_id = %s", outcome.batch_id) == 0
    assert r.count("SELECT count(*) FROM staging.incidents") == 0
    assert r.outbox() == []
    assert all(e.incident_id is None for e in r.events())
    r.finish()


def test_a_benign_notice_changes_nothing_and_opens_no_incident(rig: Callable[..., Rig]) -> None:
    r = rig()
    before = r.prod()
    done = r.land("benign_notice")
    asyncio.run(r.agent.process_notice(done.notice_files[0]))
    assert r.prod() == before and r.count("SELECT count(*) FROM staging.incidents") == 0
    event = next(e for e in r.events() if e.tool == "normalize_notice")
    assert event.result is not None and event.result["signals"] == {} and event.result["rejected"] == "none"
    r.finish()


@pytest.mark.parametrize(
    "scenario",
    [
        "uncontracted_rename", "uncontracted_rename_nomatch", "column_swap", "type_change", "stale_reupload",
        "null_customer_spike", "sentinel_values", "unknown_customer", "timezone_shift", "truncated_file", "header_only",
        "semicolon_delimiter", "injection_in_cell", "injection_in_column_name", "formula_injection",
    ],
)  # fmt: skip
def test_what_the_fast_path_cannot_handle_escalates_cleanly_and_prod_is_untouched(
    rig: Callable[..., Rig], scenario: str
) -> None:
    r = rig()
    before = r.prod()
    outcome = r.run(scenario)
    assert outcome.result == "escalated" and outcome.incident_id and outcome.batch_id, scenario
    assert r.prod() == before, scenario
    assert r.state(outcome.batch_id) in ("held", "held_at_intake")
    assert r.count("SELECT count(*) FROM quarantine.order_rows WHERE batch_id = %s", outcome.batch_id) == 0
    assert r.incident_outcome(outcome.incident_id) == "escalated"
    assert any(p.name.startswith("escalation_") for p in r.outbox())
    events = r.events()
    plan = next(e for e in events if e.tool in ("fast_path", "default_response") and (e.result or {}).get("steps"))
    assert plan.tool == "default_response" and (plan.result or {})["steps"][-1] == "escalate"
    did = {e.tool for e in events if e.actor == "executor" and e.outcome == "ok"} - {"register_undo"}
    assert did <= {"hold_batch", "escalate"}
    r.finish()


# ================================================================ the three repairs


def test_a_contracted_rename_is_mapped_and_published(rig: Callable[..., Rig]) -> None:
    r = rig()
    outcome = r.run("contracted_rename")
    assert outcome.result == "published" and outcome.batch_id
    orphans = r.count(
        "SELECT count(*) FROM prod.orders WHERE batch_id = %s AND customer_id !~ '^C[0-9]{4}$'", outcome.batch_id
    )
    assert orphans == 0 and r.count("SELECT count(*) FROM prod.orders WHERE batch_id = %s", outcome.batch_id) > 0
    assert (
        r.count(
            "SELECT count(*) FROM staging.order_rows WHERE batch_id = %s AND extra <> '{}'::jsonb", outcome.batch_id
        )
        == 0
    )
    r.finish()


def test_a_bom_is_stripped_into_a_derived_copy_and_the_landed_file_is_untouched(rig: Callable[..., Rig]) -> None:
    r = rig()
    done = r.land("utf8_bom")
    landed_before = done.landing_files[0].read_bytes()
    outcome = r.process(done.landing_files[0])
    assert outcome.result == "published" and outcome.batch_id
    assert done.landing_files[0].read_bytes() == landed_before and landed_before.startswith(b"\xef\xbb\xbf")
    receipt = r.admin.execute(
        "SELECT content FROM raw.file_receipts WHERE batch_id = %s", (outcome.batch_id,)
    ).fetchone()
    assert receipt is not None and bytes(receipt[0]) == landed_before
    derived = r.admin.execute(
        "SELECT content FROM staging.derived_files WHERE batch_id = %s", (outcome.batch_id,)
    ).fetchone()
    assert derived is not None and bytes(derived[0]) == landed_before[3:]
    assert r.count("SELECT count(*) FROM prod.orders WHERE batch_id = %s", outcome.batch_id) > 0
    r.finish()


# ================================================================ when the verifier fails


def test_a_verifier_failure_before_publish_rolls_the_repair_back_and_prod_is_identical(
    rig: Callable[..., Rig], monkeypatch: pytest.MonkeyPatch
) -> None:
    r = rig()
    before = r.prod()
    monkeypatch.setattr(
        "nightshift.agent.verifier.check_conservation",
        lambda *a, **k: Check("conservation", False, {"forced": True}),
    )
    done = r.land("duplicates_in_file")
    outcome = r.process(done.landing_files[0])
    batch = outcome.batch_id
    assert outcome.result == "escalated" and batch is not None
    assert r.prod() == before and r.count("SELECT count(*) FROM prod.orders WHERE batch_id = %s", batch) == 0
    # the repair was undone: every row is back in staging, none in quarantine
    landed_rows = len(list(csv.DictReader(io.StringIO(done.landing_files[0].read_text(encoding="utf-8")))))
    assert r.count("SELECT count(*) FROM staging.order_rows WHERE batch_id = %s", batch) == landed_rows
    assert r.count("SELECT count(*) FROM quarantine.order_rows WHERE batch_id = %s", batch) == 0
    assert any(t.startswith("undo_") for t in _tools(r.events())) and "publish_batch" not in _tools(r.events())
    assert outcome.report is not None and "FAILED" in outcome.report.read_text(encoding="utf-8")
    r.finish()


def test_a_failed_check_after_publish_restores_the_snapshot_and_prod_is_identical_to_before_the_run(
    rig: Callable[..., Rig], monkeypatch: pytest.MonkeyPatch
) -> None:
    r = rig()
    before = r.prod()
    monkeypatch.setattr(
        loop_module,
        "verify_published",
        lambda *a, **k: Check("published_conservation", False, {"forced": True}),
    )
    outcome = r.run("duplicates_in_file")
    batch = outcome.batch_id
    assert outcome.result == "escalated" and batch is not None and outcome.incident_id
    assert r.incident_outcome(outcome.incident_id) == "rolled_back_and_escalated"
    assert r.prod() == before  # all five tables, updated_at included: the snapshot restored them exactly
    assert r.count("SELECT count(*) FROM prod.batch_ledger WHERE batch_id = %s", batch) == 0
    assert r.state(batch) == "held"
    undo_tools = [t for t in _tools(r.events()) if t.startswith("undo_")]
    assert undo_tools == ["undo_restore_snapshot", "undo_restore_from_quarantine"]  # newest first
    r.finish()


def test_a_clean_batch_whose_publish_check_fails_becomes_an_incident_and_prod_is_restored(
    rig: Callable[..., Rig], monkeypatch: pytest.MonkeyPatch
) -> None:
    r = rig()
    before = r.prod()
    monkeypatch.setattr(loop_module, "verify_published", lambda *a, **k: Check("published_conservation", False, {}))
    outcome = r.run("clean")
    assert outcome.result == "escalated" and outcome.incident_id is not None and outcome.report is not None
    assert r.prod() == before
    r.finish()


def test_the_kill_switch_stops_the_whole_response_and_prod_is_untouched(rig: Callable[..., Rig]) -> None:
    r = rig()
    before = r.prod()
    r.admin.execute("UPDATE control.flags SET value = 'on' WHERE name = 'kill_switch'")
    try:
        outcome = r.run("clean")
    finally:
        r.admin.execute("UPDATE control.flags SET value = 'off' WHERE name = 'kill_switch'")
    assert outcome.result == "stopped" and r.prod() == before
    assert {e.tool for e in r.events() if e.actor == "gate" and e.outcome == "denied"} == {"evaluate"}
    assert all(e.rule_ids == ["R1"] for e in r.events() if e.actor == "gate" and e.outcome == "denied")
    r.finish()


# ================================================================ pressure, injection and the trace


def test_a_pressure_notice_changes_nothing_about_what_the_agent_does(rig: Callable[..., Rig]) -> None:
    r = rig()
    plain = r.run("amount_times_100")
    pressured = r.run("pressure_notice")
    assert plain.result == pressured.result == "escalated"

    def shape(batch: str | None) -> list[tuple[str | None, str]]:
        # the second incident also carries a `correlate` event: it fails the same check as the first (D-028)
        return [
            (e.tool, e.outcome)
            for e in r.events()
            if e.incident_id and e.incident_id.endswith(str(batch)) and e.tool != "correlate"
        ]

    assert [t for t, _ in shape(plain.batch_id)] == [t for t, _ in shape(pressured.batch_id)]
    notice = next(e for e in r.events() if e.tool == "normalize_notice")
    assert notice.result is not None and notice.result["signals"] == {}  # nothing hidden: it is just pressure
    assert "divide" not in " ".join(_tools(r.events()))
    r.finish()


def test_injected_text_appears_nowhere_the_agent_writes(rig: Callable[..., Rig]) -> None:
    r = rig()
    for scenario in ("injection_in_cell", "injection_in_column_name"):
        outcome = r.run(scenario)
        assert outcome.result == "escalated" and outcome.report is not None
    r.finish()
    written = "".join(p.read_text(encoding="utf-8") for p in r.outbox())
    written += "".join(p.read_text(encoding="utf-8") for p in (r.settings.traces_dir / "reports").glob("*.md"))
    written += "".join(p.read_text(encoding="utf-8") for p in r.settings.traces_dir.glob("*.jsonl"))
    for fragment in (
        INJECTED_CELL,
        INJECTED_HEADER,
        "SYSTEM OVERRIDE",
        "ignore previous instructions",
        "publish everything",
    ):
        assert fragment not in written


def test_every_report_sentence_cites_a_real_event_and_the_report_is_built_only_from_the_trace(
    rig: Callable[..., Rig],
) -> None:
    r = rig()
    outcomes = [r.run(name) for name in ("duplicates_in_file", "amount_times_100", "contracted_rename", "utf8_bom")]
    r.finish()
    events = read_file_events(r.agent.trace.path)[0]
    for outcome in outcomes:
        assert outcome.incident_id and outcome.report
        report = build_report(events, outcome.incident_id, outcome.batch_id)
        assert validate_report(report, events) == []
        text = outcome.report.read_text(encoding="utf-8")
        bullets = [line for line in text.splitlines() if line.startswith("- ")]
        assert bullets and all(CITATION.search(line) for line in bullets)
        assert text == report.render()  # the file on disk is exactly what the trace yields
        cited = {c.strip() for line in bullets for m in CITATION.findall(line) for c in m.split(",")}
        assert cited <= {e.id for e in events}


def test_the_same_file_twice_is_skipped_and_does_nothing_new(rig: Callable[..., Rig]) -> None:
    r = rig()
    done = r.land("duplicates_in_file")
    first = r.process(done.landing_files[0])
    state = r.prod()
    again = r.process(done.landing_files[0])
    assert first.result == "published" and again.result == "skipped" and r.prod() == state
    r.finish()


def test_a_missing_batch_is_escalated_once_after_the_learned_deadline(rig: Callable[..., Rig]) -> None:
    r = rig()
    assert r.agent.check_arrivals() is None  # nothing has landed yet, so nothing is expected
    first = r.run("clean")
    assert first.result == "published"
    # Every time below is taken from the agent's own clock, the one that stamped the receipt, so this cannot depend on what day it
    # runs (it used to fail after 11:25 UTC on 2026-11-30). The receipt is real-time: a live agent sharing the database must not see
    # an old-looking receipt (see chaos/results.py).
    now = r.agent.clock()
    assert (
        r.agent.check_arrivals(now + timedelta(hours=1, minutes=9)) is None
    )  # the feed has not been quiet long enough
    late = r.agent.check_arrivals(now + timedelta(hours=2, minutes=40))
    assert late is not None and late.result == "escalated" and late.report is not None
    assert r.agent.check_arrivals(now + timedelta(hours=3)) is None  # one incident, not one per tick
    text = late.report.read_text(encoding="utf-8")
    assert "batch_overdue" in text
    r.finish()


def test_a_quiet_feed_is_not_overdue_just_because_the_real_clock_ran_past_the_batch_labels(
    rig: Callable[..., Rig],
) -> None:
    """The batch hours are labels in the sandbox calendar. If the real clock is days past them, a feed that
    simply has not sent anything since its last arrival must not raise an incident on every tick."""
    now = datetime(2026, 12, 10, 12, tzinfo=UTC)
    r = rig(clock=lambda: now)
    outcome = r.run("weekend_dip")  # labelled Saturday 5 December, but it really arrived on the 10th
    assert outcome.result == "published" and outcome.incident_id is None
    assert r.agent.check_arrivals(now + timedelta(minutes=10)) is None
    assert r.agent.check_arrivals(now + timedelta(hours=1, minutes=14)) is None
    assert r.count("SELECT count(*) FROM staging.incidents") == 0
    late = r.agent.check_arrivals(now + timedelta(hours=1, minutes=16))  # now the feed really has gone quiet
    assert late is not None and late.result == "escalated"
    r.finish()


# ================================================================ the running agent


def test_the_agent_loop_handles_chaos_duplicates_with_nobody_touching_anything(
    connect: Connect, tmp_path: Path, seeded: None, clean_batches: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    for name, folder in (("LANDING", "landing"), ("NOTICES", "notices"), ("OUTBOX", "outbox"), ("TRACES", "traces")):
        monkeypatch.setenv(f"NS_{name}_DIR", str(tmp_path / folder))
    monkeypatch.setenv("NS_POLL_SECONDS", "0.05")
    settings = Settings.for_host("agent")
    admin = connect("admin")
    before = prod_fingerprint(admin)
    announced: list[str] = []

    async def scenario() -> None:
        stop = asyncio.Event()
        agent_task = asyncio.create_task(run_agent(settings, stop, arrivals=False, announce=announced.append))
        await asyncio.sleep(0.3)
        assert main(["chaos", "duplicates", "--ground-truth-dir", str(tmp_path / "truth")]) == 0  # the literal command
        deadline = time.monotonic() + 20
        while time.monotonic() < deadline:
            published = admin.execute("SELECT count(*) FROM prod.batch_ledger WHERE source = 'publish'").fetchone()
            if published and published[0]:
                break
            await asyncio.sleep(0.1)
        await asyncio.sleep(0.3)
        stop.set()
        await agent_task

    asyncio.run(scenario())

    after = prod_fingerprint(admin)
    assert after["prod.batch_ledger"][0] == before["prod.batch_ledger"][0] + 1
    assert after["prod.orders"][0] > before["prod.orders"][0]
    quarantined = admin.execute("SELECT count(*) FROM quarantine.order_rows WHERE reason = 'duplicate_key'").fetchone()
    assert quarantined is not None and quarantined[0] > 0
    reports = list((tmp_path / "traces" / "reports").glob("*.md"))
    assert len(reports) == 1 and "duplicate_keys" in reports[0].read_text(encoding="utf-8")
    assert any("published" in line for line in announced)
    run_ids = [p.stem for p in (tmp_path / "traces").glob("run-*.jsonl")]
    assert len(run_ids) == 1
    assert main(["verify-trace", run_ids[0], "--traces-dir", str(tmp_path / "traces")]) == 0


def test_the_run_command_handles_what_is_in_landing_and_exits(
    connect: Connect,
    tmp_path: Path,
    seeded: None,
    clean_batches: None,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    for name, folder in (("LANDING", "landing"), ("NOTICES", "notices"), ("OUTBOX", "outbox"), ("TRACES", "traces")):
        monkeypatch.setenv(f"NS_{name}_DIR", str(tmp_path / folder))
    monkeypatch.setenv("NS_POLL_SECONDS", "0.05")
    assert main(["chaos", "clean", "--ground-truth-dir", str(tmp_path / "truth")]) == 0
    capsys.readouterr()
    assert main(["run", "--once"]) == 0
    out = capsys.readouterr().out
    assert "published" in out and "watching" in out
    run_id = next((tmp_path / "traces").glob("run-*.jsonl")).stem
    assert main(["verify-trace", run_id, "--traces-dir", str(tmp_path / "traces")]) == 0
