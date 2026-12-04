import copy

import pytest

from app.scripts.preview_registry_translations import preview_reconciliation
from tests.fixture_schema import create_tables


def source(identifier="EX1"):
    return {"ExerciseID": identifier, "NameEN": "Bridge", "NameRU": "Мостик",
            "NameUZ": "Koʻprik", "NameUZCyrl": "Кўприк"}


def test_preview_is_idempotent_existing_only_and_never_approves_or_mutates():
    existing = [{"exercise_id": "EX1", "approval_status": "approved", "display_name": {"en": "Bridge"}, "video_url": "https://example.test/video"},
                {"exercise_id": "EX2", "approval_status": "pending", "display_name": {}}]
    original = copy.deepcopy(existing)
    report = preview_reconciliation(existing, [source(), source("EX2"), source("NEW")])
    assert existing == original
    assert report["mode"] == "dry_run"
    assert report["new_source_ids_not_admitted"] == ["NEW"]
    assert report["skipped_existing_ids"] == ["EX2"]
    assert [row["exercise_id"] for row in report["proposals"]] == ["EX1"]
    proposed = {**existing[0], "display_name": report["proposals"][0]["proposed_display_name"]}
    assert preview_reconciliation([proposed], [source()])["proposals"] == []
    assert proposed["video_url"] == existing[0]["video_url"]


def test_malformed_source_translation_is_rejected_not_repaired():
    malformed = {**source(), "NameUZ": "Cho\u041a\u00bbmilish", "NameUZCyrl": ""}
    report = preview_reconciliation([{"exercise_id": "EX1", "approval_status": "approved"}], [malformed])
    assert {row["locale"] for row in report["rejected"]} == {"uz-Latn", "uz-Cyrl"}
    assert set(report["proposals"][0]["proposed_display_name"]) == {"en", "ru"}


def test_duplicate_source_identity_fails_before_any_proposal():
    with pytest.raises(ValueError, match="unique"):
        preview_reconciliation([], [source(), source()])


def test_sqlite_reconciliation_preserves_identity_approval_media_and_clinical_data():
    from sqlalchemy import create_engine
    from sqlalchemy.orm import Session
    from app.models.exercise_library import ExerciseLibrary
    from app.scripts.preview_registry_translations import apply_reconciliation

    engine = create_engine("sqlite:///:memory:")
    create_tables(engine, ExerciseLibrary)
    with Session(engine) as db:
        db.add(ExerciseLibrary(exercise_id="EX1", canonical_name="Bridge", specialty="msk",
                               approval_status="approved", display_name={"en": "Bridge"},
                               video_url="https://example.test/video", default_hold="30", version=4))
        db.commit()
        with db.begin():
            row = db.query(ExerciseLibrary).one()
            before = {column.name: getattr(row, column.name) for column in row.__table__.columns}
            report = preview_reconciliation([before], [source(), source("NEW")])
            assert apply_reconciliation(db, report, source_sha256="a" * 64) == 1
        db.expire_all()
        row = db.query(ExerciseLibrary).one()
        assert row.version == 5
        for field, value in before.items():
            if field not in {"display_name", "updated_at", "updated_by", "change_reason", "version"}:
                assert getattr(row, field) == value
        assert row.display_name["uz-Cyrl"] == "Кўприк"
        assert db.query(ExerciseLibrary).count() == 1
        repeated = preview_reconciliation([{"exercise_id": row.exercise_id,
            "approval_status": row.approval_status, "display_name": row.display_name}], [source()])
        assert apply_reconciliation(db, repeated, source_sha256="a" * 64) == 0
        assert row.version == 5
        db.rollback()
        with pytest.raises(ValueError, match="changed or disappeared"):
            with db.begin():
                apply_reconciliation(db, report, source_sha256="a" * 64)
        assert db.query(ExerciseLibrary).one().version == 5
    engine.dispose()
