"""Closed-period protection (CLAUDE.md section 6, D-028): a batch for a day past the provisional window is held for a human."""

from __future__ import annotations

from datetime import UTC, datetime
from pathlib import Path

import pytest

from helpers import Connect
from nightshift.audit.checks import PROVISIONAL_DAYS, audit_batch
from nightshift.control.trace import verify_file
from test_end_to_end import Rig

pytestmark = [pytest.mark.db]

CLOSED_HOUR = datetime(2026, 11, 12, 10, tzinfo=UTC)  # before the 14 days of history: no batch exists for it
RECENT_HOUR = datetime(2026, 11, 30, 10, tzinfo=UTC)  # after the newest published day: today's work


def test_a_batch_for_a_closed_day_is_held_and_escalated_with_no_model_and_no_prod_change(
    connect: Connect, tmp_path: Path, seeded: None, clean_batches: None
) -> None:
    rig = Rig(connect, tmp_path)
    landed = rig.land("clean", hour=CLOSED_HOUR)
    before = rig.prod()
    outcome = rig.process(landed.landing_files[0])
    assert outcome.result == "escalated" and rig.prod() == before
    events = rig.events()
    assert not any(e.tool == "chat_completion" for e in events), "a closed day is decided by a rule, not a model"
    finding = next(e for e in events if e.tool == "audit_batch")
    assert "closed_period" in str(finding.result)
    assert [e.tool for e in events if e.tool in ("hold_batch", "escalate")] == ["hold_batch", "escalate"]
    assert not any(e.tool == "publish_batch" for e in events)
    escalation = next(e for e in events if e.tool == "escalate")
    assert "closed day" in escalation.args["reason"], "the escalation says why: a closed day"
    assert verify_file(rig.agent.trace.path).ok


def test_a_batch_for_today_is_not_treated_as_closed(
    connect: Connect, tmp_path: Path, seeded: None, clean_batches: None
) -> None:
    rig = Rig(connect, tmp_path)
    landed = rig.land("clean", hour=RECENT_HOUR)
    outcome = rig.process(landed.landing_files[0])
    assert outcome.result == "published"
    audit = audit_batch(rig.admin, outcome.batch_id, persist=False)
    assert not any(f.check == "closed_period" for f in audit.findings)


def test_the_window_is_two_days() -> None:
    assert PROVISIONAL_DAYS == 2
