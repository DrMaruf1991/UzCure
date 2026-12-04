"""A NOT NULL foreign key never declares ON DELETE SET NULL (E2-6).

`notifications.user_id` and `notification_preferences.user_id` are NOT NULL,
yet the ORM declared `ondelete="SET NULL"` (models/notification.py:32,117)
while the database was created with CASCADE (v070_complete_features.py:79,98;
no later revision alters either key). The two cannot both hold: deleting a user
under the ORM's own DDL writes NULL into a NOT NULL column and the delete
fails, and every schema built from the models (the SQLite harnesses) disagrees
with the migrated database. task_schedules (v070:59-60) and
patient_analytics_daily (v070:182) carried the same contradiction against the
same CASCADE keys and are corrected with it.

Whole class: every model is scanned. The residue below is recorded, not
silently allowed, and nothing may join it:

* mdt_teams.patient_id, mdt_members/mdt_meetings/mdt_notes.team_id: the
  MIGRATED database itself declares SET NULL on NOT NULL
  (v953_restore_mdt_teleconsult.py:54,86,119,167). Host MDT feature; correcting
  it is a host schema migration, not an ORM edit.
* rehab_progress.patient_id: migrated with no ON DELETE action
  (548d987cc461_add_rehab_progress_table.py:359-392); host patient-progress
  table, its deletion order is host erasure code.
"""

from __future__ import annotations

import importlib
import pkgutil

import pytest
from sqlalchemy import create_engine, event, text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

import app.models as models_pkg
from app.db.database import Base
from tests.fixture_schema import create_tables

HOST_SCHEMA_RESIDUE = {
    "mdt_teams.patient_id -> patients.id",
    "mdt_members.team_id -> mdt_teams.id",
    "mdt_meetings.team_id -> mdt_teams.id",
    "mdt_notes.team_id -> mdt_teams.id",
    "rehab_progress.patient_id -> patients.id",
}


def _all_models() -> None:
    for module in pkgutil.iter_modules(models_pkg.__path__):
        importlib.import_module(f"{models_pkg.__name__}.{module.name}")


def test_no_model_declares_set_null_on_a_not_null_foreign_key():
    _all_models()
    contradictions = {
        f"{table.name}.{column.name} -> {fk.target_fullname}"
        for table in Base.metadata.sorted_tables
        for column in table.columns
        for fk in column.foreign_keys
        if (fk.ondelete or "").upper() == "SET NULL" and not column.nullable
    }
    assert contradictions - HOST_SCHEMA_RESIDUE == set()


@pytest.mark.parametrize(
    "table_name, column",
    [
        ("notifications", "user_id"),
        ("notification_preferences", "user_id"),
        ("task_schedules", "patient_id"),
        ("task_schedules", "plan_id"),
        ("patient_analytics_daily", "patient_id"),
    ],
)
def test_the_key_matches_the_migrated_cascade(table_name, column):
    _all_models()
    (fk,) = Base.metadata.tables[table_name].c[column].foreign_keys
    # v070_complete_features.py created each with ondelete='CASCADE'.
    assert (fk.ondelete or "").upper() == "CASCADE"


def test_deleting_a_user_removes_their_inbox_instead_of_failing():
    _all_models()
    from app.models.notification import Notification, NotificationPreference

    engine = create_engine("sqlite://")

    @event.listens_for(engine, "connect")
    def _fk_on(dbapi_conn, _rec):  # pragma: no cover - DBAPI glue
        dbapi_conn.execute("PRAGMA foreign_keys = ON")

    with engine.begin() as conn:
        # Minimal parents: only the keys the two inbox tables reference.
        conn.execute(text("CREATE TABLE users (id INTEGER PRIMARY KEY)"))
        conn.execute(text("CREATE TABLE patients (id INTEGER PRIMARY KEY)"))
        for model in (Notification, NotificationPreference):
            create_tables(conn, model)
        conn.execute(text("INSERT INTO users (id) VALUES (7)"))
    with Session(engine) as session:
        session.add(Notification(user_id=7, title="t", body="b", notification_type="x"))
        session.add(NotificationPreference(user_id=7))
        session.commit()
    try:
        with engine.begin() as conn:
            conn.execute(text("DELETE FROM users WHERE id = 7"))
    except IntegrityError as exc:  # SET NULL into NOT NULL
        pytest.fail(f"deleting the user failed: {exc.orig}")
    with engine.connect() as conn:
        assert conn.execute(text("SELECT COUNT(*) FROM notifications")).scalar() == 0
        assert conn.execute(text("SELECT COUNT(*) FROM notification_preferences")).scalar() == 0
