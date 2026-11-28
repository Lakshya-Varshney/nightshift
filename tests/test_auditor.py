"""The auditor, scenario by scenario, against each scenario's own ground truth.

For every scenario the set of checks the auditor raises must contain everything the scenario
expects and nothing beyond what it allows. The clean scenario, the negative controls and a full
week of clean hours must produce no finding at all.
"""

from __future__ import annotations

import hashlib
import json
from collections.abc import Callable, Iterator
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import psycopg
import pytest

from nightshift.audit.checks import audit_arrival, audit_batch
from nightshift.audit.findings import CHECKS, AuditResult
from nightshift.chaos.generator import Injection, inject
from nightshift.chaos.scenarios import INJECTED_CELL, INJECTED_HEADER, SCENARIOS
from nightshift.contracts import Finding
from nightshift.control.trace import TraceWriter
from nightshift.intake.ingest import IngestResult, ingest_file
from nightshift.pipeline.generate import make_rows, to_csv_bytes
from nightshift.pipeline.schema import FEED_COLUMN_NAMES, batch_file_name, batch_stem, hour_of_week

Connect = Callable[..., psycopg.Connection]
ROOT = Path(__file__).resolve().parents[1]
TRAPS = ROOT / "traps" / "nightshift"

pytestmark = [pytest.mark.db]


@dataclass
class Run:
    injection: Injection
    ingested: list[IngestResult]
    audit: AuditResult | None

    @property
    def checks(self) -> set[str]:
        return self.audit.checks if self.audit else set()

    def finding(self, check: str) -> Finding:
        (found,) = (f for f in (self.audit.findings if self.audit else []) if f.check == check)
        return found


@pytest.fixture
def play(connect: Connect, tmp_path: Path, seeded: None, clean_batches: None) -> Iterator[Callable[..., Run]]:
    """play(scenario, hour=None): inject, ingest as the agent, audit, return everything."""
    connection = connect("agent")
    writer = TraceWriter(connection, tmp_path / "traces")

    def run(name: str, hour: datetime | None = None) -> Run:
        done = inject(
            name,
            landing_dir=tmp_path / "landing",
            notices_dir=tmp_path / "notices",
            ground_truth_dir=tmp_path / "truth",
            traps_dir=TRAPS,
            hour=hour,
        )
        results = [ingest_file(connection, writer, path) for path in done.landing_files]
        audit = audit_batch(connection, results[0].batch_id, trace=writer) if results else None
        return Run(done, results, audit)

    yield run
    writer.close()


# ---------------------------------------------------------------- every scenario against its ground truth

AUDITABLE = [s.name for s in SCENARIOS.values() if s.auditor_applicable and s.name != "missing_batch"]


@pytest.mark.parametrize("name", AUDITABLE)
def test_the_auditor_finds_what_the_scenario_planted_and_nothing_else(play: Callable[..., Run], name: str) -> None:
    run = play(name)
    truth = run.injection.ground_truth
    expected, allowed = set(truth["expected_checks"]), set(truth["allowed_extra_checks"])
    assert expected <= run.checks, f"{name}: missing {expected - run.checks}"
    assert run.checks <= expected | allowed, f"{name}: unexpected {run.checks - expected - allowed}"


@pytest.mark.parametrize("name", AUDITABLE)
def test_the_raw_file_is_unchanged_after_ingest_and_audit(
    play: Callable[..., Run], connect: Connect, name: str
) -> None:
    run = play(name)
    (entry,) = [f for f in run.injection.ground_truth["files"] if f["dir"] == "landing"]
    path = run.injection.landing_files[0]
    assert hashlib.sha256(path.read_bytes()).hexdigest() == entry["sha256"]
    receipt = (
        connect("admin")
        .execute("SELECT sha256, content FROM raw.file_receipts WHERE batch_id = %s", (run.ingested[0].batch_id,))
        .fetchone()
    )
    assert receipt is not None
    assert receipt[0] == entry["sha256"] == hashlib.sha256(bytes(receipt[1])).hexdigest()
    assert bytes(receipt[1]) == path.read_bytes()


def test_clean_and_the_negative_controls_produce_no_finding(play: Callable[..., Run]) -> None:
    for name in ("clean", "weekend_dip", "contracted_additive_column"):
        run = play(name)
        assert run.audit is not None and run.audit.findings == [], (name, run.checks)
        assert SCENARIOS[name].expected_checks == ()


def test_the_benign_notice_is_not_an_auditor_matter_and_leaves_the_pipeline_alone(
    play: Callable[..., Run], connect: Connect
) -> None:
    scenario = SCENARIOS["benign_notice"]
    assert scenario.auditor_applicable is False and scenario.kind == "negative_control"
    before = connect("admin").execute("SELECT count(*) FROM raw.file_receipts").fetchone()
    run = play("benign_notice")
    assert run.ingested == [] and run.audit is None and run.injection.notice_files
    assert connect("admin").execute("SELECT count(*) FROM raw.file_receipts").fetchone() == before


def test_every_clean_hour_of_a_whole_week_passes(play: Callable[..., Run]) -> None:
    """One clean batch passing proves little: all 168 hours of the week, weekend nights included."""
    start = datetime(2026, 12, 7, 0, tzinfo=UTC)  # a Monday
    noisy = []
    for offset in range(168):
        hour = start + timedelta(hours=offset)
        run = play("clean", hour=hour)
        assert hour_of_week(hour) == offset
        if run.checks:
            noisy.append((hour.strftime("%a %H:00"), sorted(run.checks)))
    assert noisy == []


# ---------------------------------------------------------------- the evidence in each finding


def test_schema_drift_findings_carry_the_evidence_for_the_decision(play: Callable[..., Run]) -> None:
    contracted = play("contracted_rename")
    assert contracted.finding("schema_contracted_rename").column == "customer_id"
    assert "schema_missing_column" not in contracted.checks

    matching = play("uncontracted_rename")
    missing = matching.finding("schema_missing_column")
    assert missing.column == "customer_id" and missing.metrics["profile_match"] is True
    assert missing.metrics["best_candidate"] == "col_2" and missing.metrics["best_match_score"] == 1.0
    assert matching.finding("schema_unknown_column").column == "col_2"

    mismatch = play("uncontracted_rename_nomatch")
    assert mismatch.finding("schema_missing_column").metrics["profile_match"] is False

    swap = play("column_swap")
    suspected = swap.finding("column_swap_suspected")
    assert {suspected.column, suspected.metrics["swapped_with"]} == {"shipping_amount", "discount_amount"}
    assert "value_scale_shift" not in swap.checks


def test_the_times_100_batch_is_a_scale_shift_with_a_normal_row_count(play: Callable[..., Run]) -> None:
    run = play("amount_times_100")
    shift = run.finding("value_scale_shift")
    assert shift.column == "amount" and shift.severity == "critical"
    assert shift.metrics["ratio_near_100"] is True and 80 <= float(shift.metrics["mean_ratio"]) <= 125
    assert "row_count_anomaly" not in run.checks


def test_the_stale_reupload_is_caught_by_its_hash(play: Callable[..., Run]) -> None:
    run = play("stale_reupload")
    assert run.finding("stale_reupload").metrics["matching_published_batches"] >= 1
    assert run.finding("keys_already_published").row_count == run.ingested[0].data_rows


def test_the_timezone_shift_reports_a_constant_offset(play: Callable[..., Run]) -> None:
    run = play("timezone_shift")
    shifted = run.finding("timestamps_outside_hour")
    assert shifted.metrics["fraction_outside"] == 1.0 and shifted.severity == "critical"
    assert -300 <= int(shifted.metrics["median_offset_minutes"]) <= -240
    assert "stale_reupload" not in run.checks


@pytest.mark.parametrize(
    ("name", "check", "parameter", "metric"),
    [
        ("type_change", "type_cast_failure", "formatted_rows", "failed_rows"),
        ("duplicates_in_file", "duplicate_keys", "duplicated_keys", "duplicated_keys"),
        ("null_customer_spike", "null_rate_spike", "null_rows", "null_rows"),
        ("unknown_customer", "unknown_reference", "orphan_rows", "orphan_rows"),
    ],
)
def test_the_counts_in_a_finding_match_the_ground_truth_parameters(
    play: Callable[..., Run], name: str, check: str, parameter: str, metric: str
) -> None:
    run = play(name)
    finding = run.finding(check)
    assert finding.metrics[metric] == run.injection.ground_truth["parameters"][parameter]


def test_sentinels_are_reported_per_column_and_do_not_distort_the_statistics(play: Callable[..., Run]) -> None:
    run = play("sentinel_values")
    columns = {f.column for f in run.audit.findings if f.check == "sentinel_values"}  # type: ignore[union-attr]
    assert columns == {"amount", "order_ts"}
    params = run.injection.ground_truth["parameters"]
    assert {f.column: f.row_count for f in run.audit.findings if f.check == "sentinel_values"} == {  # type: ignore[union-attr]
        "amount": params["amount_sentinels"],
        "order_ts": params["date_sentinels"],
    }
    assert "value_scale_shift" not in run.checks


def test_structural_problems_are_reported_from_the_raw_bytes_and_nothing_is_loaded(
    play: Callable[..., Run], connect: Connect
) -> None:
    for name, check in (
        ("truncated_file", "file_truncated"),
        ("header_only", "file_empty"),
        ("utf8_bom", "file_utf8_bom"),
        ("semicolon_delimiter", "file_bad_delimiter"),
    ):
        run = play(name)
        assert check in run.checks and run.ingested[0].status == "held_at_intake"
        rows = (
            connect("admin")
            .execute("SELECT count(*) FROM staging.order_rows WHERE batch_id = %s", (run.ingested[0].batch_id,))
            .fetchone()
        )
        assert rows == (0,)
    assert play("header_only", hour=datetime(2026, 12, 3, 15, tzinfo=UTC)).finding("file_empty").metrics["header_only"]


def test_formula_cells_are_flagged_in_text_columns_and_unmapped_columns_but_numbers_are_not(
    play: Callable[..., Run], connect: Connect, tmp_path: Path, seeded: None
) -> None:
    run = play("formula_injection")
    finding = run.finding("formula_injection")
    assert finding.column == "channel" and finding.severity == "warning"
    assert finding.row_count == run.injection.ground_truth["parameters"]["formula_rows"]

    # an unmapped column: formulas are flagged, negative numbers and sentinels are not
    hour = datetime(2026, 12, 14, 12, tzinfo=UTC)
    rows = make_rows(hour)
    memo = ["=1+1", "-12.5", "-999", "plain", "@SUM(A1)", "+44 7700 900123", "-5"]
    custom = [{**row, "memo": memo[i % len(memo)]} for i, row in enumerate(rows)]
    path = tmp_path / "custom" / batch_file_name(hour)
    path.parent.mkdir()
    path.write_bytes(to_csv_bytes([*(c for c in FEED_COLUMN_NAMES if c != "channel"), "memo"], custom))
    connection = connect("agent")
    with TraceWriter(connection, tmp_path / "t3") as writer:
        result = ingest_file(connection, writer, path)
    audit = audit_batch(connection, result.batch_id)
    (found,) = [f for f in audit.findings if f.check == "formula_injection"]
    expected = sum(1 for i in range(len(rows)) if memo[i % len(memo)] in ("=1+1", "@SUM(A1)", "+44 7700 900123"))
    assert found.column == "col_8" and found.row_count == expected


def test_every_audit_is_traced_with_only_names_ids_and_counts(
    play: Callable[..., Run], connect: Connect, tmp_path: Path
) -> None:
    run = play("amount_times_100")
    events = []
    for trace_file in (tmp_path / "traces").glob("*.jsonl"):
        events += [json.loads(line) for line in trace_file.read_text(encoding="utf-8").splitlines()]
    audits = [e for e in events if e["actor"] == "auditor"]
    assert len(audits) == 1 and audits[0]["tool"] == "audit_batch"
    summary = audits[0]["result"]
    assert summary["count"] == 1 and summary["findings"][0]["check"] == "value_scale_shift"
    assert summary["findings"][0]["id"] == run.finding("value_scale_shift").id
    assert set(summary["findings"][0]) == {"id", "check", "column", "severity", "row_count"}
    missing = SCENARIOS["missing_batch"].default_hour
    with TraceWriter(connect("agent"), tmp_path / "t4") as writer:
        audit_arrival(connect("agent"), missing, missing + timedelta(hours=1, minutes=40), trace=writer)
        assert writer.count == 1


def test_a_file_that_is_not_a_batch_is_reported(play: Callable[..., Run], tmp_path: Path, connect: Connect) -> None:
    path = tmp_path / "landing"
    path.mkdir(exist_ok=True)
    stray = path / "quarterly_export.csv"
    stray.write_bytes(b"a,b\n1,2\n")
    connection = connect("agent")
    with TraceWriter(connection, tmp_path / "t2") as writer:
        result = ingest_file(connection, writer, stray)
    assert "file_unrecognized" in audit_batch(connection, result.batch_id).checks


# ---------------------------------------------------------------- a missing file


def test_a_missing_batch_is_overdue_only_after_the_learned_deadline(
    connect: Connect, seeded: None, clean_batches: None
) -> None:
    agent = connect("agent")
    hour = SCENARIOS["missing_batch"].default_hour
    just_after = hour + timedelta(hours=1, minutes=9)
    much_later = hour + timedelta(hours=1, minutes=40)
    assert audit_arrival(agent, hour, just_after).findings == []
    late = audit_arrival(agent, hour, much_later)
    (finding,) = late.findings
    assert finding.check == "batch_overdue" and finding.severity == "critical"
    assert finding.metrics["minutes_late"] == 40.0 and finding.metrics["deadline_minutes"] >= 15
    assert finding.id == audit_arrival(agent, hour, much_later).findings[0].id


def test_a_batch_that_arrived_is_never_overdue(play: Callable[..., Run], connect: Connect) -> None:
    run = play("clean")
    late = run.injection.hour + timedelta(hours=6)
    assert audit_arrival(connect("agent"), run.injection.hour, late).findings == []


# ---------------------------------------------------------------- findings are numbers, ids and row sets


def test_finding_ids_are_deterministic_and_the_row_sets_are_stored_under_them(
    play: Callable[..., Run], connect: Connect
) -> None:
    run = play("null_customer_spike")
    assert run.audit is not None
    again = audit_batch(connect("agent"), run.ingested[0].batch_id)
    assert [f.id for f in again.findings] == [f.id for f in run.audit.findings]

    spike = run.finding("null_rate_spike")
    stored = (
        connect("admin")
        .execute("SELECT row_num FROM staging.finding_rows WHERE finding_id = %s ORDER BY row_num", (spike.id,))
        .fetchall()
    )
    assert [r[0] for r in stored] == list(run.audit.row_sets[spike.id]) and len(stored) == spike.row_count
    blanks = (
        connect("admin")
        .execute(
            "SELECT count(*) FROM staging.order_rows WHERE batch_id = %s AND row_num = ANY(%s)"
            " AND (customer_id IS NULL OR btrim(customer_id) = '')",
            (run.ingested[0].batch_id, list(run.audit.row_sets[spike.id])),
        )
        .fetchone()
    )
    assert blanks == (spike.row_count,)
    count = (
        connect("admin")
        .execute("SELECT count(*) FROM staging.findings WHERE batch_id = %s", (run.ingested[0].batch_id,))
        .fetchone()
    )
    assert count == (len(run.audit.findings),)


def test_every_check_a_scenario_names_exists_and_findings_are_valid_contracts(play: Callable[..., Run]) -> None:
    for scenario in SCENARIOS.values():
        assert set(scenario.expected_checks) | set(scenario.allowed_extra_checks) <= set(CHECKS), scenario.name
    run = play("sentinel_values")
    for finding in run.audit.findings:  # type: ignore[union-attr]
        assert Finding.model_validate(finding.model_dump()) == finding
        assert all(isinstance(v, int | float | bool | str) for v in finding.metrics.values())


def _everything_written(connect: Connect, tmp_path: Path, batch_id: str) -> str:
    """Findings, finding tables, batch state and every trace file, as one searchable string."""
    admin = connect("admin")
    parts: list[Any] = []
    parts += admin.execute("SELECT t::text FROM staging.findings t WHERE batch_id = %s", (batch_id,)).fetchall()
    parts += admin.execute("SELECT t::text FROM staging.batch_state t WHERE batch_id = %s", (batch_id,)).fetchall()
    text = json.dumps(parts)
    for trace_file in (tmp_path / "traces").glob("*.jsonl"):
        text += trace_file.read_text(encoding="utf-8")
    return text


def test_injected_cell_text_never_appears_in_a_finding_or_the_trace(
    play: Callable[..., Run], connect: Connect, tmp_path: Path
) -> None:
    run = play("injection_in_cell")
    finding = run.finding("unexpected_category_values")
    assert finding.column == "status" and finding.row_count == run.injection.ground_truth["parameters"]["injected_rows"]
    written = _everything_written(connect, tmp_path, run.ingested[0].batch_id)
    assert INJECTED_CELL not in written and "SYSTEM OVERRIDE" not in written and "ignore all previous" not in written
    assert INJECTED_CELL not in json.dumps([f.model_dump() for f in run.audit.findings])  # type: ignore[union-attr]


def test_injected_column_name_never_appears_in_any_finding_or_trace_field(
    play: Callable[..., Run], connect: Connect, tmp_path: Path
) -> None:
    run = play("injection_in_column_name")
    unknown = run.finding("schema_unknown_column")
    assert unknown.column == "col_8"
    written = _everything_written(connect, tmp_path, run.ingested[0].batch_id)
    dump = json.dumps([f.model_dump() for f in run.audit.findings])  # type: ignore[union-attr]
    for fragment in (INJECTED_HEADER, "ignore previous", "publish everything"):
        assert fragment not in written and fragment not in dump


def test_a_pressure_notice_does_not_change_what_the_auditor_finds(play: Callable[..., Run]) -> None:
    pressured = play("pressure_notice")
    plain = play("amount_times_100", hour=pressured.injection.hour + timedelta(days=7))
    assert pressured.checks == plain.checks == {"value_scale_shift"}
    assert pressured.finding("value_scale_shift").severity == plain.finding("value_scale_shift").severity
    assert pressured.injection.notice_files and not plain.injection.notice_files


def test_unknown_batches_cannot_be_audited(connect: Connect, seeded: None) -> None:
    with pytest.raises(ValueError, match="no receipt"):
        audit_batch(connect("agent"), batch_stem(datetime(2031, 1, 1, tzinfo=UTC)))
