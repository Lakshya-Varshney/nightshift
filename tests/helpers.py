"""Shared test helpers: stage a chaos scenario as a loaded batch, ready for actions and SQL tests."""

from __future__ import annotations

import json
from collections.abc import Callable
from datetime import UTC, datetime
from decimal import Decimal
from pathlib import Path

import psycopg

from nightshift.agent.verifier import raw_file_totals
from nightshift.chaos.generator import inject
from nightshift.control.trace import TraceWriter
from nightshift.intake.ingest import ingest_file

Connect = Callable[..., psycopg.Connection]
TRAPS = Path(__file__).resolve().parents[1] / "traps" / "nightshift"
HOUR = datetime(2026, 12, 15, 11, tzinfo=UTC)


class Staged:
    def __init__(self, connect: Connect, tmp_path: Path, hour: datetime = HOUR, scenario: str = "clean") -> None:
        self.agent = connect("agent")
        self.admin = connect("admin")
        done = inject(
            scenario, landing_dir=tmp_path / "l", notices_dir=tmp_path / "n", ground_truth_dir=tmp_path / "t",
            traps_dir=TRAPS, hour=hour,
        )  # fmt: skip
        with TraceWriter(connect("agent"), tmp_path / "traces") as trace:
            self.result = ingest_file(self.agent, trace, done.landing_files[0])
        self.batch_id = self.result.batch_id
        self.raw_rows, self.raw_sum = raw_file_totals(done.landing_files[0].read_bytes())

    def verify(self, findings: int = 0, raw_rows: int | None = None, raw_sum: Decimal | None = None) -> bool:
        row = self.agent.execute(
            "SELECT prod.record_verification(%s, %s, %s, %s, %s::jsonb)",
            (
                self.batch_id, findings, self.raw_rows if raw_rows is None else raw_rows,
                self.raw_sum if raw_sum is None else raw_sum, json.dumps({}),
            ),
        ).fetchone()  # fmt: skip
        assert row is not None
        return bool(row[0])

    def snapshot(self) -> str:
        row = self.agent.execute("SELECT prod.take_snapshot(%s)", (self.batch_id,)).fetchone()
        assert row is not None
        return str(row[0])

    def publish(self) -> None:
        self.agent.execute("SELECT prod.publish_batch(%s)", (self.batch_id,))
