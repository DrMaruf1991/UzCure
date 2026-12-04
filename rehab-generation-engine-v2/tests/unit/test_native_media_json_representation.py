"""Scratch actual ORM persistence probe; not a clinical/native adoption test."""

from datetime import datetime, timezone, timedelta
import pytest
from sqlalchemy import MetaData, Table, Column, String, create_engine, text
from sqlalchemy.orm import Session
from sqlalchemy.exc import IntegrityError
from app.models.plan_generation_media import PlanGenerationMedia
from app.models.managed_media_object import ManagedMediaObject  # noqa: F401
from tests.fixture_schema import copy_tables


@pytest.fixture
def db():
    metadata = MetaData()
    for name, key in [
        ("plan_generation_jobs", "id"),
        ("managed_media_objects", "id"),
        ("exercise_library", "exercise_id"),
    ]:
        Table(name, metadata, Column(key, String, primary_key=True))
    copy_tables(metadata, PlanGenerationMedia)
    engine = create_engine("sqlite://")
    metadata.create_all(engine)
    with Session(engine) as db:
        yield db
    engine.dispose()


def asset(**extra):
    now = datetime.now(timezone.utc)
    return PlanGenerationMedia(
        id="asset",
        job_id="job",
        clinic_id=1,
        doctor_id=2,
        patient_id=10,
        exercise_path="phases.0.exercises.0",
        exercise_fingerprint="a" * 64,
        preview_revision=0,
        source_url="https://source.invalid/video.mp4",
        source_url_sha="b" * 64,
        preview_token="synthetic",
        content_type="video/mp4",
        content_sha256="c" * 64,
        content_size=1,
        created_at=now,
        expires_at=now + timedelta(hours=1),
        **extra,
    )


def test_legacy_explicit_none_remains_sql_null(db):
    db.add(asset(content_base64="AA==", registry_content_review=None))
    db.flush()
    assert (
        db.execute(text("SELECT registry_content_review FROM plan_generation_media")).scalar()
        is None
    )


def test_native_json_null_is_not_a_recorded_review(db):
    db.add(
        asset(
            storage_kind="native",
            content_base64=None,
            managed_object_id="object",
            registry_exercise_id="exercise",
            registry_content_review=None,
        )
    )
    with pytest.raises(IntegrityError):
        db.flush()
