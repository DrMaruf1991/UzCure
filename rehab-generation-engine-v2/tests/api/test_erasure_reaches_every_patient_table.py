"""An erased patient must not keep the identifier that names them.

`POST /api/gdpr/delete` is thorough where it reaches. It anonymizes the user and
the patient row, strips PHI from audit logs while
retaining them for regulators, and deletes from fifty tables --
`test_gdpr_erasure_schema_drift` already proves all fifty are real tables, so a
renamed table cannot silently strand PHI behind a swallowed exception.

The problem is not the tables it names. It is the ones it does not.

Every child table declares `ForeignKey(patients.id, ondelete="CASCADE")`, which
makes the erasure look automatic. Not one of those cascades fires, because
erasure deliberately RETAINS the patient row -- the record of the erasure is
itself a record. So a table is erased if and only if a human remembered to add
it to a hand-maintained dict in `gdpr.py`, and nothing anywhere failed when they
forgot. Seeded and confirmed surviving a successful 200: `patient_identifiers`
(the national identifier), `patient_aliases` (every former name), and the
patient's vital signs and lab results. An erasure that leaves the national
identifier behind is not an erasure; under GDPR Art 17 that is a breach, not a
backlog item.

This file does not check the four. It checks the rule, so that the next table
someone adds with a `patient_id` column cannot quietly join them: every such
table is either erased, or listed in `DELIBERATELY_RETAINED` with a reason. A
new table is in neither set and fails here on the day it is created.

`DELIBERATELY_RETAINED` is deliberately small and deliberately argued. Anything
not defensible in one line does not belong in it.

Requires Postgres.
"""
import os
import pathlib
import re

import pytest

pytestmark = [
    pytest.mark.integration,
    pytest.mark.skipif(
        "postgresql" not in os.environ.get("TEST_DATABASE_URL", ""),
        reason="reads the real mapped metadata",
    ),
]

# Tables carrying a patient_id that survive an erasure ON PURPOSE. Each needs a
# reason that would satisfy a regulator asking why the data is still there.
DELIBERATELY_RETAINED = {
    # The erasure record is itself a record. Stripped of PHI, retained as the
    # tamper-evident proof that the erasure happened and who authorised it.
    "audit_logs": "regulator-facing proof of the erasure, PHI stripped in place",
    "phi_access_audit": "same chain; removing it would destroy the evidence of access",
    # Pseudonymised in place, not deleted (app/db/ledger_erasure.py): erasure empties
    # every clinical column and stamps erased_at; the plan hash, its HMAC and the
    # model stay, so the audit row still verifies. The trigger allows nothing else.
    "evidence_ledger": "tamper-evident plan audit row; clinical columns emptied, integrity hash kept",
}

# Tables carrying a patient_id whose fate is NOT YET DECIDED. This is debt, written
# down. It is not a permission to leave them: it exists so that the gap is a fixed,
# shrinking list rather than an open set nobody can see.
#
# Deciding these is a data-retention question per jurisdiction, not a coding one --
# some are plainly clinical (caregiver_observations, clinical_documents,
# medication_intake_logs), some have a real regulatory argument for retention
# (ai_audit_logs, disclosure_access_log and disclosure_grants are audit and
# legal-basis records; doctor_reward_ledger is financial). They are listed together
# because guessing at that split in code would be worse than naming the debt.
# (The patient consent-for-AI table is gone: owner decision 2026-10-09, alembic v1214.)
#
# The ratchet below asserts this list can only get shorter.
AWAITING_RETENTION_DECISION = {
    "ai_audit_logs", "care_transition_packets", "caregiver_observations",
    "clinical_documents", "device_lifecycle_events", "disclosure_access_log",
    "disclosure_grants", "doctor_patient_assignment_events", "doctor_reviews",
    "doctor_reward_ledger", "exercise_session_results", "mdt_case_access_requests",
    "mdt_case_audit_events", "mdt_case_conferences", "mdt_plan_change_proposals",
    "mdt_teams", "medication_intake_logs", "patient_devices", "patient_education_cards",
    "patient_education_progress", "patient_enrollment_events", "patient_learning_stats",
    "patient_referrals", "patient_teach_back", "plan_activation_receipts",
    "plan_monitoring_rules",
    "territorial_assignment_events", "territorial_assignments",
}


def _tables_with_patient_id():
    from app.db.database import Base
    import app.models  # noqa: F401  (populates the registry)

    return {t.name for t in Base.metadata.tables.values() if "patient_id" in t.columns}


def _tables_named_in_an_erasure_delete():
    src = pathlib.Path("app/api/endpoints/gdpr.py").read_text(encoding="utf-8")
    assert "_erase_permission_rows(pid, authenticated_user_id, clinic_id)" in src
    # The delegated maintenance operation contains the actual bounded DELETEs.
    src += pathlib.Path("app/services/source_permission_erasure.py").read_text(encoding="utf-8")
    return set(re.findall(r"DELETE FROM (\w+)", src))


def test_the_metadata_actually_loaded():
    """Stated first: an empty registry would make every assertion below vacuous."""
    tables = _tables_with_patient_id()
    assert len(tables) > 40, (
        f"only {len(tables)} tables carry a patient_id; the model registry did not "
        f"load, so the erasure check below would pass by measuring nothing"
    )


def test_every_patient_table_is_either_erased_or_deliberately_retained():
    """The rule. A table in neither set is PHI nobody decided the fate of."""
    with_pid = _tables_with_patient_id()
    erased = _tables_named_in_an_erasure_delete()
    unclassified = sorted(
        with_pid - erased - set(DELIBERATELY_RETAINED) - AWAITING_RETENTION_DECISION
    )
    assert not unclassified, (
        f"{len(unclassified)} tables carry a patient_id and are in NO list: not erased "
        f"by /api/gdpr/delete, not retained with a reason, not even named as pending. "
        f"An erased patient keeps every row in them, and nobody decided that:\n  "
        + "\n  ".join(unclassified)
    )


def test_the_undecided_list_only_ever_shrinks():
    """A ratchet. Erasure debt may be paid down; it may not be taken on.

    If this fails because the number went UP, a new table was added to
    AWAITING_RETENTION_DECISION instead of being erased or argued for. If it fails
    because the number went DOWN, that is the good direction -- lower the ceiling
    here in the same commit that lowered the debt.
    """
    CEILING = 28
    still_pending = AWAITING_RETENTION_DECISION - _tables_named_in_an_erasure_delete()
    assert len(still_pending) <= CEILING, (
        f"{len(still_pending)} tables await a retention decision, up from {CEILING}. "
        f"Erasure debt grew: {sorted(still_pending - AWAITING_RETENTION_DECISION)}"
    )
    assert len(still_pending) == CEILING, (
        f"{len(still_pending)} tables now await a decision, down from {CEILING} -- "
        f"good. Lower CEILING to {len(still_pending)} in this commit."
    )


@pytest.mark.parametrize(
    "table",
    [
        "patient_identifiers",
        "patient_aliases",
        "patient_vital_signs",
        "patient_lab_results",
    ],
)
def test_the_four_that_were_proven_to_survive_are_erased(table):
    """Named individually because these four were seeded and survived a real 200.

    The rule above subsumes this, but these are the ones with evidence behind
    them rather than inference, and patient_identifiers is the national
    identifier -- the single row that makes an erased record re-identifiable.
    """
    assert table in _tables_named_in_an_erasure_delete(), (
        f"{table} is not erased; a patient who exercised their right to erasure "
        f"keeps it"
    )


def test_retention_reasons_are_not_blank():
    """A retention without an argument is an oversight wearing a allowlist entry."""
    for table, reason in DELIBERATELY_RETAINED.items():
        assert reason and len(reason) > 20, f"{table} is retained without a stated reason"
