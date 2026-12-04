"""Source fidelity, temporal labels and tenant guards for enqueue snapshots."""
from __future__ import annotations

import copy
import json
from datetime import datetime, timezone
from decimal import Decimal
from types import SimpleNamespace

import pytest

from app.features.plan_generation.application.ports import PatientSnapshot
from app.features.plan_generation.domain.entities import GeneratePlanCommand, PlanLanguage
from app.features.plan_generation.domain.errors import TenancyViolation
from app.features.plan_generation.infrastructure import patient_context_snapshot as snapshots
from app.features.plan_generation.jobs.worker import _candidate_case_text, _candidate_source_ids, _candidate_source_texts
from app.models.baseline_assessment import BaselineAssessment
from app.models.patient import Patient
from app.models.patient_allergy import PatientAllergy
from app.models.patient_lab_result import PatientLabResult
from app.models.patient_medication import PatientMedication
from app.models.clinical_document import ClinicalDocument


class Query:
    def __init__(self, rows):
        self.rows, self.predicates = rows, []

    def filter(self, *clauses):
        self.predicates.extend(clauses)
        return self

    def order_by(self, *args):
        return self

    def first(self):
        return next(iter(self.rows), None)

    def one(self):
        assert len(self.rows) == 1
        return self.rows[0]

    def all(self):
        return self.rows


@pytest.fixture
def fixture(monkeypatch):
    recorded = datetime(2025, 1, 2, 9, tzinfo=timezone.utc)
    baseline = BaselineAssessment(id=5, patient_id=1, primary_diagnosis="right knee procedure", functional_level="assisted", updated_at=recorded,
                                  medications=[{"name": "recorded old drug", "dose": "2.5 mg"}], red_flags={"id": "recorded-flag", "present": False},
                                  stroke_specific={"id": "clinical-scale-id", "side": "left"})
    medications = [
        PatientMedication(id=7, patient_id=1, clinic_id=2, drug_name="current drug", dose="5 mg", frequency="twice daily", route="oral",
                          is_active=True, reconciliation_status="reconciled", source="doctor", updated_at=recorded),
        PatientMedication(id=8, patient_id=1, clinic_id=2, drug_name="historical drug", dose="1 mg", is_active=False,
                          reconciliation_status="reconciled", source="doctor", updated_at=recorded),
        PatientMedication(id=9, patient_id=1, clinic_id=2, drug_name="proposed drug", dose="3 mg", is_active=False,
                          reconciliation_status="pending", source="ai_plan", updated_at=recorded),
    ]
    allergies = [PatientAllergy(id=3, patient_id=1, allergy_type="DRUG", allergen="penicillin", severity="SEVERE", reported_at=recorded, reported_by="PRIVATE REPORTER")]
    labs = [PatientLabResult(id=4, patient_id=1, test_name="potassium", value=Decimal("6.100"), unit="mmol/L", is_current=False, collected_at=recorded)]
    queries = {
        Patient: Query([SimpleNamespace(updated_at=recorded)]), BaselineAssessment: Query([baseline]),
        PatientMedication: Query(medications), PatientAllergy: Query(allergies), PatientLabResult: Query(labs),
    }
    db = SimpleNamespace(query=lambda model: queries[model])
    control = {"assigned": True, "reads": 0}
    clinical_context = {"recent_daily_logs": [{"log_date": "2025-01-02", "pain_score": i % 10} for i in range(45)],
                        "stroke_specific": {"id": "clinical-scale-id", "side": "left"}}

    class Repo:
        def __init__(self, supplied_db, *, history_limit):
            assert supplied_db is db and history_limit is None

        async def doctor_has_patient(self, **kwargs):
            assert kwargs == {"patient_id": 1, "clinic_id": 2, "doctor_id": 3}
            return control["assigned"]

        async def get_for_generation(self, **kwargs):
            control["reads"] += 1
            return PatientSnapshot(patient_id=1, display_name="PRIVATE PATIENT NAME", primary_language=PlanLanguage.RU,
                                   gender="female", age_years=41, diagnosis="recorded diagnosis", allergies=["penicillin"],
                                   comorbidities=[], known_medications=[], clinical_context=clinical_context)

    async def inline(func):
        return func()
    monkeypatch.setattr(snapshots, "SqlPatientRepo", Repo)
    monkeypatch.setattr(snapshots, "db_in_thread", inline)
    return db, queries, control


@pytest.mark.asyncio
async def test_snapshot_keeps_medication_status_dose_historical_labs_and_full_history(fixture):
    db, queries, _ = fixture
    result = await snapshots.assemble_patient360_snapshot(db, patient_id=1, clinic_id=2, doctor_id=3)
    by_id = {row["source_id"]: row for row in result["sources"]}
    assert by_id["patient360:medication:7"]["temporal_status"] == "current_flagged_record"
    assert by_id["patient360:medication:8"]["temporal_status"] == "historical_or_inactive_record"
    assert by_id["patient360:medication:9"]["temporal_status"] == "unreconciled_proposal"
    # Sources are labelled English lines now, not a JSON dump: the assertions
    # below were rewritten from `json.loads(text)["recorded_data"][...]` to
    # the lines a clinician (and the verbatim fact gate) actually reads.
    current = by_id["patient360:medication:7"]["text"].splitlines()
    assert "Dose: 5 mg" in current and "Frequency: twice daily" in current and "Route: oral" in current
    assert by_id["patient360:baseline:5"]["recorded_at"].startswith("2025-01-02")
    assert by_id["patient360:baseline:5"]["temporal_status"] == "historical_baseline_record"
    assert by_id["patient360:lab:4"]["temporal_status"] == "historical_or_superseded_result"
    assert "Result: 6.100 mmol/L" in by_id["patient360:lab:4"]["text"].splitlines()
    assert by_id["patient360:context:recent_daily_logs"]["text"].count("\nDaily log ") == 45
    # The repository's copy of a baseline column is not resent beside the
    # baseline source that already carries it; the scale still reaches layer 1.
    assert "patient360:context:stroke_specific" not in by_id
    assert "Stroke-specific findings: id: clinical-scale-id; side: left" in by_id["patient360:baseline:5"]["text"]
    assert "PRIVATE PATIENT NAME" not in json.dumps(result)
    assert "PRIVATE REPORTER" not in json.dumps(result)
    for model, query in queries.items():
        joined = " ".join(str(clause) for clause in query.predicates)
        assert "clinic_id" in joined, model.__name__


@pytest.mark.asyncio
async def test_unassigned_doctor_cannot_even_read_chart_snapshot(fixture):
    db, queries, control = fixture
    control["assigned"] = False
    with pytest.raises(TenancyViolation):
        await snapshots.assemble_patient360_snapshot(db, patient_id=1, clinic_id=2, doctor_id=3)
    assert control["reads"] == 0 and not any(query.predicates for query in queries.values())


@pytest.mark.asyncio
async def test_capture_time_changes_without_changing_clinical_content_identity(fixture):
    db, _, _ = fixture
    first = await snapshots.assemble_patient360_snapshot(db, patient_id=1, clinic_id=2, doctor_id=3)
    second = await snapshots.assemble_patient360_snapshot(db, patient_id=1, clinic_id=2, doctor_id=3)
    assert first["content_sha256"] == second["content_sha256"]
    assert first["sources"] == second["sources"]


@pytest.mark.asyncio
async def test_worker_preserves_case_and_maps_every_snapshot_source_without_clinical_rewrite(fixture):
    db, _, _ = fixture
    snapshot = await snapshots.assemble_patient360_snapshot(db, patient_id=1, clinic_id=2, doctor_id=3)
    original = "  Original clinical narrative; RIGHT arm; medication 5 mg.\n\n"
    command = GeneratePlanCommand(doctor_id=3, clinic_id=2, patient_id=1, case_history_text=original, patient_context_snapshot=snapshot)
    assert command.case_history_text == original
    assert _candidate_case_text(command).startswith(original)
    texts, ids = _candidate_source_texts(command), _candidate_source_ids(command)
    assert texts["case_history"] == original
    for source in snapshot["sources"]:
        assert source["source_id"] in ids
        assert texts[source["source_id"]] == source["text"]
        assert source["text"] in _candidate_case_text(command)
    with pytest.raises(TenancyViolation):
        _candidate_case_text(command.model_copy(update={"patient_id": 999}))
    corrupt = copy.deepcopy(snapshot)
    corrupt["sources"][0]["text"] = "another patient's data"
    with pytest.raises(TenancyViolation):
        snapshots.snapshot_sources(corrupt, patient_id=1, clinic_id=2, doctor_id=3)


@pytest.mark.asyncio
async def test_attached_document_is_captured_in_full_with_exact_citable_text(fixture):
    db, queries, _ = fixture
    full_text = "  Историческая выписка\n" + "полный документ " * 6000 + "\nFINAL: LEFT ankle, medication 2.5 mg.  "
    queries[ClinicalDocument] = Query([ClinicalDocument(id=17, patient_id=1, clinic_id=2,
        extracted_text=full_text, document_kind="discharge", extraction_method="text",
        created_at=datetime(2025, 1, 2, tzinfo=timezone.utc))])
    snapshot = await snapshots.assemble_patient360_snapshot(db, patient_id=1, clinic_id=2, doctor_id=3, document_id=17)
    command = GeneratePlanCommand(doctor_id=3, clinic_id=2, patient_id=1, document_id=17,
        case_history_text="Original submitted case history is preserved.", patient_context_snapshot=snapshot)
    assert _candidate_source_texts(command)["document:17"] == full_text
    assert full_text in _candidate_case_text(command)
    assert set(_candidate_source_ids(command)) == set(_candidate_source_texts(command))
    predicates = " ".join(str(clause) for clause in queries[ClinicalDocument].predicates)
    assert "patient_id" in predicates and "clinic_id" in predicates
    # Mutating the chart after enqueue does not change a transport replay.
    queries[ClinicalDocument].rows[0].extracted_text = "Changed after original enqueue"
    assert _candidate_source_texts(command)["document:17"] == full_text


def test_legacy_document_job_without_text_stops_before_intake_dispatch():
    command = GeneratePlanCommand(doctor_id=3, clinic_id=2, patient_id=1, document_id=17,
        case_history_text="Original submitted case history is preserved.")
    from app.features.plan_generation.domain.errors import DomainError
    with pytest.raises(DomainError, match="document"):
        _candidate_case_text(command)


@pytest.mark.asyncio
async def test_the_baseline_carries_diagnoses_comorbidities_and_functional_status(fixture):
    """§G: the three chart categories Patient 360 is judged on, end to end.

    The snapshot's medication, allergy, lab and document sources were pinned
    above; the BASELINE source was not, so the record's diagnosis, its
    secondary diagnoses, the comorbidity list and the functional status could
    all have stopped reaching the generator without a failing test — and a plan
    authored without them is authored for a different patient.
    """
    db, queries, _ = fixture
    queries[BaselineAssessment] = Query(
        [
            BaselineAssessment(
                id=5,
                patient_id=1,
                primary_diagnosis="Left MCA infarct",
                diagnosis_icd10="I63.5",
                diagnosis_date=datetime(2024, 11, 3, tzinfo=timezone.utc),
                secondary_diagnoses=["Hypertension", "Type 2 diabetes"],
                comorbidities=["hypertension", "t2dm", "obesity"],
                comorbidities_details="BMI 33; HbA1c 8.1% three months ago.",
                functional_level="assisted",
                mobility_status="walks 10m with a frame",
                baseline_pain=4,
                baseline_function=38,
                updated_at=datetime(2025, 1, 2, 9, tzinfo=timezone.utc),
            )
        ]
    )

    result = await snapshots.assemble_patient360_snapshot(db, patient_id=1, clinic_id=2, doctor_id=3)
    baseline = next(s for s in result["sources"] if s["kind"] == "baseline_assessment")
    lines = baseline["text"].splitlines()

    # Diagnoses and stage
    assert "Primary diagnosis: Left MCA infarct" in lines
    assert "ICD-10: I63.5" in lines
    assert "Secondary diagnoses: Hypertension, Type 2 diabetes" in lines
    # Comorbidities
    assert "Comorbidities: hypertension, t2dm, obesity" in lines
    assert any(line.startswith("Comorbidity details: ") and "HbA1c" in line for line in lines)
    # Functional status
    assert "Functional level: assisted" in lines
    assert "Mobility status: walks 10m with a frame" in lines
    assert "Baseline function score: 38" in lines

    # And it is labelled for what it is: a baseline is not today's status.
    assert baseline["temporal_status"] == "historical_baseline_record"


# ---------------------------------------------------------------------------
# The defect class reproduced on staging job 3461c1af (2026-09-29, bdc0f7c7):
# every column of every row went to layer 1 as indented JSON, so the doctor's
# "What the case states" panel showed `"primary_language": "uz"` under
# Diagnosis and the caregiver link's permission flags under home and social
# context. These tests fail against that renderer.
# ---------------------------------------------------------------------------

_NOISE = ("primary_language", '"uz"', "record_kind", "recorded_data", "{", "}", "null", "None")


def _texts(result):
    return {row["source_id"]: row["text"] for row in result["sources"]}


@pytest.mark.asyncio
async def test_a_language_setting_is_not_a_chart_fact_and_an_empty_profile_is_absent(fixture, monkeypatch):
    """Patient 1 on staging: no diagnosis, sex or age; only `primary_language='uz'`."""
    db, queries, _ = fixture

    class Repo(snapshots.SqlPatientRepo):
        async def get_for_generation(self, **kwargs):
            return PatientSnapshot(patient_id=1, display_name="", primary_language=PlanLanguage.UZ, gender=None,
                                   age_years=None, diagnosis=None, allergies=[], comorbidities=[], known_medications=[],
                                   clinical_context={"caregiver_support": [{"relation_type": "family", "can_view_exercises": True,
                                                                             "can_receive_alerts": True, "can_log_exercises": True,
                                                                             "accepted": True}]})
    monkeypatch.setattr(snapshots, "SqlPatientRepo", Repo)
    queries[BaselineAssessment] = Query([]); queries[PatientMedication] = Query([])
    queries[PatientAllergy] = Query([]); queries[PatientLabResult] = Query([])

    result = await snapshots.assemble_patient360_snapshot(db, patient_id=1, clinic_id=2, doctor_id=3)
    texts = _texts(result)
    assert "patient360:profile" not in texts, "nothing recorded means no profile source, not a language line"
    joined = "\n".join(texts.values())
    for token in _NOISE:
        assert token not in joined, token
    assert texts["patient360:context:caregiver_support"].splitlines()[1:] == ["Caregiver 1: Relationship: family"]
    for flag in ("can_view_exercises", "can_receive_alerts", "can_log_exercises", "accepted", "true", "True"):
        assert flag not in texts["patient360:context:caregiver_support"], flag


@pytest.mark.asyncio
async def test_the_profile_carries_diagnosis_sex_age_and_home_caregiver_but_no_settings(fixture):
    db, queries, _ = fixture
    queries[Patient] = Query([SimpleNamespace(updated_at=datetime(2025, 1, 2, 9, tzinfo=timezone.utc), gender_identity="female",
                                              has_caregiver=True, caregiver_relationship="spouse", primary_language="uz-cyrl",
                                              literacy_level="low", connectivity_type="2g", enrollment_status="active",
                                              cohort="pilot-A", region_type="rural")])
    result = await snapshots.assemble_patient360_snapshot(db, patient_id=1, clinic_id=2, doctor_id=3)
    lines = _texts(result)["patient360:profile"].splitlines()
    assert lines[0] == ("Record: patient_chart_profile — Temporal status: "
                        "recorded_profile_not_a_current_clinical_attestation — Recorded at: 2025-01-02T09:00:00+00:00")
    assert lines[1:] == [
        "Diagnosis (as recorded): recorded diagnosis",
        "Sex/gender (as recorded): female",
        "Age at snapshot (years): 41",
        "Caregiver available at home (as recorded): yes",
        "Caregiver relationship (as recorded): spouse",
    ]
    text = "\n".join(lines)
    for setting in ("uz-cyrl", "literacy", "2g", "enrollment", "pilot-A", "rural", "primary_language"):
        assert setting not in text, setting


@pytest.mark.asyncio
async def test_a_medication_row_yields_name_dose_and_status_lines_without_internal_columns(fixture):
    db, queries, _ = fixture
    recorded = datetime(2025, 1, 2, 9, tzinfo=timezone.utc)
    queries[PatientMedication] = Query([PatientMedication(
        id=7, patient_id=1, clinic_id=2, drug_name="apixaban", medication_name="apixaban", dose="5 mg", frequency="twice daily",
        route="oral", dose_times=["08:00", "20:00"], notes="held before dental work", intended_indication="atrial fibrillation",
        indication_status="unverified", supporting_guidelines="GUIDELINE PROSE", evidence_strength="B",
        schedule_source_json={"original": "BID"}, is_active=True, start_date=datetime(2024, 12, 1, tzinfo=timezone.utc),
        reconciliation_status="reconciled", source="doctor", entered_by=99, created_at=recorded, updated_at=recorded)])
    result = await snapshots.assemble_patient360_snapshot(db, patient_id=1, clinic_id=2, doctor_id=3)
    lines = _texts(result)["patient360:medication:7"].splitlines()
    assert lines == [
        "Record: medication_record — Temporal status: current_flagged_record — Recorded at: 2025-01-02T09:00:00+00:00",
        "Medication: apixaban",
        "Dose: 5 mg",
        "Frequency: twice daily",
        "Route: oral",
        "Dose times: 08:00, 20:00",
        "Indication: atrial fibrillation",
        "Start date: 2024-12-01T00:00:00+00:00",
        "Status: active",
        "Recorded by (role): doctor",
        "Notes: held before dental work",
    ]
    text = "\n".join(lines)
    for internal in ("schedule_source_json", "BID", "GUIDELINE PROSE", "evidence_strength", "indication_status", "unverified",
                     "entered_by", "99", "created_at", "updated_at", "medication_name", "reconciliation_status"):
        assert internal not in text, internal


@pytest.mark.asyncio
async def test_null_and_empty_fields_are_omitted_not_printed(fixture):
    db, queries, _ = fixture
    recorded = datetime(2025, 1, 2, 9, tzinfo=timezone.utc)
    queries[PatientMedication] = Query([PatientMedication(id=8, patient_id=1, clinic_id=2, drug_name="metformin", medication_name="metformin",
                                                          dose=None, frequency="", route="   ", notes=None, dose_times=[], is_active=False,
                                                          reconciliation_status="pending", source="doctor", updated_at=recorded)])
    queries[PatientLabResult] = Query([PatientLabResult(id=4, patient_id=1, test_name="HbA1c", value=Decimal("8.100"), unit="%",
                                                        reference_min=None, reference_max=Decimal("6.500"), is_abnormal=True,
                                                        abnormal_direction="HIGH", is_current=True, collected_at=None, notes=None)])
    result = await snapshots.assemble_patient360_snapshot(db, patient_id=1, clinic_id=2, doctor_id=3)
    texts = _texts(result)
    assert texts["patient360:medication:8"].splitlines()[1:] == [
        "Medication: metformin", "Status: inactive", "Recorded by (role): doctor", "Reconciliation: pending"]
    assert texts["patient360:lab:4"].splitlines() == [
        "Record: laboratory_result — Temporal status: current_flagged_result",
        "Test: HbA1c", "Result: 8.100 %", "Reference range: ? to 6.500", "Abnormal: yes (HIGH)"]
    for token in ("null", "None", "Dose:", "Frequency:", "Route:", "Notes:", "Collected at:"):
        assert token not in texts["patient360:medication:8"] + texts["patient360:lab:4"], token


@pytest.mark.asyncio
async def test_rendering_is_deterministic_regardless_of_nested_key_order(fixture):
    db, queries, _ = fixture
    recorded = datetime(2025, 1, 2, 9, tzinfo=timezone.utc)

    def baseline(**json_columns):
        return BaselineAssessment(id=5, patient_id=1, primary_diagnosis="stroke", functional_level="assisted",
                                  updated_at=recorded, **json_columns)
    queries[BaselineAssessment] = Query([baseline(red_flags={"present": False, "id": "recorded-flag"},
                                                  safety_thresholds={"spo2_min": 92, "hr_max": 130})])
    first = await snapshots.assemble_patient360_snapshot(db, patient_id=1, clinic_id=2, doctor_id=3)
    queries[BaselineAssessment] = Query([baseline(red_flags={"id": "recorded-flag", "present": False},
                                                  safety_thresholds={"hr_max": 130, "spo2_min": 92})])
    second = await snapshots.assemble_patient360_snapshot(db, patient_id=1, clinic_id=2, doctor_id=3)
    third = await snapshots.assemble_patient360_snapshot(db, patient_id=1, clinic_id=2, doctor_id=3)
    assert first["sources"] == second["sources"] == third["sources"]
    assert first["content_sha256"] == second["content_sha256"] == third["content_sha256"]
    lines = _texts(first)["patient360:baseline:5"].splitlines()
    assert "Red flags: id: recorded-flag; present: no" in lines
    assert "Safety thresholds: hr_max: 130; spo2_min: 92" in lines


def test_every_context_key_the_repository_can_emit_has_an_allow_list():
    """The generic fallback in `context_source_lines` must never fire in this codebase.

    It exists so a new repository column is not silently dropped from
    generation; this test makes adding one a deliberate allow-list decision.
    """
    from app.features.plan_generation.infrastructure.patient_repo import _build_clinical_context

    def row(**values):
        return SimpleNamespace(**values)
    when = datetime(2025, 1, 2, 9, tzinfo=timezone.utc)
    context = _build_clinical_context(
        BaselineAssessment(id=5, patient_id=1, primary_diagnosis="x", functional_level="assisted", diagnosis_date=when,
                           mobility_status="m", baseline_pain=1, baseline_function=2, red_flags={"a": 1}, red_flags_notes="n",
                           absolute_contraindications="a", relative_contraindications="r", comorbidities_details="c",
                           safety_thresholds={"b": 2}, patient_goals="p", clinical_goals="g", modified_rankin_scale=1,
                           modified_ashworth_scale={"c": 3}, barthel_index=1, borg_dyspnea_baseline=1, sitting_balance_seconds=1,
                           standing_balance_seconds=1, transfer_level="t", walking_distance_meters=1, walking_aid="w",
                           bladder_status="b", stroke_specific={"d": 4}, cardiac_specific={"e": 5}, secondary_diagnoses=["s"],
                           diagnosis_details="d"),
        [row(test_name="k", loinc_code=None, value=Decimal("1"), unit="u", reference_min=None, reference_max=None,
             is_abnormal=False, abnormal_direction=None, collected_at=when, reported_by="lab")],
        daily_logs=[row(log_date=when.date(), pain_score=1, pain_location=None, pain_notes=None, fatigue_level=None,
                        has_swelling=None, swelling_location=None, felt_safe=None, something_wrong=False,
                        something_wrong_description=None, tasks_assigned=0, tasks_completed=0, mood_score=None, notes=None,
                        flare_type=None, flare_reason=None)],
        outcomes=[row(assessment_type="t", assessment_tool="t", score_value=1, score_max=2, score_unit="u", body_region="b",
                      side="l", notes=None, assessed_at=when)],
        plans=[row(version_number=1, status="s", is_current_version=True, is_approved=True, approved_at=when, diagnosis="d",
                   diagnosis_stage="s", current_phase_number=1, baseline_mobility="m", baseline_pain_score=1,
                   baseline_adl_score=1, baseline_endurance="e", fall_risk="f", osteoporosis_risk="o", frailty_risk="f",
                   bleeding_risk="b", weight_bearing_status="w", rom_restrictions="r", activity_precautions="a",
                   red_flags="r", stop_criteria="s", emergency_protocol="e")],
        caregivers=[row(relation_type="spouse", can_view_exercises=True, can_receive_alerts=True, can_log_exercises=True,
                        accepted_at=when)],
        vitals=[row(systolic_bp=1, diastolic_bp=1, heart_rate=1, respiratory_rate=1, temperature=None, spo2=1,
                    blood_glucose=None, weight_kg=None, height_cm=None, position="p", is_resting=True, notes=None,
                    recorded_at=when)],
        caregiver_observations=[row(observation_date=when.date(), observation_text="o")],
        nurse_visits=[row(visit_type="v", scheduled_date=when.date(), scheduled_time="09:00", status="s", priority="p",
                          notes=None, outcome=None, vitals=None, completed_at=None)],
    )
    known = set(snapshots._CONTEXT_LISTS) | snapshots._BASELINE_CONTEXT_KEYS | {snapshots._LAB_CONTEXT_KEY}
    assert set(context) <= known, set(context) - known
    # And the repository's caregiver entry renders to relation only.
    assert snapshots.context_source_lines("caregiver_support", context["caregiver_support"]) == [
        "Caregiver 1: Relationship: spouse"]


@pytest.mark.asyncio
async def test_readable_lines_are_quotable_by_the_deterministic_fact_gate(fixture):
    from app.features.plan_generation.application.llm_functions import validate_assessed_fact_source_quotes

    db, _, _ = fixture
    snapshot = await snapshots.assemble_patient360_snapshot(db, patient_id=1, clinic_id=2, doctor_id=3)
    command = GeneratePlanCommand(doctor_id=3, clinic_id=2, patient_id=1, case_history_text="Submitted case history text here.",
                                  patient_context_snapshot=snapshot)
    texts = _candidate_source_texts(command)
    facts = [
        {"source_id": "patient360:medication:7", "source_quote": "Dose: 5 mg"},
        {"source_id": "patient360:medication:7", "source_quote": "Medication: current drug\nDose: 5 mg\nFrequency: twice daily"},
        {"source_id": "patient360:allergy:3", "source_quote": "Allergen: penicillin"},
        {"source_id": "patient360:lab:4", "source_quote": "Result: 6.100 mmol/L"},
        {"source_id": "patient360:baseline:5", "source_quote": "Primary diagnosis: right knee procedure"},
        {"source_id": "patient360:context:recent_daily_logs", "source_quote": "Daily log 2: Date: 2025-01-02 — Pain score (0-10): 1"},
    ]
    assert validate_assessed_fact_source_quotes(facts, texts) == []
    assert validate_assessed_fact_source_quotes(
        [{"source_id": "patient360:medication:7", "source_quote": "Dose: 50 mg"}], texts)[0]["code"] == "SOURCE_QUOTE_MISMATCH"
    assert validate_assessed_fact_source_quotes(
        [{"source_id": "patient360:profile", "source_quote": "primary_language"}], texts)[0]["code"] == "SOURCE_QUOTE_MISMATCH"
