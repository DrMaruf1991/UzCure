from pathlib import Path

import pytest

from app.scripts import import_exercise_registry_csv as importer


def row(status="source_review_required"):
    return {
        "ExerciseID": "GERV3_028",
        "CanonicalName": "Continence Mobility Training",
        "Specialty": "geriatric",
        "IdentityStatus": status,
    }


def test_unresolved_source_identity_cannot_pass_validation():
    with pytest.raises(ValueError, match="source_review_required"):
        importer.validate_rows([row()])


def test_direct_conversion_cannot_silently_approve_unresolved_identity():
    with pytest.raises(ValueError, match="source_review_required"):
        importer.row_to_values(row())


def test_apply_rejects_unresolved_identity_before_opening_database(monkeypatch, tmp_path):
    path = tmp_path / "registry.csv"
    path.write_text(
        "ExerciseID,CanonicalName,Specialty,IdentityStatus\n"
        "GERV3_028,Continence Mobility Training,geriatric,source_review_required\n",
        encoding="utf-8",
    )
    monkeypatch.setattr("sys.argv", ["import_registry", "--csv", str(path), "--apply"])

    def unexpected_database():
        pytest.fail("Unresolved source identities must be rejected before opening the database")

    monkeypatch.setattr(importer, "SessionLocal", unexpected_database)
    with pytest.raises(ValueError, match="source_review_required"):
        importer.main()


@pytest.mark.parametrize("status", ["candidate", "", "approved"])
def test_identity_status_is_not_a_clinical_approval_record(status):
    importer.validate_rows([row(status)])
    assert importer.row_to_values(row(status))["approval_status"] == "pending_review"
    assert importer.row_to_values(row(status))["is_active"] is False


def test_current_source_has_six_explicit_unresolved_identities():
    source = (
        Path(__file__).resolve().parents[2] / "data/registry-import/exercise_registry_v5_2461.csv"
    )
    rows = importer.read_rows(source)
    unresolved = {
        r["ExerciseID"] for r in rows if r.get("IdentityStatus") == "source_review_required"
    }
    assert unresolved == {
        "RHEUM_FOOT_015",
        "WRIST_DQ_FINKELSTEIN_STRETCH_001",
        "GERV3_028",
        "BURNV3_015",
        "META_013",
        "PREHV3_006",
    }
    with pytest.raises(ValueError, match="source_review_required"):
        importer.validate_rows(rows)
