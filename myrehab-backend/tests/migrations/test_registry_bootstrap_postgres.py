"""Real PostgreSQL bootstrap; this owns only the disposable schema-drift database."""

import csv

import pytest
from sqlalchemy import create_engine, func, select
from sqlalchemy.orm import Session

from app.models.exercise_library import ExerciseLibrary
from app.scripts import import_exercise_registry_csv as importer
from app.scripts.provision_canonical_registry import inspect_readiness, provision, source_rows
from app.services.db_seeder import seed_exercises
from tests.migrations.test_schema_drift_gate import _PG_TEST_URL, _throwaway_migrated_db

pytestmark = pytest.mark.skipif(not _PG_TEST_URL, reason="requires isolated test PostgreSQL")


def test_provision_seed_and_reimport_never_fabricate_or_revoke_approval(monkeypatch, tmp_path):
    with _throwaway_migrated_db() as (url, _):
        engine = create_engine(url)
        try:
            with Session(engine) as db:
                preview = provision(db, bootstrap_empty=True)
                assert preview["created"] == 2461 and not preview["catalogue_ready"]
                assert preview["errors"][-1]["kind"] == "approval_required"
                db.rollback()
                assert db.scalar(select(func.count()).select_from(ExerciseLibrary)) == 0
                result = provision(db, bootstrap_empty=True)
                db.commit()
                assert result["active_approved"] == 0 and result["quarantined"] == 2461
                assert seed_exercises(db) == 0
                assert (
                    db.scalar(
                        select(func.count())
                        .select_from(ExerciseLibrary)
                        .where(
                            ExerciseLibrary.is_active.is_(True)
                            | (ExerciseLibrary.approval_status != "pending_review")
                        )
                    )
                    == 0
                )
                assert provision(db, bootstrap_empty=True)["created"] == 0
                db.rollback()

                source = next(
                    r for r in source_rows() if r["IdentityStatus"] != "source_review_required"
                )
                row = db.query(ExerciseLibrary).filter_by(exercise_id=source["ExerciseID"]).one()
                # Synthetic prior clinician state, owned by this throwaway DB.
                row.approval_status, row.is_active = "approved", True
                edited = {**row.instructions, "en": "Isolated reviewed instruction"}
                row.instructions = edited
                db.commit()
                assert provision(db)["created"] == 0
                db.commit()
                assert (
                    row.instructions == edited
                    and row.approval_status == "approved"
                    and row.is_active
                )

            path = tmp_path / "approval-silent.csv"
            with path.open("w", encoding="utf-8", newline="") as handle:
                writer = csv.DictWriter(handle, fieldnames=list(source))
                writer.writeheader()
                writer.writerow(source)
            monkeypatch.setattr(importer, "SessionLocal", lambda: Session(engine))
            monkeypatch.setattr(importer, "refresh_cache", lambda db: None)
            monkeypatch.setattr(
                "sys.argv",
                [
                    "import",
                    "--csv",
                    str(path),
                    "--apply",
                    "--snapshot-dir",
                    str(tmp_path / "snapshots"),
                ],
            )
            importer.main()
            with Session(engine) as db:
                saved = db.query(ExerciseLibrary).filter_by(exercise_id=source["ExerciseID"]).one()
                assert saved.is_active and saved.approval_status == "approved"
                assert saved.instructions == edited
                result = inspect_readiness(db.query(ExerciseLibrary).all(), source_rows())
                assert result["active_approved"] == 1 and result["quarantined"] == 2460
        finally:
            engine.dispose()
