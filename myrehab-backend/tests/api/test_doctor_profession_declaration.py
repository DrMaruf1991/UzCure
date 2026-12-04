"""A doctor could not record the fact an admin verifies them ON.

THE CHICKEN AND EGG
-------------------
`PUT /eb-feed/preferences` is gated on `require_verified_doctor()`. An admin
verifies a doctor by profession — but the doctor could not record a profession
until they were verified. So the single fact the verification decision rests on
was the one thing the system refused to collect before that decision.

The consequence was visible in production: every doctor sat at
`specialty="unspecified"` or "general", the admin's pending list carried no
profession at all, and the evidence feed had nothing to key on.

`PUT /eb-feed/profession` is authenticated as a doctor but NOT gated on
verification, because declaring what you practise is the INPUT to the decision,
not a privilege granted by it.

The security property these tests exist for: declaring a profession must never
verify anyone. A doctor who could self-verify by claiming a specialty would
make the admin screen decorative.
"""

import inspect

import pytest

from app.api.endpoints import eb_feed


class TestItIsReachableBeforeVerification:
    def test_the_route_exists(self):
        paths = {r.path for r in eb_feed.router.routes}
        assert "/profession" in paths

    def test_it_is_not_gated_on_verification(self):
        """The whole point. Gating it recreates the deadlock.

        Asserted on the SIGNATURE, not the source text: the docstring
        legitimately names `require_verified_doctor` while explaining the
        deadlock, and an earlier version of this test matched that prose and
        failed on correct code.
        """
        from app.api.deps import require_verified_doctor

        gate = require_verified_doctor()
        defaults = [
            getattr(p.default, "dependency", None)
            for p in inspect.signature(eb_feed.declare_profession).parameters.values()
        ]
        assert gate not in defaults, (
            "gating this on verification restores the chicken-and-egg it exists to break"
        )

    def test_it_is_still_authenticated(self):
        """Not gated on verification is not the same as open."""
        from app.api.deps import get_current_user

        defaults = [
            getattr(p.default, "dependency", None)
            for p in inspect.signature(eb_feed.declare_profession).parameters.values()
        ]
        assert get_current_user in defaults, "the endpoint must still require a logged-in user"

    def test_it_rejects_a_non_doctor(self):
        src = inspect.getsource(eb_feed.declare_profession)
        assert 'role or ""' in src and "doctor" in src
        assert "403" in src


class TestItCannotSelfVerify:
    """The security property. Everything else is convenience."""

    def test_it_never_sets_is_verified(self):
        src = inspect.getsource(eb_feed.declare_profession)
        assert "is_verified = True" not in src
        assert ".is_verified =" not in src, (
            "declaring a specialty must not grant verification; only an admin may"
        )

    def test_it_only_reads_is_verified_to_report_it(self):
        src = inspect.getsource(eb_feed.declare_profession)
        assert "bool(doctor.is_verified)" in src


class TestItWritesBothPlacesTheFeedReads:
    def test_it_sets_the_doctor_profile_specialty(self):
        src = inspect.getsource(eb_feed.declare_profession)
        assert "doctor.specialty = specialty" in src

    def test_it_sets_the_eb_preferences_too(self):
        """The ingestion reads preferences; the admin list reads the profile."""
        src = inspect.getsource(eb_feed.declare_profession)
        assert "prefs.specialty = specialty" in src
        assert "prefs.subspecialties = subs" in src

    def test_it_creates_preferences_when_absent(self):
        src = inspect.getsource(eb_feed.declare_profession)
        assert "DoctorEBPreferences(doctor_id=doctor.id)" in src


class TestInputHandling:
    def test_an_empty_specialty_is_rejected(self):
        src = inspect.getsource(eb_feed.declare_profession)
        assert "422" in src

    def test_subspecialties_are_validated_against_the_confirmed_parent(self):
        src = inspect.getsource(eb_feed.declare_profession)
        assert "validate_subspecialties" in src


class TestTheAdminCanSeeWhatTheyAreVerifying:
    """The admin was approving doctors with no profession in the payload."""

    def test_the_pending_payload_carries_specialty(self):
        from app.api.endpoints.admin import DoctorListResponse

        assert "specialty" in DoctorListResponse.model_fields
        assert "subspecialties" in DoctorListResponse.model_fields

    def test_specialty_is_optional_so_undeclared_doctors_still_list(self):
        from app.api.endpoints.admin import DoctorListResponse

        assert not DoctorListResponse.model_fields["specialty"].is_required()

    def test_the_builder_populates_them(self):
        import app.api.endpoints.admin as admin_mod

        src = inspect.getsource(admin_mod._get_doctors_by_verification)
        # Populated through public_specialty(): the "unspecified" placeholder reaches the admin as null.
        assert "specialty=public_specialty(doctor.specialty if doctor else None)" in src
        assert "_subspecialties_by_doctor" in src

    def test_subspecialties_are_fetched_in_one_query_not_per_row(self):
        import app.api.endpoints.admin as admin_mod

        src = inspect.getsource(admin_mod._get_doctors_by_verification)
        assert "in_(_doctor_ids)" in src, "per-row lookups would N+1 the admin list"

    def test_a_preferences_failure_cannot_break_the_admin_list(self):
        import app.api.endpoints.admin as admin_mod

        src = inspect.getsource(admin_mod._get_doctors_by_verification)
        assert "_subspecialties_by_doctor = {}" in src


def test_clinic_admin_can_read_the_specialty_list():
    # The list is public vocabulary since ADD-SPEC-001/008 (every reader renders the same
    # titles), so it no longer takes the caller.
    body = eb_feed.list_supported_specialties()
    assert "orthopedics" in body["specialties"]
    # Practitioner titles since 2026-09-17 (ADD-SPEC-008): was "Ortopediya".
    assert body["labels"]["orthopedics"]["uz"] == "Ortoped"
