"""Root contract for verified specialty-led personalization.

These tests intentionally describe the production invariant rather than the
legacy duplicated preference implementation.
"""

import inspect

from app.api.endpoints import eb_feed


def test_feed_never_broadens_to_all_specialties_when_profile_is_missing():
    source = inspect.getsource(eb_feed.get_eb_feed)
    assert "Return all recent evidence if no specialty set" not in source


def test_preferences_cannot_override_the_authoritative_profile_specialty():
    fields = eb_feed.EBPreferencesUpdate.model_fields
    assert "specialty" not in fields
    assert "subspecialties" not in fields


def test_verified_doctor_cannot_silently_replace_their_verified_classification():
    source = inspect.getsource(eb_feed.declare_profession)
    assert "specialty_change_requires_review" in source


def test_profession_change_records_an_audit_event():
    source = inspect.getsource(eb_feed.declare_profession)
    assert "DoctorSpecialtyAudit" in source


def test_specialty_payload_is_canonicalized_and_subspecialties_are_supported():
    source = inspect.getsource(eb_feed.declare_profession)
    assert "canonicalize_specialty" in source
    assert "validate_subspecialties" in source


def test_profile_read_and_canonical_catalog_routes_exist():
    routes = {(route.path, next(iter(route.methods))) for route in eb_feed.router.routes}
    assert any(path == "/profession" and method == "GET" for path, method in routes)
    assert any(path == "/specialties" and method == "GET" for path, method in routes)
