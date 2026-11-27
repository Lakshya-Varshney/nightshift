"""Shared fixtures. Database tests connect as each real role to the compose database."""

from __future__ import annotations

from collections.abc import Callable

import psycopg
import pytest

from nightshift.config import Role, Settings

Connect = Callable[..., psycopg.Connection]


@pytest.fixture(scope="session")
def database() -> None:
    """Skip database tests, with the fix in the message, when Postgres is not up."""
    try:
        psycopg.connect(Settings.for_host("admin").db.conninfo(), connect_timeout=3).close()
    except psycopg.OperationalError as error:
        pytest.skip(f"database not reachable ({str(error).strip()}); run: docker compose up -d --wait db")


@pytest.fixture
def connect() -> Callable[..., psycopg.Connection]:
    """connect(role, autocommit=True) opens a connection as ns_admin, ns_agent or ns_control."""
    opened: list[psycopg.Connection] = []

    def _connect(role: Role, *, autocommit: bool = True) -> psycopg.Connection:
        settings = Settings.for_host(role)
        connection = psycopg.connect(settings.db.conninfo(), connect_timeout=5, autocommit=autocommit)
        opened.append(connection)
        return connection

    yield _connect
    for connection in opened:
        if not connection.closed:
            connection.close()
