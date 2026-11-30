"""A person's verdict on an incident: false alarm, confirmed, or wrong repair.

Detection tools get better when someone says "that alert was noise". NightShift records the verdict as a trace event written by
the control plane (actor `control`, tool `incident_feedback`), which the agent cannot write. It is evidence for people only:

* it appears in the morning report next to the incident;
* `python -m nightshift rules` leaves a flagged incident out of the candidates;
* it changes no threshold, baseline, rule, tier or budget, and nothing in the agent reads it. A person who wants a rule or a
  threshold changed edits the code or the `meta` rows, as before.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import psycopg

from nightshift.control.trace import TraceWriter

VERDICTS = ("false_alarm", "confirmed", "wrong_repair")
MEANING = {
    "false_alarm": "there was no real problem: the agent should not have raised or acted on this",
    "confirmed": "the problem was real and the agent's response was right",
    "wrong_repair": "the problem was real but the repair was not what the team wanted",
}


class FeedbackRefused(Exception):
    pass


def record(
    connection: psycopg.Connection, traces_dir: Path, *, incident_id: str, verdict: str, by: str, note: str = ""
) -> dict[str, Any]:
    """Write one `incident_feedback` event for the newest run that has this incident. Raises FeedbackRefused."""
    if verdict not in VERDICTS:
        raise FeedbackRefused(f"verdict must be one of {', '.join(VERDICTS)}")
    if not by.strip() or len(by) > 80:
        raise FeedbackRefused("say who gave the verdict (1 to 80 characters)")
    if len(note) > 200:
        raise FeedbackRefused("the note may be at most 200 characters")
    found = connection.execute(
        "SELECT run_id FROM control.trace WHERE incident_id = %s ORDER BY ts DESC, seq DESC LIMIT 1", (incident_id,)
    ).fetchone()
    if found is None:
        raise FeedbackRefused(f"no trace event names the incident {incident_id!r}")
    run_id = str(found[0])
    with TraceWriter(connection, traces_dir) as trace:
        event = trace.append(
            actor="control", saw=f"{by} gave a verdict on incident {incident_id} of run {run_id}",
            decided=f"recorded as {verdict}: {MEANING[verdict]}; it changes nothing the agent does",
            tool="incident_feedback", incident_id=incident_id,
            args={"incident_id": incident_id, "run_id": run_id, "verdict": verdict, "by": by.strip(), "note": note},
            result={"recorded": True}, outcome="ok",
        )  # fmt: skip
    return {"event": event.id, "run_id": run_id, "verdict": verdict}


def recent(connection: psycopg.Connection, limit: int = 20) -> list[dict[str, Any]]:
    rows = connection.execute(
        "SELECT ts, args FROM control.trace WHERE tool = 'incident_feedback' ORDER BY ts DESC LIMIT %s", (limit,)
    ).fetchall()
    return [{"ts": ts, **(args or {})} for ts, args in rows]
