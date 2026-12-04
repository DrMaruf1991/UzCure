from copy import deepcopy
from types import SimpleNamespace

import pytest

from app.core.exercise_text_catalogue import reviewed_exercise_text
from app.models.exercise_library import ExerciseLibrary
from app.scripts.import_exercise_registry_csv import row_to_values, validate_rows
from app.scripts.provision_canonical_registry import inspect_readiness, provision, source_rows


class MemorySession:
    def __init__(self, rows=()):
        self.rows = list(rows)

    def get_bind(self):
        return SimpleNamespace(dialect=SimpleNamespace(name="sqlite"))

    def query(self, model):
        assert model is ExerciseLibrary
        return SimpleNamespace(all=lambda: self.rows)

    def add(self, row):
        self.rows.append(row)

    def flush(self):
        pass


def test_empty_schema_is_not_registry_readiness():
    result = inspect_readiness([], source_rows())
    assert not result["catalogue_ready"]
    assert result["present_identities"] == result["active_approved"] == 0


def test_fresh_provision_has_exact_text_but_never_invents_approval():
    db = MemorySession()
    result = provision(db, bootstrap_empty=True)
    assert not result["catalogue_ready"]
    assert (result["created"], result["active_approved"], result["quarantined"]) == (2461, 0, 2461)
    unresolved = {
        r["ExerciseID"] for r in source_rows() if r["IdentityStatus"] == "source_review_required"
    }
    for row in db.rows:
        assert row.instructions == reviewed_exercise_text()[row.exercise_id]["instructions"]
        assert (row.is_active, row.approval_status) == (False, "pending_review")
        if row.exercise_id in unresolved:
            assert row.updated_by == "canonical_bootstrap_quarantine"
        assert row.video_status == "unavailable"
    assert provision(db, bootstrap_empty=True)["created"] == 0


def test_existing_clinician_edits_and_later_approval_are_never_replaced():
    db = MemorySession()
    provision(db)
    row = next(r for r in db.rows if r.approval_status == "pending_review")
    row.approval_status, row.is_active = "approved", True
    row.instructions = {**row.instructions, "en": "Explicit clinician instruction"}
    row.updated_by, row.version = "clinician-17", 9
    before = deepcopy({k: v for k, v in row.__dict__.items() if k != "_sa_instance_state"})
    result = provision(db)
    assert result["catalogue_ready"] and result["quarantined"] == 2460
    assert before == {k: v for k, v in row.__dict__.items() if k != "_sa_instance_state"}


def test_populated_partial_catalogue_does_not_silently_pass_bootstrap_mode():
    row = ExerciseLibrary(**row_to_values(source_rows()[0]))
    db = MemorySession([row])
    result = provision(db, bootstrap_empty=True)
    assert not result["catalogue_ready"] and result["created"] == 0
    assert len(db.rows) == 1


def test_missing_approved_locale_fails_while_pending_row_is_nonofferable():
    db = MemorySession()
    provision(db)
    db.rows[0].is_active, db.rows[0].approval_status = True, "approved"
    db.rows[0].instructions = {"en": "Only one locale"}
    db.rows[1].is_active, db.rows[1].approval_status = True, "pending_review"
    result = inspect_readiness(db.rows, source_rows())
    kinds = {error["kind"] for error in result["errors"]}
    assert not result["catalogue_ready"]
    assert "incomplete_active_instructions" in kinds
    assert "active_identity_not_approved" not in kinds


def test_generic_import_still_rejects_unresolved_identity_and_hydrates_known_text():
    source = source_rows()
    unresolved = next(r for r in source if r["IdentityStatus"] == "source_review_required")
    with pytest.raises(ValueError, match="source_review_required"):
        validate_rows([unresolved])
    with pytest.raises(ValueError, match="source_review_required"):
        row_to_values(unresolved)
    approved = next(r for r in source if r["IdentityStatus"] != "source_review_required")
    assert (
        row_to_values(approved)["instructions"]
        == reviewed_exercise_text()[approved["ExerciseID"]]["instructions"]
    )


@pytest.mark.parametrize("approval", [None, "", "   "])
def test_missing_clinical_approval_never_becomes_approved(approval):
    row = dict(next(r for r in source_rows() if r["IdentityStatus"] != "source_review_required"))
    if approval is not None:
        row["ApprovalStatus"] = approval
    values = row_to_values(row)
    assert values["approval_status"] == "pending_review"
    assert values["is_active"] is False
