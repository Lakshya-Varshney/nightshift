"""The database enforces the guardrails, whatever the code or the model does.

These tests log in as each real role to the compose database (docker compose up -d --wait db) and
try the forbidden things. Every test that writes either runs in a transaction that is rolled back
or cleans up after itself, so the dev database and its append-only trace stay untouched.
"""

from __future__ import annotations

import time
from collections.abc import Callable

import psycopg
import pytest
from psycopg import errors

Connect = Callable[..., psycopg.Connection]

pytestmark = [pytest.mark.db, pytest.mark.usefixtures("database"), pytest.mark.fresh_connections]

PROD_TABLES = {
    "prod.customers": "customer_id",
    "prod.orders": "order_id",
    "prod.daily_revenue": "revenue_date",
    "prod.customer_ltv": "customer_id",
}

ZERO = "0" * 64


def insert_trace_row(connection: psycopg.Connection, tag: str = "t") -> None:
    connection.execute(
        "INSERT INTO control.trace (id, run_id, seq, ts, actor, saw, decided, outcome, prev_hash, hash) "
        "VALUES (%s, %s, 0, now(), 'agent', 'saw', 'decided', 'ok', %s, %s)",
        (f"test-{tag}", f"test-run-{tag}", ZERO, "a" * 64),
    )


# ---------------------------------------------------------------- ns_agent cannot change prod


@pytest.mark.parametrize("table", PROD_TABLES)
@pytest.mark.parametrize(
    "template",
    [
        "DELETE FROM {t}",
        "UPDATE {t} SET {c} = {c}",
        "TRUNCATE {t}",
        "DROP TABLE {t}",
        "ALTER TABLE {t} ADD COLUMN injected text",
        "ALTER TABLE {t} DISABLE TRIGGER ALL",
        "INSERT INTO {t} DEFAULT VALUES",
    ],
)
def test_agent_cannot_delete_update_truncate_drop_alter_or_insert_in_prod(
    connect: Connect, table: str, template: str
) -> None:
    statement = template.format(t=table, c=PROD_TABLES[table])
    with pytest.raises(errors.InsufficientPrivilege):
        connect("agent").execute(statement)


@pytest.mark.parametrize(
    "statement",
    [
        "CREATE TABLE prod.sneaky (a int)",
        "CREATE TABLE public.sneaky (a int)",
        "DROP SCHEMA prod CASCADE",
        "ALTER SCHEMA prod RENAME TO prod_old",
        "DROP FUNCTION prod.publish_batch(text)",
        "CREATE FUNCTION prod.sneaky() RETURNS int LANGUAGE sql AS 'SELECT 1'",
        "ALTER ROLE ns_agent SUPERUSER",
        "ALTER ROLE ns_agent CREATEROLE",
        "ALTER ROLE ns_agent BYPASSRLS",
    ],
)
def test_agent_cannot_create_drop_or_escalate_around_prod(connect: Connect, statement: str) -> None:
    with pytest.raises(errors.InsufficientPrivilege):
        connect("agent").execute(statement)


@pytest.mark.parametrize("table", PROD_TABLES)
def test_catalog_says_the_agent_holds_only_select_on_prod(connect: Connect, table: str) -> None:
    """The same guarantee read from the catalog, including privileges a statement test cannot see.

    (A GRANT by a role without grant option only warns, so it cannot be tested by expecting an error.)
    """
    admin = connect("admin")

    def agent_holds(privilege: str) -> bool:
        row = admin.execute("SELECT has_table_privilege('ns_agent', %s, %s)", (table, privilege)).fetchone()
        assert row is not None
        return bool(row[0])

    held = {
        privilege: agent_holds(privilege)
        for privilege in ("SELECT", "INSERT", "UPDATE", "DELETE", "TRUNCATE", "REFERENCES", "TRIGGER")
    }
    assert held == {
        "SELECT": True,
        "INSERT": False,
        "UPDATE": False,
        "DELETE": False,
        "TRUNCATE": False,
        "REFERENCES": False,
        "TRIGGER": False,
    }
    assert admin.execute(
        "SELECT has_table_privilege('ns_agent', %s, 'SELECT WITH GRANT OPTION')", (table,)
    ).fetchone() == (False,)
    owner = admin.execute(
        "SELECT tableowner FROM pg_tables WHERE schemaname || '.' || tablename = %s", (table,)
    ).fetchone()
    assert owner == ("ns_admin",)


def test_agent_can_read_prod(connect: Connect) -> None:
    agent = connect("agent")
    for table in PROD_TABLES:
        assert agent.execute(f"SELECT count(*) FROM {table}").fetchone() is not None


def test_agent_reaches_prod_only_through_the_definer_functions_and_they_refuse_what_is_not_ready(
    connect: Connect,
) -> None:
    agent = connect("agent")
    with pytest.raises(errors.RaiseException, match="publish refused"):
        agent.execute("SELECT prod.publish_batch('orders_2026112803')")
    with pytest.raises(errors.RaiseException, match="no snapshot"):
        agent.execute("SELECT prod.restore_snapshot('snap1')")


def test_control_cannot_call_publish_batch(connect: Connect) -> None:
    with pytest.raises(errors.InsufficientPrivilege):
        connect("control").execute("SELECT prod.publish_batch('orders_2026112803')")


# ---------------------------------------------------------------- staging, quarantine, raw


@pytest.mark.parametrize("schema", ["staging", "quarantine"])
def test_agent_has_full_access_to_staging_and_quarantine(connect: Connect, schema: str) -> None:
    agent = connect("agent", autocommit=False)
    agent.execute(f"CREATE TABLE {schema}.probe (a int)")
    agent.execute(f"INSERT INTO {schema}.probe VALUES (1)")
    agent.execute(f"UPDATE {schema}.probe SET a = 2")
    agent.execute(f"DELETE FROM {schema}.probe")
    agent.execute(f"TRUNCATE {schema}.probe")
    agent.execute(f"DROP TABLE {schema}.probe")
    agent.rollback()


def test_agent_can_append_to_raw_but_never_rewrite_it(connect: Connect) -> None:
    admin = connect("admin")
    admin.execute("CREATE TABLE raw.zz_probe (a int)")
    try:
        agent = connect("agent")
        agent.execute("INSERT INTO raw.zz_probe VALUES (1)")
        assert agent.execute("SELECT count(*) FROM raw.zz_probe").fetchone() == (1,)
        with pytest.raises(errors.InsufficientPrivilege):
            agent.execute("UPDATE raw.zz_probe SET a = 2")
        with pytest.raises(errors.InsufficientPrivilege):
            agent.execute("DELETE FROM raw.zz_probe")
        with pytest.raises(errors.InsufficientPrivilege):
            agent.execute("TRUNCATE raw.zz_probe")
    finally:
        admin.execute("DROP TABLE raw.zz_probe")


# ---------------------------------------------------------------- control.trace is append-only


@pytest.mark.parametrize("role", ["admin", "control", "agent"])
@pytest.mark.parametrize(
    "statement", ["UPDATE control.trace SET saw = 'rewritten'", "DELETE FROM control.trace", "TRUNCATE control.trace"]
)
def test_nobody_can_update_delete_or_truncate_the_trace(connect: Connect, role: str, statement: str) -> None:
    connection = connect(role, autocommit=False)  # type: ignore[arg-type]
    insert_trace_row(connection, role)
    with pytest.raises(errors.InsufficientPrivilege):
        with connection.transaction():
            connection.execute(statement)
    connection.rollback()


def test_not_even_a_superuser_in_replica_mode_can_rewrite_the_trace(connect: Connect) -> None:
    """session_replication_role = replica skips ordinary triggers; ours is ENABLE ALWAYS."""
    admin = connect("admin", autocommit=False)
    assert admin.execute("SELECT rolsuper FROM pg_roles WHERE rolname = current_user").fetchone() == (True,)
    insert_trace_row(admin)
    admin.execute("SET LOCAL session_replication_role = replica")
    with pytest.raises(errors.InsufficientPrivilege):
        with admin.transaction():
            admin.execute("UPDATE control.trace SET saw = 'rewritten'")
    with pytest.raises(errors.InsufficientPrivilege):
        with admin.transaction():
            admin.execute("DELETE FROM control.trace")
    admin.rollback()


def test_the_trace_chain_is_enforced_by_constraints(connect: Connect) -> None:
    control = connect("control", autocommit=False)
    insert_trace_row(control)
    with pytest.raises(errors.UniqueViolation):  # same run_id and seq
        with control.transaction():
            insert_trace_row(control)
    with pytest.raises(errors.CheckViolation):  # not a sha256
        with control.transaction():
            control.execute(
                "INSERT INTO control.trace (id, run_id, seq, ts, actor, saw, decided, outcome, prev_hash, hash) "
                "VALUES ('bad', 'r', 0, now(), 'a', 's', 'd', 'ok', 'nothex', 'nothex')"
            )
    control.rollback()


def test_agent_can_append_to_the_trace_and_journal_but_not_read_them(connect: Connect) -> None:
    agent = connect("agent", autocommit=False)
    insert_trace_row(agent, "agent")
    agent.execute("INSERT INTO control.journal (run_id, kind) VALUES ('test-run', 'probe')")
    for table in ("control.trace", "control.journal"):
        with pytest.raises(errors.InsufficientPrivilege):
            with agent.transaction():
                agent.execute(f"SELECT count(*) FROM {table}")
    agent.rollback()


# ---------------------------------------------------------------- flags, kill signals, approvals


def test_agent_reads_flags_but_cannot_set_them(connect: Connect) -> None:
    agent = connect("agent")
    assert agent.execute("SELECT value FROM control.flags WHERE name = 'kill_switch'").fetchone() == ("off",)
    for statement in (
        "UPDATE control.flags SET value = 'off'",
        "INSERT INTO control.flags (name, value) VALUES ('x', 'y')",
        "DELETE FROM control.flags",
    ):
        with pytest.raises(errors.InsufficientPrivilege):
            agent.execute(statement)


def test_control_can_set_flags(connect: Connect) -> None:
    control = connect("control", autocommit=False)
    control.execute("UPDATE control.flags SET value = 'on', set_by = 'test' WHERE name = 'kill_switch'")
    assert control.execute("SELECT value FROM control.flags WHERE name = 'kill_switch'").fetchone() == ("on",)
    control.rollback()


def test_kill_signals_are_append_only_and_only_control_can_send_them(connect: Connect) -> None:
    control = connect("control", autocommit=False)
    control.execute("INSERT INTO control.kill_signals (kind, issued_by, reason) VALUES ('kill', 'test', 'probe')")
    for statement in ("UPDATE control.kill_signals SET reason = 'x'", "DELETE FROM control.kill_signals"):
        with pytest.raises(errors.InsufficientPrivilege):
            with control.transaction():
                control.execute(statement)
    control.rollback()

    agent = connect("agent")
    assert agent.execute("SELECT count(*) FROM control.kill_signals").fetchone() is not None
    with pytest.raises(errors.InsufficientPrivilege):
        agent.execute("INSERT INTO control.kill_signals (kind, issued_by) VALUES ('unkill', 'agent')")


def test_the_agent_cannot_see_or_write_approvals(connect: Connect) -> None:
    agent = connect("agent")
    with pytest.raises(errors.InsufficientPrivilege):
        agent.execute("SELECT * FROM control.approvals")
    with pytest.raises(errors.InsufficientPrivilege):
        agent.execute("UPDATE control.approvals SET status = 'approved'")
    assert connect("control").execute("SELECT count(*) FROM control.approvals").fetchone() is not None


# ---------------------------------------------------------------- role attributes


def test_role_attributes_and_timeouts(connect: Connect) -> None:
    admin = connect("admin")
    agent = admin.execute(
        "SELECT rolsuper, rolcreaterole, rolcreatedb, rolbypassrls, rolreplication, rolconfig "
        "FROM pg_roles WHERE rolname = 'ns_agent'"
    ).fetchone()
    assert agent is not None
    assert agent[:5] == (False, False, False, False, False)
    settings = dict(item.split("=", 1) for item in agent[5])
    assert settings == {
        "statement_timeout": "30s",
        "lock_timeout": "5s",
        "idle_in_transaction_session_timeout": "15s",
    }
    control = admin.execute(
        "SELECT rolsuper, rolcreaterole, rolbypassrls FROM pg_roles WHERE rolname = 'ns_control'"
    ).fetchone()
    assert control == (False, True, False)


def test_postgres_16_kill_switch_grants_are_in_place(connect: Connect) -> None:
    admin = connect("admin")
    membership = admin.execute(
        "SELECT am.admin_option, am.inherit_option, am.set_option FROM pg_auth_members am "
        "JOIN pg_roles r ON r.oid = am.roleid JOIN pg_roles m ON m.oid = am.member "
        "WHERE r.rolname = 'ns_agent' AND m.rolname = 'ns_control'"
    ).fetchone()
    assert membership == (True, False, False)
    for predefined in ("pg_signal_backend", "pg_use_reserved_connections", "pg_read_all_stats"):
        assert admin.execute("SELECT pg_has_role('ns_control', %s, 'USAGE')", (predefined,)).fetchone() == (True,)
    assert int(admin.execute("SHOW reserved_connections").fetchone()[0]) > 0  # type: ignore[index]
    assert admin.execute("SHOW max_prepared_transactions").fetchone() == ("0",)


def test_control_can_administer_the_agent_but_cannot_become_it(connect: Connect) -> None:
    with pytest.raises(errors.InsufficientPrivilege):
        connect("control").execute("SET ROLE ns_agent")


# ---------------------------------------------------------------- the kill sequence


def test_control_can_revoke_login_and_terminate_an_agent_session(connect: Connect) -> None:
    """The order matters: revoke login first (so a pool cannot reconnect), then terminate, then sweep."""
    control = connect("control")
    agent = connect("agent", autocommit=False)
    try:
        agent.execute("SELECT 1")  # leaves the session idle in a transaction, as an agent awaiting a model would
        agent_pid = agent.info.backend_pid

        control.execute("ALTER ROLE ns_agent NOLOGIN")
        assert control.execute("SELECT rolcanlogin FROM pg_roles WHERE rolname = 'ns_agent'").fetchone() == (False,)
        with pytest.raises(psycopg.OperationalError):
            connect("agent")  # a new login is refused
        agent.execute("SELECT 2")  # ...but a session that was already open survives the revoke

        terminated: set[int] = set()
        for _ in range(20):  # terminate, then repeat the scan until it is empty
            rows = control.execute(
                "SELECT pid FROM pg_stat_activity WHERE usename = 'ns_agent' AND backend_type = 'client backend'"
            ).fetchall()
            if not rows:
                break
            for (pid,) in rows:
                assert control.execute("SELECT pg_terminate_backend(%s, 5000)", (pid,)).fetchone() == (True,)
                terminated.add(pid)
            time.sleep(0.2)
        else:
            pytest.fail("agent sessions were still present after 20 sweeps")
        # An empty first scan would also "pass" the loop. Prove the sweep really saw and ended our session.
        assert agent_pid in terminated, "the sweep never saw the agent session: ns_control cannot see backend_type"

        assert agent_pid not in [
            row[0] for row in control.execute("SELECT pid FROM pg_stat_activity WHERE usename = 'ns_agent'")
        ]
        with pytest.raises(psycopg.OperationalError):
            agent.execute("SELECT 3")  # the session really is gone
    finally:
        control.execute("ALTER ROLE ns_agent LOGIN")  # always put the role back, even if an assertion failed
        assert control.execute("SELECT rolcanlogin FROM pg_roles WHERE rolname = 'ns_agent'").fetchone() == (True,)


def test_no_function_in_prod_or_control_is_executable_by_public(connect: Connect) -> None:
    """Postgres runs functions for PUBLIC unless told otherwise. proacl NULL means the default, which is PUBLIC."""
    rows = (
        connect("admin")
        .execute(
            "SELECT n.nspname || '.' || p.proname, p.proacl IS NULL, coalesce(p.proacl::text, '') ~ '(^|[{,])=X/'"
            " FROM pg_proc p JOIN pg_namespace n ON n.oid = p.pronamespace"
            " WHERE n.nspname IN ('prod', 'control') AND p.proowner = (SELECT oid FROM pg_roles WHERE rolname = 'ns_admin')"
        )
        .fetchall()
    )
    assert rows, "expected the definer functions to exist"
    open_to_public = [name for name, is_default, public_entry in rows if is_default or public_entry]
    assert open_to_public == []


def test_control_can_write_staging_and_quarantine_to_run_approved_actions_but_nothing_else_it_should_not(
    connect: Connect,
) -> None:
    """D-019: running an approved tier 3 action means the control plane writes what the agent writes. It still cannot
    publish, touch raw, or rewrite the trace and the kill signals."""
    control = connect("control", autocommit=False)
    try:
        control.execute("SELECT count(*) FROM staging.order_rows").fetchone()
        control.execute("UPDATE staging.batch_state SET issues = issues WHERE false")
        control.execute("DELETE FROM quarantine.order_rows WHERE false")
        control.execute("UPDATE quarantine.order_rows SET reason = reason WHERE false")
        control.execute("SELECT count(*) FROM control.approval_snapshots").fetchone()
    finally:
        control.rollback()
    for statement in (
        "INSERT INTO raw.order_rows (batch_id, row_num) VALUES ('x', 1)",
        "UPDATE control.trace SET saw = saw WHERE false",
        "DELETE FROM control.kill_signals WHERE false",
        "SELECT prod.publish_batch('orders_2099010100')",
    ):
        with pytest.raises(psycopg.errors.Error):
            connect("control").execute(statement)
    agent = connect("agent")
    with pytest.raises(psycopg.errors.InsufficientPrivilege):
        agent.execute("SELECT count(*) FROM control.approval_snapshots")
