"""Curation + policy-SQL guards for RLS Stage 3 (patient-scoped tables).

Engine-agnostic (no DB): locks the Stage-3 table list and verifies the generated
policy DDL has the allow-when-unset clause and the subquery-through-patients
form. Live enforcement on Postgres is proven in tests/features/rls/.
"""

from app.db.rls import (
    RLS_TABLES,
    RLS_PATIENT_SCOPED_TABLES,
    _patient_scoped_policy_sql,
    _PATIENT_SCOPED_POLICY_SUFFIX,
)

# The list is LOCKED on purpose: an addition to the tenant-isolation surface
# must be an explicit, reviewed edit here, not something that drifts in with a
# model change. Each entry below is a per-patient clinical record whose clinic is
# derived from the patients row rather than a column on the table itself.
_EXPECTED = (
    # v1192: review authority belongs to the patient's clinic and must not
    # authorize a different tenant's card or clinical source snapshot.
    "patient_education_reviews",
    "patient_allergies",
    "patient_lab_results",
    "patient_consent_records",
    "nurse_visits",
    "caregiver_links",
    # Added v1037. Carries a denormalised clinic_id, so CI's rls-audit gate
    # correctly refused to let it exist unpoliced. Patient-scoped rather than
    # direct clinic_id because that column is nullable, and a
    # `clinic_id = current_setting(...)` policy would behave differently for NULL
    # rows; the patients row is the one authoritative answer. Same shape as
    # nurse_visits.
    "rehab_sessions",
    # Legacy, patient-identifiable session records quarantined by v1048.
    "rehab_session_lineage_archive",
    # Added v1072 with the Master Patient Index. Neither table carries a
    # clinic_id of its own -- an identifier belongs to a person, not to a site --
    # so the clinic is resolved through the patients row, which is exactly the
    # patient-scoped shape. They matter more than most entries here: these two
    # hold the hashes and encrypted values that identify a human being, so a
    # cross-tenant read of either would leak identity itself rather than a
    # clinical detail.
    "patient_identifiers",
    "patient_aliases",
    # Added v1089, after the authenticated /health probe on production reported
    # it under `unaccounted_tables` alongside plan_monitoring_rules:
    #
    #   tenant_tables 86 · covered 32 · documented_exceptions 52
    #   unaccounted ['mdt_plan_change_proposals', 'plan_monitoring_rules']
    #
    # An MDT-to-rehab-plan handoff proposal hangs off ONE patient (patient_id
    # NOT NULL) and carries NO clinic_id column at all, so a direct clinic_id
    # policy is not available to it and the clinic is resolved through the
    # patients row -- the same shape as nurse_visits.
    #
    # It belongs here rather than in the recipient-scoped family: the row names a
    # proposer and an approver, but its SUBJECT is the patient, and the patient
    # is what fixes the clinic boundary. Its clinical_reason is free text about a
    # named patient, so a cross-tenant read leaks clinical narrative.
    #
    # plan_monitoring_rules went to the direct-clinic family instead: it carries
    # both patient_id and clinic_id NOT NULL, so the stricter shape was available.
    "mdt_plan_change_proposals",
    # Added v1132. The generated plan's tamper-evident audit row carries a
    # patient_id and no clinic column.
    "evidence_ledger",
)


def test_stage3_table_list_is_exactly_the_patient_scoped_tables():
    assert RLS_PATIENT_SCOPED_TABLES == _EXPECTED


def test_stage3_is_disjoint_from_clinic_id_tables():
    # No table should be governed by both the clinic_id policy and the
    # patient-scoped policy (the two surfaces must not overlap).
    assert set(RLS_PATIENT_SCOPED_TABLES).isdisjoint(RLS_TABLES)


def test_stage3_excludes_auth_and_cross_clinic_tables():
    forbidden = {
        "doctor_clinic_memberships",
        "clinic_domains",
        "invite_tokens",
        "doctor_patient",
        "plan_generation_jobs",
        "patients",  # patients is the PARENT, never itself patient-scoped
    }
    assert forbidden.isdisjoint(RLS_PATIENT_SCOPED_TABLES)


def test_policy_sql_shape_for_default_columns():
    stmts = _patient_scoped_policy_sql("patient_allergies")
    assert len(stmts) == 4
    joined = " ".join(stmts)
    # enable + force + drop + create, in order
    assert stmts[0] == "ALTER TABLE patient_allergies ENABLE ROW LEVEL SECURITY"
    assert stmts[1] == "ALTER TABLE patient_allergies FORCE ROW LEVEL SECURITY"
    assert stmts[2].startswith("DROP POLICY IF EXISTS patient_allergies_")
    assert stmts[3].startswith("CREATE POLICY patient_allergies_")
    # correct policy suffix
    assert _PATIENT_SCOPED_POLICY_SUFFIX in stmts[3]
    # allow-when-unset guard present
    assert "IS NULL" in stmts[3]
    assert "current_setting('app.clinic_id', true)" in stmts[3]
    # resolves the clinic through patients via the patient_id subquery
    assert "patient_allergies.patient_id IN (SELECT id FROM patients" in joined
    assert "patients.clinic_id =" in joined
    # both USING and WITH CHECK use the condition
    assert "USING (" in stmts[3] and "WITH CHECK (" in stmts[3]


def test_policy_sql_is_parameterizable_for_throwaway_tables():
    # Used by the Postgres enforcement test to exercise the exact SQL on safe
    # throwaway tables (never touching real tables).
    stmts = _patient_scoped_policy_sql(
        "rls_ps_child", fk_column="parent_id", parent_table="rls_ps_parent"
    )
    joined = " ".join(stmts)
    assert "rls_ps_child.parent_id IN (SELECT id FROM rls_ps_parent" in joined
    assert "rls_ps_parent.clinic_id =" in joined
