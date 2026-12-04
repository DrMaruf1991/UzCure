"""get_pool_status reports from ONE pool (UAT audit A/#2).

Root defect: size/checked_*/overflow were read from the admin `engine` while
max_overflow came from `app_engine` — two distinct pools when APP_DATABASE_URL
differs, so the health view conflated them. This proves every field now comes
from the same (app_engine) pool.
"""

from __future__ import annotations

from types import SimpleNamespace

import app.db.database as db


class _Pool:
    def __init__(self, tag):
        self.tag = tag

    def size(self):
        return 100 if self.tag == "app" else 1

    def checkedin(self):
        return 100 if self.tag == "app" else 1

    def checkedout(self):
        return 100 if self.tag == "app" else 1

    def overflow(self):
        return 100 if self.tag == "app" else 1

    @property
    def _max_overflow(self):
        return 100 if self.tag == "app" else 1


def test_all_fields_come_from_app_engine_pool(monkeypatch):
    # Distinct fake pools: admin=1 everywhere, app=100 everywhere. If any field
    # reads the admin pool (the old bug), it'll be 1 and the assert fails.
    monkeypatch.setattr(db, "engine", SimpleNamespace(pool=_Pool("admin")), raising=True)
    monkeypatch.setattr(db, "app_engine", SimpleNamespace(pool=_Pool("app")), raising=True)
    # The scheduler's separate pool is reported under its own names.
    monkeypatch.setattr(db, "_scheduler_engine", SimpleNamespace(pool=_Pool("scheduler")))

    status = db.get_pool_status()
    assert status == {
        "pool_size": 100,
        "checked_in": 100,
        "checked_out": 100,
        "overflow": 100,
        "max_overflow": 100,
        "scheduler_connections": 1,
        "scheduler_checked_out": 1,
    }, "every field must come from the app_engine pool, not a mix"
