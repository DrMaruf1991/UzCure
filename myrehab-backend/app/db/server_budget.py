"""The two connection-budget inputs only the running server knows (A-DB-2).

`python -m app.db.server_budget` prints them as shell exports. start.sh and
start-mobile.sh eval the output before the server starts, so
compute_pool_budget(), and the in-flight ceiling derived from it
(worker._max_inflight), size every pool from the server's truth.

The reserve was a hand-set number (DB_SERVER_RESERVED_CONNECTIONS), absent in
production, so pools were sized as if all 50 slots were usable while 15 are
not (memory pg-connection-ceiling). Never fatal: when the server cannot be
read, nothing is printed and the configured values stand.
"""

from __future__ import annotations

import os
import sys

from sqlalchemy import create_engine
from sqlalchemy.engine import make_url

from app.db.database import read_server_connection_capacity


def server_budget_inputs(connection, runtime_role: str | None) -> dict[str, int]:
    capacity = read_server_connection_capacity(connection, runtime_role)
    return {
        "DB_MAX_CONNECTIONS": int(capacity["maximum"]),
        # superuser_reserved_connections, plus reserved_connections unless the
        # runtime role holds pg_use_reserved_connections.
        "DB_SERVER_RESERVED_CONNECTIONS": int(capacity["inaccessible_reserved_connections"]),
    }


def main() -> int:
    url = os.environ.get("APP_DATABASE_URL") or os.environ.get("DATABASE_URL") or ""
    try:
        if make_url(url).get_backend_name() != "postgresql":
            return 0
        engine = create_engine(url, pool_pre_ping=True)
        try:
            with engine.connect() as connection:
                inputs = server_budget_inputs(connection, make_url(url).username)
        finally:
            engine.dispose()
    except Exception as exc:  # noqa: BLE001 - the configured budget stands
        # The type only: a driver message can carry the host and role.
        print(
            f"[db-budget] could not read the server's capacity: {type(exc).__name__}",
            file=sys.stderr,
        )
        return 0
    for key, value in inputs.items():
        if value <= 0:
            continue  # compute_pool_budget ignores a non-positive override
        if os.environ.get(key) != str(value):
            print(
                f"[db-budget] {key}={os.environ.get(key, 'unset')} -> {value} (server truth)",
                file=sys.stderr,
            )
        print(f"export {key}={value}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
