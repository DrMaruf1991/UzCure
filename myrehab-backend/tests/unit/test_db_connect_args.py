"""DB connect_args resilience (UAT audit P2).

Root gap: only `sslmode` was set, so a dead Postgres host hung the connect until
the OS TCP timeout, and half-open connections were caught only at pool checkout.
build_connect_args adds a libpq connect_timeout + TCP keepalives for Postgres,
and stays empty for SQLite (tests). Pinned here.
"""

from __future__ import annotations

from app.db.database import build_connect_args


def test_postgres_gets_connect_timeout_and_keepalives():
    args = build_connect_args("postgresql://u:p@host/db", "require")
    assert args["connect_timeout"] == "10"
    assert args["keepalives"] == "1"
    assert args["keepalives_idle"] == "30"
    assert args["keepalives_interval"] == "10"
    assert args["keepalives_count"] == "3"
    assert args["sslmode"] == "require"  # existing behavior preserved


def test_postgresql_scheme_variants_covered():
    for url in ("postgresql://x/db", "postgresql+psycopg2://x/db"):
        assert "connect_timeout" in build_connect_args(url, "require")


def test_sqlite_gets_no_args():
    assert build_connect_args("sqlite:///test.db", "require") == {}


def test_no_statement_timeout_set_here():
    # Deliberately absent: this engine also runs migrations/seeds; a blind
    # statement_timeout could abort a legitimate long DDL/seed.
    assert "options" not in build_connect_args("postgresql://x/db", "require")
    assert "statement_timeout" not in build_connect_args("postgresql://x/db", "require")
