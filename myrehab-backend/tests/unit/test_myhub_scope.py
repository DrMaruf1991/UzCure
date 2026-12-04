"""The MyHub specialty scope rule, and a guard that every MyHub read applies it.

The endpoints are proven end to end on Postgres in
tests/features/api_health/test_myhub_specialty_scope.py. These pin the rule itself and
catch a new MyHub section that forgets it (the defect was sections deciding on their own).
"""

import inspect
from types import SimpleNamespace

import pytest

from app.services.myhub_scope import (
    canonical_content_specialty,
    content_terms,
    normalise_specialty_tags,
    specialty_scope,
)


def _doctor(specialty, status="verified", subs=None):
    return SimpleNamespace(specialty=specialty, specialty_status=status, subspecialties=subs)


@pytest.mark.parametrize("status", ["pending", "unconfirmed", None, "rejected"])
def test_no_scope_without_a_verified_specialty(status):
    assert specialty_scope(_doctor("neurosurgery", status)) is None


@pytest.mark.parametrize("placeholder", ["unspecified", "general", "", None])
def test_no_scope_for_a_placeholder_even_if_marked_verified(placeholder):
    assert specialty_scope(_doctor(placeholder)) is None
    assert specialty_scope(None) is None


@pytest.mark.parametrize(
    "tag", ["neurosurgery", "Neurosurgery", "Нейрохирург", "Neurosurgeon", ["x", "neurosurgery"]]
)
def test_every_spelling_of_the_key_is_in_scope(tag):
    assert specialty_scope(_doctor("neurosurgery")).matches(tag)


@pytest.mark.parametrize(
    "tag", ["neurology", "cardiology", "general", "unspecified", "", None, [], {"a": 1}, 7]
)
def test_other_fields_and_placeholders_are_out_of_scope(tag):
    assert not specialty_scope(_doctor("neurosurgery")).matches(tag)


def test_subspecialties_widen_only_to_themselves():
    scope = specialty_scope(_doctor("cardiology", subs=["Electrophysiology"]))
    assert scope.matches("electrophysiology")
    assert scope.matches("paediatric interventional cardiology")
    assert not scope.matches("neurology")
    assert not scope.matches("oncology")


def test_content_terms_include_the_resolved_key():
    assert content_terms("Pain medicine") == {"pain_medicine"}
    assert content_terms(["general", None]) == frozenset()


def test_submitted_tags_keep_the_words_and_the_key():
    assert normalise_specialty_tags(["Cardiology", "general", " ", None]) == ["cardiology"]
    assert normalise_specialty_tags(["Paediatric  interventional cardiology"]) == [
        "paediatric interventional cardiology",
        "cardiology",
    ]


def test_generated_content_is_stored_under_the_requested_key():
    assert canonical_content_specialty("neurosurgery", "Neurosurgery") == "neurosurgery"
    assert canonical_content_specialty("pain_medicine", "Pain medicine") == "pain_medicine"
    assert canonical_content_specialty("general", "general") is None


def _effective_routes(router):
    for route in router.routes:
        # FastAPI now keeps included routers lazy. Walk their effective routes
        # rather than skipping the branch (which would hide unscoped sections).
        expand = getattr(route, "effective_route_contexts", None)
        if expand is not None:
            yield from expand()
        else:
            yield route


def _myhub_read_routes():
    from app.api.endpoints import doctor_education, doctor_education_extra, eb_feed

    not_content = {"/doctor/education/stats", "/profession", "/specialties", "/preferences"}
    routes = []
    for module in (doctor_education, doctor_education_extra, eb_feed):
        for route in _effective_routes(module.router):
            path = route.path
            if route.endpoint.__module__ == "app.api.endpoints.patient_education_review":
                # Patient clinical review is scoped to a treating assignment,
                # not the doctor's MyHub specialty. Do not silently ignore it.
                source = inspect.getsource(route.endpoint)
                assert "_scope(db, patient_id, clinic_id, user)" in source
                assert "Depends(require_verified_doctor())" in source
                assert "Depends(get_current_clinic_id)" in source
                continue
            if path in not_content or path.endswith(("/content",)):
                continue
            if path.startswith("/feed/") or path.startswith("/content"):
                continue
            if path == "/doctor/education/cme/events" and "POST" in route.methods:
                continue  # a doctor submitting an event, not a read of content
            routes.append((module.__name__, path, route.endpoint))
    return routes


def test_every_myhub_content_route_applies_the_shared_scope():
    """A new MyHub section must call the shared scope, not decide on its own."""
    routes = _myhub_read_routes()
    paths = {path for _, path, _ in routes}
    assert {
        "/doctor/education/journal-feed",
        "/doctor/education/board-questions",
        "/doctor/education/clinical-cases",
        "/doctor/education/cme/events",
        "/doctor/education/cme/fellowships",
        "/doctor/education/cme/digest",
        "/feed",
    } <= paths
    unscoped = []
    for module, path, endpoint in routes:
        source = inspect.getsource(endpoint)
        helpers = ("_require_scope(", "require_specialty_scope(", "_save_journal_item(")
        if not any(helper in source for helper in helpers):
            unscoped.append((module, path))
    assert unscoped == []


def test_a_profile_on_a_retired_key_reaches_its_successors_content():
    # intensive_care_medicine was merged into anesthesiology (OPUS-7, Order 3303 item 2); a doctor
    # who stored the retired key must still see anesthesiology content in every MyHub section.
    from types import SimpleNamespace

    from app.services.myhub_scope import specialty_scope

    doctor = SimpleNamespace(
        specialty="intensive_care_medicine", subspecialties=[], specialty_status="verified"
    )
    scope = specialty_scope(doctor)
    assert scope is not None
    assert scope.matches(["anesthesiology"])
    assert not scope.matches(["cardiology"])


def test_nested_myhub_sections_are_not_skipped_by_route_inventory():
    from fastapi import APIRouter
    child, parent = APIRouter(), APIRouter()
    def unscoped_new_section(): return []
    child.add_api_route("/new-section", unscoped_new_section, methods=["GET"])
    parent.include_router(child, prefix="/nested")
    rows = list(_effective_routes(parent))
    assert [(r.path, r.endpoint) for r in rows] == [("/nested/new-section", unscoped_new_section)]
