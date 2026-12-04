"""OM-87: no medication list is computed for a reader that does not exist.

PatientSnapshot.known_medications was loaded for every generation (an extra patient_medications
query plus the baseline medication names) and read by nothing in the engine, while comments in the
plan writer and the medication model said `is_active` decides which medicines "feed the next plan's
safety reasoning" through it. The medicines Call 1 reads come from the Patient360 snapshot, which
supplies every chart row except this system's own unreconciled proposals
(patient_context_snapshot.assemble_patient360_snapshot, the provenance filter), whatever `is_active`
says. The dead field and its load are gone and the comments name the real gate.
"""
from __future__ import annotations

import inspect
from pathlib import Path

from app.features.plan_generation.application import ports
from app.features.plan_generation.infrastructure import patient_repo

ROOT = Path(__file__).resolve().parents[2]


def test_the_snapshot_carries_no_unread_medication_list():
    # The parallel PatientSnapshot is gone altogether (C5-7): nothing carries the list.
    assert not hasattr(ports, "PatientSnapshot")
    assert "known_medications" not in inspect.getsource(ports)


def test_the_repository_loads_no_medication_names_for_it():
    source = inspect.getsource(patient_repo.SqlPatientRepo)
    assert "known_meds" not in source and "PatientMedication" not in source


def test_no_comment_claims_a_known_medications_reader():
    for relative in (
        "app/features/plan_generation/infrastructure/plan_writer.py",
        "app/models/patient_medication.py",
    ):
        assert "known_medications" not in (ROOT / relative).read_text(encoding="utf-8"), relative
