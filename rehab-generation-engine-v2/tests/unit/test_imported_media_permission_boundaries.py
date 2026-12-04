"""Imported media requires current rights, independently of clinical confirmation.

The only bytes here are a tiny synthetic MP4 signature. Existing owned-job,
revision, encrypted persistence and clinical confirmation paths remain real.
"""

import asyncio
import base64
import hashlib
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from uuid import uuid4

from fastapi import HTTPException
import pytest

from app.features.plan_generation.api import media_routes as routes
from app.features.plan_generation.application.media_binding import exercise_fingerprint
from app.features.plan_generation.infrastructure import media_service as service
from app.features.plan_generation.infrastructure.media_ingestion import ImportedMedia
from app.models.plan_generation_job import PlanGenerationJob
from app.models.plan_generation_media import PlanGenerationMedia
from tests.unit.test_confirmed_plan_media import db as media_db, MP4, PATH, SCOPE

db = media_db
SOURCE = "https://video.example/unassessed.mp4"


def legacy_preview(db, *, confirmed=False):
    job = db.get(PlanGenerationJob, SCOPE["job_id"])
    now = datetime.now(timezone.utc)
    asset = PlanGenerationMedia(
        id=str(uuid4()),
        job_id=job.id,
        doctor_id=7,
        clinic_id=1,
        patient_id=1,
        exercise_path=PATH,
        exercise_fingerprint=exercise_fingerprint(job.result_json["phases"][0]["exercises"][0]),
        preview_revision=0,
        source_url=SOURCE,
        source_url_sha=hashlib.sha256(SOURCE.encode()).hexdigest(),
        preview_token="synthetic-preview-token-0123456789",
        content_type="video/mp4",
        content_sha256=hashlib.sha256(MP4).hexdigest(),
        content_size=len(MP4),
        content_base64=base64.b64encode(MP4).decode(),
        expires_at=now + timedelta(hours=1),
        previewed_at=now,
        confirmed_at=now if confirmed else None,
        confirmed_revision=1 if confirmed else None,
    )
    db.add(asset)
    db.commit()
    return asset


def test_no_recorded_permission_stops_before_any_download(db, monkeypatch):
    """REWRITTEN for V3 (owner media rules, 2026-10-11). This pinned a bare 403 for
    every address without administrator-recorded source rights, which made the
    doctor's Add Video unusable on staging (any real doctor address was refused).
    The safety intent is kept exactly: with neither recorded rights nor the
    doctor's licence attestation, NOTHING is downloaded and no media row exists;
    the attempt is now recorded as quarantined (licence_not_attested) instead of
    vanishing, and the address never reaches the client."""
    import json

    from app.models.plan_media_url_submission import PlanMediaUrlSubmission
    from tests.fixture_schema import create_tables

    create_tables(db.get_bind(), PlanMediaUrlSubmission)
    calls = []
    monkeypatch.setattr(
        routes, "import_video", lambda url: calls.append(url) or ImportedMedia(MP4, "video/mp4")
    )
    body = routes.PreviewRequest(
        source_url=SOURCE, exercise_path=PATH, expected_patient_id=1, expected_edit_count=0
    )
    refused = asyncio.run(
        routes.preview_video(
            SCOPE["job_id"], body, user=SimpleNamespace(id=7, role="doctor"), clinic_id=1, db=db
        )
    )
    assert refused.status_code == 422
    payload = json.loads(refused.body)
    assert payload["quarantine_reason"] == "licence_not_attested" and "unassessed.mp4" not in refused.body.decode()
    assert calls == [] and db.query(PlanGenerationMedia).count() == 0


def test_existing_unassessed_preview_is_not_a_permission_cache_hit(db):
    asset = legacy_preview(db)
    with pytest.raises(service.MediaBindingError):
        service.prepare_preview(db, source_url=SOURCE, exercise_path=PATH, **SCOPE)
    assert db.get(PlanGenerationMedia, asset.id) is not None


def test_own_confirmed_asset_cannot_reauthorize_reimport(db):
    asset = legacy_preview(db, confirmed=True)
    with pytest.raises(service.MediaBindingError):
        service.prepare_preview(
            db, source_url=service.media_url(SCOPE["job_id"], asset.id), exercise_path=PATH, **SCOPE
        )


def test_clinical_confirmation_cannot_mint_permission(db):
    asset = legacy_preview(db)
    with pytest.raises(service.MediaBindingError):
        asyncio.run(
            service.confirm_preview(
                db,
                asset_id=asset.id,
                preview_token=asset.preview_token,
                exercise_path=PATH,
                **SCOPE,
            )
        )
    assert db.get(PlanGenerationMedia, asset.id).confirmed_at is None


@pytest.mark.parametrize("range_header", [None, "bytes=0-3"])
def test_direct_content_read_requires_permission_even_for_owning_doctor(db, range_header):
    asset = legacy_preview(db)
    with pytest.raises(HTTPException) as refused:
        routes.read_content(
            db,
            job_id=SCOPE["job_id"],
            asset_id=asset.id,
            user=SimpleNamespace(id=7, role="doctor"),
            clinic_id=1,
            range_header=range_header,
        )
    assert refused.value.status_code == 403


def test_permission_usage_is_accounted_for_by_existing_patient_erasure_contract():
    from tests.api.test_erasure_reaches_every_patient_table import (
        test_every_patient_table_is_either_erased_or_deliberately_retained,
    )

    test_every_patient_table_is_either_erased_or_deliberately_retained()
