from __future__ import annotations

import logging
import os
from dataclasses import dataclass

from alembic.config import Config
from alembic.script import ScriptDirectory
from sqlalchemy import Connection, create_engine, text
from sqlalchemy.exc import SQLAlchemyError

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class SchemaHeadStatus:
    expected_heads: frozenset[str]
    applied_heads: frozenset[str]

    @property
    def matches(self) -> bool:
        return bool(self.expected_heads) and self.expected_heads == self.applied_heads


def expected_schema_heads(config_path: str = "alembic.ini") -> frozenset[str]:
    script = ScriptDirectory.from_config(Config(config_path))
    return frozenset(script.get_heads())


def read_applied_schema_heads(connection: Connection) -> frozenset[str]:
    try:
        return frozenset(
            connection.execute(text("SELECT version_num FROM alembic_version")).scalars()
        )
    except SQLAlchemyError:
        return frozenset()


def get_schema_head_status(connection: Connection) -> SchemaHeadStatus:
    return SchemaHeadStatus(
        expected_heads=expected_schema_heads(),
        applied_heads=read_applied_schema_heads(connection),
    )


def main() -> int:
    database_url = os.getenv("APP_DATABASE_URL") or os.getenv("DATABASE_URL")
    if not database_url:
        logger.error("database schema check failed: database URL is not configured")
        return 2

    from app.db.database import build_connect_args

    engine = create_engine(
        database_url,
        pool_pre_ping=True,
        connect_args=build_connect_args(database_url, os.getenv("DB_SSLMODE", "require")),
    )
    try:
        with engine.connect() as connection:
            status = get_schema_head_status(connection)
    except SQLAlchemyError as exc:
        logger.error("database schema check failed: %s", type(exc).__name__)
        return 1
    finally:
        engine.dispose()

    log = logger.info if status.matches else logger.error
    log(
        "database schema heads expected=%s applied=%s",
        sorted(status.expected_heads),
        sorted(status.applied_heads),
    )
    return 0 if status.matches else 1


if __name__ == "__main__":
    raise SystemExit(main())
