"""Legacy direct attachment cannot manufacture Doctor confirmation authority.

The formerly successful route is now an actionable refusal. Its real database
and tenant/role controls are in test_legacy_exercise_mutation_authority.py.
"""
from pathlib import Path
import inspect
from app.api.endpoints import plan_exercises as routes


def test_video_source_is_not_caller_supplied():
    assert 'video_source' not in inspect.signature(routes.bind_video_to_exercise).parameters


def test_legacy_attachment_does_not_write_media_or_claim_success():
    body = inspect.getsource(routes.bind_video_to_exercise)
    assert '_writable_manual_plan(' in body
    assert 'VIDEO_PREVIEW_CONFIRM_REQUIRED' in body
    assert 'status_code=409' in body
    assert 'db.commit' not in body and 'exercise.video_url =' not in body


def test_no_doctor_endpoint_fabricates_registry_provenance():
    source = Path(routes.__file__).read_text()
    assert 'video_source = "registry"' not in source
    assert "video_source='registry'" not in source
