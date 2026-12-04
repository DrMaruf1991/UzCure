"""Caregiver access is decided by one rule, and that rule requires acceptance.

backend-o1-caregiver-pending-but-authorized (2026-09-17): the patient's Family access screen showed
a caregiver as "pending" (accepted_at null) while that caregiver read the patient's progress,
because every authorization site hand-wrote `caregiver_user_id == ... AND is_active` and none
looked at acceptance. The Postgres journey
tests/features/api_health/test_caregiver_access_requires_acceptance.py proves the behaviour; this
guard runs on the default SQLite suite and stops a new site from hand-writing the old predicate.
"""

from __future__ import annotations

import re
from pathlib import Path

import sqlalchemy as sa

APP = Path(__file__).resolve().parents[2] / "app"

# Hand-written caregiver-account predicates that are deliberately NOT patient-data grants.
ALLOWED = {
    # Clinic CONTEXT resolution for a caregiver's session (which clinic header applies). It
    # grants no patient data; every patient read goes through granted_caregiver_link_filter.
    "api/deps/tenant.py",
    "api/endpoints/auth.py",
    # Idempotent seeding looks a link up by its natural key.
    "seeds/seed_test_users.py",
    # The rule itself.
    "models/caregiver.py",
}

HAND_WRITTEN = re.compile(r"CaregiverLink\.caregiver_user_id\s*==")


def test_no_authorization_site_hand_writes_the_caregiver_predicate():
    offenders = []
    for path in APP.rglob("*.py"):
        rel = path.relative_to(APP).as_posix()
        if rel in ALLOWED or "plan_generation" in rel:
            continue
        if HAND_WRITTEN.search(path.read_text(encoding="utf-8")):
            offenders.append(rel)
    assert not offenders, (
        "caregiver access must use granted_caregiver_link_filter (active AND accepted); "
        f"hand-written predicate in: {offenders}"
    )


def test_the_grant_requires_an_accepted_bound_link():
    from app.models.caregiver import granted_caregiver_link_filter

    rendered = str(
        granted_caregiver_link_filter(caregiver_user_id=5, patient_id=7).compile(
            compile_kwargs={"literal_binds": True}
        )
    )
    assert "caregiver_links.is_active IS true" in rendered
    assert "caregiver_links.accepted_at IS NOT NULL" in rendered
    assert "caregiver_links.caregiver_user_id IS NOT NULL" in rendered
    assert "caregiver_links.caregiver_user_id = 5" in rendered
    assert "caregiver_links.patient_id = 7" in rendered


def test_the_family_list_still_includes_pending_invitations():
    """The patient must see a pending invitation to be able to withdraw it."""
    from app.models.caregiver import active_caregiver_link_filter

    rendered = str(
        active_caregiver_link_filter(patient_id=7).compile(compile_kwargs={"literal_binds": True})
    )
    assert "accepted_at" not in rendered
    assert isinstance(active_caregiver_link_filter(patient_id=7), sa.sql.elements.ColumnElement)
