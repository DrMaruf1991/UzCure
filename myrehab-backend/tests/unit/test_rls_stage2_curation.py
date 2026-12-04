"""Curation guards for the RLS table surface (engine-agnostic; no DB needed).

These lock the Stage-2 table list against accidental drift — in particular they
fail loudly if an auth / clinic-resolution / cross-clinic / worker-queue table is
ever added to RLS_TABLES, since isolating one of those could break login or
background jobs once the feature flag is turned on. The actual policy SQL +
enforcement is exercised against Postgres in tests/features/rls/.
"""

from app.db.rls import RLS_TABLES, _RLS_TABLES_STAGE1, _RLS_TABLES_STAGE2


def test_rls_tables_is_stage1_plus_stage2():
    assert RLS_TABLES == _RLS_TABLES_STAGE1 + _RLS_TABLES_STAGE2


def test_no_duplicates_within_or_across_stages():
    assert len(set(RLS_TABLES)) == len(RLS_TABLES), "duplicate table in RLS_TABLES"
    assert set(_RLS_TABLES_STAGE1).isdisjoint(_RLS_TABLES_STAGE2), "stage overlap"


def test_crown_jewel_patient_tables_are_covered():
    # The whole point of Stage 2: the core PHI tables are backstopped.
    for t in ("patients", "patient_medications"):
        assert t in RLS_TABLES


def test_auth_and_cross_clinic_tables_are_excluded():
    # Isolating any of these by clinic_id risks breaking login / onboarding /
    # clinic-switching / background workers once enforcement is on. They must
    # never appear in RLS_TABLES without a dedicated, separately-validated stage.
    forbidden = {
        # auth / clinic-resolution (read before app.clinic_id is set)
        "doctor_clinic_memberships",
        "clinic_domains",
        "invite_tokens",
        # cross-clinic relationship / collaboration
        "doctor_patient",
        "doctor_patient_assignment_events",
        "mdt_teams",
        "mdt_case_conferences",
        "support_conversations",
        # worker-written concurrency (sessions may carry no clinic ctx).
        # plan_generation_jobs left this set in v1132: its background sessions
        # carry no clinic, which the permissive policy allows and the strict one
        # bypasses (rls_session.py:189-201); every web path names its clinic.
        "active_plan_mutex",
        # auth-adjacent / cross-clinic admin views
        "patient_enrollment_events",
        "pilot_study_participants",
        "quarantined_uploads",
    }
    leaked = forbidden & set(RLS_TABLES)
    assert not leaked, f"forbidden tables present in RLS_TABLES: {sorted(leaked)}"
