"""Reading demonstration bytes is never the Doctor's inspection of them.

Confirmation requires `previewed_at` (media_service.confirm_preview: "Open the
demonstration preview before confirming it."). It used to be written by the
byte reader itself whenever a read covered the whole object: inline at
media_routes.read_content (`start == 0 and end == len(content) - 1`), native
after a complete stream. A browser media element opens every source with
`Range: bytes=0-`, which covers the whole object, so browser preload, any
embedding page or any client read satisfied the Doctor-inspection gate without
a Doctor action (executed by the independent audit: 206 and previewed_at set).

Inspection is now an explicit, authenticated Doctor action bound to the exact
asset, preview token, exercise and plan revision. No GET, HEAD or Range read
records it.
"""

# ruff: noqa: F401, F811
# The imported pytest fixtures are discovered by name and injected as arguments.
from __future__ import annotations

import asyncio
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import pytest

from app.features.plan_generation.api import media_routes as routes
from app.features.plan_generation.infrastructure import media_service as service
from app.models.plan_generation_job import PlanGenerationJob
from app.models.plan_generation_media import PlanGenerationMedia
from tests.unit.test_confirmed_plan_media import MP4, PATH, SCOPE, confirm, db, preview  # noqa: F401
from tests.unit.test_native_media_content_route import body, native  # noqa: F401

DOCTOR = SimpleNamespace(id=7, role="doctor")


def recorded(db, asset_id):
    db.expire_all()
    return db.get(PlanGenerationMedia, asset_id).previewed_at


def read(db, asset_id, range_header=None, head=False):
    return routes.read_content(db, job_id=SCOPE["job_id"], asset_id=asset_id, user=DOCTOR,
                               clinic_id=1, range_header=range_header, head=head)


@pytest.mark.parametrize("range_header", [None, "bytes=0-", f"bytes=0-{len(MP4) - 1}", f"bytes=-{len(MP4)}"])
def test_a_whole_object_inline_read_does_not_record_inspection(db, range_header):
    value = preview(db)
    response = read(db, value["asset_id"], range_header)
    assert response.body == MP4
    db.commit()
    assert recorded(db, value["asset_id"]) is None
    with pytest.raises(service.MediaBindingError, match="Open the demonstration"):
        confirm(db, value)


def test_a_complete_native_stream_does_not_record_inspection(native):
    db, asset_id, *_ = native
    response = read(db, asset_id, None)
    assert asyncio.run(body(response)) == MP4
    assert recorded(db, asset_id) is None


def inspect(db, value, **changes):
    scope = {**SCOPE, **{key: value for key, value in changes.items() if key in SCOPE}}
    return service.record_inspection(
        db, asset_id=value["asset_id"],
        preview_token=changes.get("preview_token", value["preview_token"]),
        exercise_path=changes.get("exercise_path", PATH), **scope,
    )


def test_the_doctors_explicit_inspection_is_recorded_once_and_satisfies_confirmation(db):
    value = preview(db)
    first = inspect(db, value)
    assert first["asset_id"] == value["asset_id"] and first["previewed_at"]
    stamp = recorded(db, value["asset_id"])
    assert stamp is not None
    again = inspect(db, value)
    assert again["previewed_at"] == first["previewed_at"]
    assert recorded(db, value["asset_id"]) == stamp
    assert confirm(db, value)["status"] == "confirmed"


@pytest.mark.parametrize("change", [
    {"preview_token": "wrong-token-of-sufficient-length"},
    {"doctor_id": 8},
    {"clinic_id": 2},
    {"patient_id": 2},
    {"revision": 1},
    {"exercise_path": "phases.1.exercises.0"},
])
def test_inspection_is_bound_to_the_exact_preview_owner_and_revision(db, change):
    value = preview(db)
    with pytest.raises(service.MediaBindingError):
        inspect(db, value, **change)
    assert recorded(db, value["asset_id"]) is None


def test_inspection_refuses_an_expired_preview(db):
    value = preview(db)
    db.get(PlanGenerationMedia, value["asset_id"]).expires_at = datetime.now(timezone.utc) - timedelta(seconds=1)
    db.commit()
    with pytest.raises(service.MediaBindingError) as refused:
        inspect(db, value)
    assert refused.value.status == 410
    assert recorded(db, value["asset_id"]) is None


def test_inspection_refuses_a_changed_plan_or_exercise(db):
    import copy

    value = preview(db)
    job = db.get(PlanGenerationJob, SCOPE["job_id"])
    result = copy.deepcopy(job.result_json)
    result["phases"][0]["exercises"][0]["reps"] = 4
    job.result_json = result
    db.commit()
    with pytest.raises(service.MediaBindingError):
        inspect(db, value)
    assert recorded(db, value["asset_id"]) is None


def test_inspection_refuses_tampered_bytes(db):
    import base64

    value = preview(db)
    db.get(PlanGenerationMedia, value["asset_id"]).content_base64 = base64.b64encode(MP4 + b"x").decode()
    db.commit()
    with pytest.raises(service.MediaBindingError):
        inspect(db, value)
    assert recorded(db, value["asset_id"]) is None
