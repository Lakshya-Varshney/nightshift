"""Contract changes by a person: turn an escalated rename into a contracted one.

The agent maps a renamed column on the fast path only when `meta.column_aliases` lists the rename (the upstream team agreed
in advance). That table is read-only for the agent. When a batch arrives with a rename nobody agreed, the agent holds it and
escalates; a person who has asked the upstream team can add the alias here, and the next file with that header is a fast path.

Everything checkable is checked inside the database by `control.add_column_alias` (db/init/09_contract.sql): the alias must be
a header of the raw file of that batch, loaded as an unknown column, with the canonical column missing and both auditor
findings present. This module only calls it, lists what is eligible, and writes the trace event (actor `control`).

Header names come from a file an outsider wrote, so they are printed only if they are plain identifiers.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import psycopg

from nightshift.control.trace import TraceWriter

IDENTIFIER = re.compile(r"^[a-z_][a-z0-9_]{0,62}$")


class ContractRefused(Exception):
    """The database refused the change. The message is the database's own reason."""


@dataclass(frozen=True)
class Candidate:
    batch_id: str
    alias: str | None
    """The header that was loaded as an unknown column, or None when it is not a plain identifier (so it cannot be an alias)."""
    unknown_column: str
    missing_column: str


def _header(content: bytes) -> list[str] | None:
    try:
        text = content.decode("utf-8")
    except UnicodeDecodeError:
        return None
    first = text.replace("\r", "").split("\n", 1)[0].replace("﻿", "")
    return first.split(",")


def candidates(connection: psycopg.Connection) -> list[Candidate]:
    """Batches where the auditor saw an unknown column and a missing catalog column: a possible rename, not yet contracted."""
    known = {row[0] for row in connection.execute("SELECT alias FROM meta.column_aliases").fetchall()}
    unknown = connection.execute(
        "SELECT f.batch_id, f.column_name, r.content FROM staging.findings f JOIN raw.file_receipts r USING (batch_id)"
        " WHERE f.check_name = 'schema_unknown_column' ORDER BY f.batch_id, f.column_name"
    ).fetchall()
    missing: dict[str, list[str]] = {}
    for batch, column in connection.execute(
        "SELECT batch_id, column_name FROM staging.findings WHERE check_name = 'schema_missing_column'"
        " ORDER BY batch_id, column_name"
    ).fetchall():
        missing.setdefault(batch, []).append(column)
    found: list[Candidate] = []
    for batch, column, content in unknown:
        names = _header(bytes(content))
        match = re.fullmatch(r"col_([0-9]+)", column or "")
        alias = None
        if names is not None and match and 0 < int(match.group(1)) <= len(names):
            name = names[int(match.group(1)) - 1]
            alias = name if IDENTIFIER.fullmatch(name) and name not in known else None
        for canonical in missing.get(batch, []):
            found.append(Candidate(batch, alias, column, canonical))
    return found


def aliases(connection: psycopg.Connection) -> list[tuple[str, str, str, str]]:
    """(alias, canonical, agreed_on, note) for the feed, oldest first."""
    rows = connection.execute(
        "SELECT alias, canonical, agreed_on::text, note FROM meta.column_aliases ORDER BY agreed_on, alias"
    ).fetchall()
    return [(r[0], r[1], r[2], r[3]) for r in rows]


def add_alias(
    connection: psycopg.Connection,
    traces_dir: Path,
    *,
    batch: str,
    alias: str,
    canonical: str,
    by: str,
    note: str = "",
) -> dict[str, Any]:
    """Ask the database to add the alias. Traces the change, or the refusal, and raises ContractRefused on a refusal."""
    args = {"batch_id": batch, "alias": alias, "canonical": canonical, "approved_by": by}
    with TraceWriter(connection, traces_dir) as trace:
        try:
            connection.execute(
                "SELECT control.add_column_alias(%s, %s, %s, %s, %s)", (batch, alias, canonical, by, note)
            )
        except psycopg.Error as error:
            reason = (error.diag.message_primary or str(error)).strip()
            trace.append(
                actor="control", saw=f"{by} asked to contract {alias} as {canonical} from batch {batch}",
                decided="the database refused", tool="contract_alias_refused", args=args,
                result={"reason": reason}, outcome="denied",
            )  # fmt: skip
            raise ContractRefused(reason) from error
        event = trace.append(
            actor="control", saw=f"{by} approved {alias} as {canonical}, seen in batch {batch}",
            decided="added to meta.column_aliases: the next file with this header is a fast-path repair",
            tool="contract_alias_added", args=args, result={"table": "orders"}, outcome="ok",
        )  # fmt: skip
    return {"alias": alias, "canonical": canonical, "event": event.id}
