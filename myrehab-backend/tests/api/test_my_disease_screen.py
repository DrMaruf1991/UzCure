"""The "MyDisease" screen composer, for the parts that are logic and not mapping.

Four things in `patient_my_disease` can be wrong while every field still
serialises: which day of recovery the patient is told they are on, whether a
card the safety firewall rejected reaches them anyway, whether the article used
as the hero is also listed as a question, and whether the PERSONALIZED badge
lights up for content that matched nothing about them.

`education_registry` is never built here. Its `conditions_icd10` / `phases`
columns are PostgreSQL ARRAYs that SQLite cannot render, which is the same
reason `_fetch_education_entries` carries a Python-side fallback — so, as in
`test_patient_education_endpoints`, that one call is stubbed and the rows it
would have returned are passed in detached.
"""

from datetime import date, datetime, timedelta, timezone
from types import SimpleNamespace

import pytest

from app.api.endpoints import patient_my_disease
from app.api.endpoints.patient_my_disease import (
    _explainer_from_card,
    _read_minutes,
    _recovery_day,
    _summarise,
)
from app.models.baseline_assessment import BaselineAssessment
from app.models.education_entry import EducationEntry
from app.models.patient import Patient
from app.models.patient_allergy import PatientAllergy
from app.models.patient_education_card import PatientEducationCard
# Patient eagerly loads its enrollment history, so every engine below needs
# this table whether or not the test reads it.
from app.models.patient_enrollment_event import PatientEnrollmentEvent
from app.models.patient_lab_result import PatientLabResult
from app.models.patient_medication import PatientMedication
from app.models.rehab_plan import RehabPlan
from app.models.rehab_progress import RehabProgress
from tests.fixture_schema import create_tables

TODAY = date(2026, 9, 5)

# Everything build_patient_education_profile reads while assembling the
# "why this applies to you" footer.
_PROFILE_TABLES = (
    BaselineAssessment.__table__,
    PatientMedication.__table__,
    PatientAllergy.__table__,
    PatientLabResult.__table__,
    RehabPlan.__table__,
)


def _session(*tables):
    from sqlalchemy import create_engine
    from sqlalchemy.orm import sessionmaker

    engine = create_engine("sqlite://")
    create_tables(engine, (Patient.__table__, PatientEnrollmentEvent.__table__, *tables))
    return sessionmaker(bind=engine)()


def _patient(db, *, enrolled_at=datetime(2026, 8, 1, tzinfo=timezone.utc), diagnosis=None):
    db.add(
        Patient(
            id=1,
            user_id=501,
            clinic_id=10,
            enrollment_status="active",
            enrolled_at=enrolled_at,
            diagnosis=diagnosis,
        )
    )
    db.commit()
    return db.query(Patient).filter(Patient.id == 1).one()


# ---------------------------------------------------------------------------
# Which day of recovery the patient is told they are on
# ---------------------------------------------------------------------------


@pytest.fixture
def day_db(monkeypatch):
    monkeypatch.setattr(patient_my_disease, "clinic_today", lambda: TODAY)
    db = _session(RehabProgress.__table__)
    try:
        yield db
    finally:
        db.close()


def test_the_day_is_calendar_time_not_the_days_the_patient_logged(day_db):
    """The reason this does not read `RehabProgress.current_day`.

    That column only advances when the patient calls
    `POST /api/patient/progress/complete-day`. A patient who stopped logging
    after a week would be told they are on day 8 of a stroke they had 34 days
    ago — on the one screen whose promise is "your case history, explained
    clearly".
    """
    patient = _patient(day_db)
    day_db.add(
        RehabProgress(
            patient_id=1,
            plan_id=3,
            current_day=8,  # eight days ever logged
            current_phase=2,
            plan_start_date=TODAY - timedelta(days=33),
        )
    )
    day_db.commit()

    assert _recovery_day(day_db, patient, None) == 34


def test_reading_the_screen_does_not_open_a_progress_record(day_db):
    """`GET /api/patient/progress` inserts a RehabProgress row as a side effect
    of being read. Opening an explainer must not create clinical state."""
    patient = _patient(day_db)

    day = _recovery_day(day_db, patient, None)

    assert day == 36  # falls back to enrolment: 2026-08-01 -> 2026-09-05
    assert day_db.query(RehabProgress).count() == 0


def test_the_first_day_is_day_one_and_a_future_start_never_goes_below_it(day_db):
    patient = _patient(day_db)
    day_db.add(RehabProgress(patient_id=1, plan_start_date=TODAY))
    day_db.commit()
    assert _recovery_day(day_db, patient, None) == 1

    day_db.query(RehabProgress).update({"plan_start_date": TODAY + timedelta(days=3)})
    day_db.commit()
    assert _recovery_day(day_db, patient, None) == 1


def test_the_day_always_lands_because_enrolment_is_never_null(day_db):
    """`patients.enrolled_at` is NOT NULL with a server default, so passing None
    does not produce a patient without a date — it produces one enrolled today.
    The empty-day branch exists only for a record that carries no date at all,
    and a fabricated "Day 1" there would tell a patient their recovery started
    this morning."""
    patient = _patient(day_db, enrolled_at=None)
    assert patient.enrolled_at is not None
    assert _recovery_day(day_db, patient, None) == 1

    undated = SimpleNamespace(id=999, enrolled_at=None)
    assert _recovery_day(day_db, undated, None) is None


def test_a_timestamp_just_before_midnight_utc_is_already_tomorrow_in_tashkent(day_db):
    """Tashkent is UTC+5, so a plan stamped 21:00 UTC started on the NEXT
    clinic day. Reading `.date()` off the raw UTC value would report an extra
    day of recovery for every patient enrolled after 19:00 local."""
    patient = _patient(day_db, enrolled_at=datetime(2026, 9, 4, 21, 0, tzinfo=timezone.utc))
    assert _recovery_day(day_db, patient, None) == 1  # 2026-09-05 in Tashkent


# ---------------------------------------------------------------------------
# The hero card
# ---------------------------------------------------------------------------


@pytest.fixture
def card_db():
    db = _session(PatientEducationCard.__table__)
    try:
        _patient(db)
        yield db
    finally:
        db.close()


def _card(db, *, card_id, delivered_days_ago=0, **kwargs):
    fields = dict(
        id=card_id,
        patient_id=1,
        theme_type="condition_explainer",
        title_en="What happened to me?",
        content_en="A blood vessel in your brain was blocked. " * 3,
        delivered_at=datetime(2026, 9, 5, tzinfo=timezone.utc)
        - timedelta(days=delivered_days_ago),
        firewall_status="PASSED",
        retraction_status="CLEAR",
    )
    fields.update(kwargs)
    db.add(PatientEducationCard(**fields))
    db.commit()


def test_a_card_the_firewall_rejected_is_not_the_explainer(card_db):
    _card(card_db, card_id=1, firewall_status="REJECTED")
    assert _explainer_from_card(card_db, 1, "en") is None


def test_a_card_whose_source_was_retracted_is_not_the_explainer(card_db):
    _card(card_db, card_id=1, retraction_status="RETRACTED")
    assert _explainer_from_card(card_db, 1, "en") is None


def test_a_card_about_something_else_is_not_a_condition_explainer(card_db):
    _card(card_db, card_id=1, theme_type="medication_guide")
    assert _explainer_from_card(card_db, 1, "en") is None


def test_the_newest_explainer_wins(card_db):
    _card(card_db, card_id=1, delivered_days_ago=30, title_en="Old")
    _card(card_db, card_id=2, delivered_days_ago=1, title_en="New")

    explainer = _explainer_from_card(card_db, 1, "en")

    assert explainer.card_id == 2
    assert explainer.title == "New"


def test_the_card_carries_its_own_read_time_rather_than_an_estimate(card_db):
    _card(card_db, card_id=1, read_time_minutes=4, content_en="short")
    assert _explainer_from_card(card_db, 1, "en").read_minutes == 4


def test_a_cyrillic_reader_gets_uzbek_not_english(card_db):
    """The cards table has no uz-Cyrl columns. Latin Uzbek is readable to that
    audience; English is not."""
    _card(card_db, card_id=1, title_uz="Menga nima bo'ldi?", content_uz="Qon tomiri berkildi.")

    explainer = _explainer_from_card(card_db, 1, "uz-Cyrl")

    assert explainer.title == "Menga nima bo'ldi?"
    assert explainer.summary == "Qon tomiri berkildi."


# ---------------------------------------------------------------------------
# Summary and read time
# ---------------------------------------------------------------------------


def test_a_short_explainer_is_shown_whole_and_unmarked():
    text = "A blood vessel in your brain was blocked. Your right side is weak."
    assert _summarise(text) == text


def test_a_long_explainer_is_cut_at_a_sentence_not_mid_word():
    body = ("The vessel was blocked. " * 12) + "This tail is dropped."
    summary = _summarise(body)
    assert summary.endswith("blocked.")
    assert "This tail" not in summary
    assert len(summary) <= 240


def test_an_unbroken_wall_of_text_still_ends_on_a_word():
    summary = _summarise("word " * 200)
    assert summary.endswith("…")
    assert not summary.rstrip("…").endswith(" ")


def test_an_article_shorter_than_a_minute_still_reads_as_one_minute():
    """`round()` alone would report a 30-word card as "Read · 0 minutes"."""
    assert _read_minutes("word " * 30) == 1
    assert _read_minutes("") == 1
    assert _read_minutes("word " * 800) == 4


# ---------------------------------------------------------------------------
# The whole screen
# ---------------------------------------------------------------------------


def _entry(entry_id, education_id, title, content, category, codes=("I63",)):
    """A registry row as `_fetch_education_entries` would hand it back.

    Detached on purpose — see the module docstring.
    """
    return EducationEntry(
        id=entry_id,
        education_id=education_id,
        title_en=title,
        content_en=content,
        category=category,
        conditions_icd10=list(codes) if codes else None,
        is_mandatory=category == "condition",
        cognitive_level="SIMPLE",
    )


def _registry(*entries):
    return lambda db, category, conditions, current_phase: list(entries)


DEFAULT_ENTRIES = (
    lambda: _entry(
        1,
        "EDU-STROKE-001",
        "What happened to me?",
        "A blood vessel in your brain was blocked. " * 4,
        "condition",
    ),
    lambda: _entry(
        2,
        "EDU-MED-001",
        "Why do I take these tablets?",
        "They keep your blood thin.",
        "medication",
    ),
)


@pytest.fixture
def screen_db(monkeypatch):
    monkeypatch.setattr(patient_my_disease, "clinic_today", lambda: TODAY)
    monkeypatch.setattr(
        patient_my_disease,
        "_fetch_education_entries",
        _registry(*(make() for make in DEFAULT_ENTRIES)),
    )
    db = _session(PatientEducationCard.__table__, RehabProgress.__table__, *_PROFILE_TABLES)
    try:
        _patient(db, diagnosis="Ischemic stroke")
        db.add(RehabProgress(patient_id=1, plan_start_date=TODAY - timedelta(days=33)))
        db.add(
            RehabPlan(
                id=3,
                patient_id=1,
                clinic_id=10,
                diagnosis="Ischemic stroke",
                status="active",
                is_current_version=True,
                total_phases=4,
                current_phase_number=2,
                ai_raw_response={
                    "phases": [
                        {"phase_number": 1, "phase_name": "Early recovery"},
                        {"phase_number": 2, "phase_name": "Building strength"},
                        {"phase_number": 3, "phase_name": "Walking further"},
                        {"phase_number": 4, "phase_name": "Back to life"},
                    ]
                },
            )
        )
        db.commit()
        yield db
    finally:
        db.close()


def _screen(db, lang="en", **kwargs):
    # `lang` is passed explicitly: called directly, the parameter default is the
    # FastAPI Query object that a real request would have already resolved.
    return patient_my_disease.get_my_disease(
        lang=lang,
        current_user=SimpleNamespace(id=501, role="patient"),
        db=db,
        clinic_id=10,
        **kwargs,
    )


def test_the_whole_screen_serialises(screen_db):
    screen = _screen(screen_db)

    assert screen.explainer.source == "registry"
    assert screen.explainer.education_id == "EDU-STROKE-001"
    assert screen.explainer.summary.endswith("blocked.")
    assert screen.stage.current == 2
    assert screen.stage.total == 4
    assert screen.stage.name == "Building strength"
    assert screen.stage.day == 34
    assert [q.question for q in screen.questions] == ["Why do I take these tablets?"]
    assert [q.category for q in screen.questions] == ["medication"]
    assert screen.personalization.is_personalized is True
    assert screen.personalization.diagnosis == "Ischemic stroke"
    assert screen.personalization.basis == ["diagnosis", "recovery_stage", "recovery_day"]


def test_the_screen_counts_stages_the_same_way_the_plan_screen_does(screen_db):
    """`/api/patient/plan` computes `plan.total_phases or len(phases) or 3`.
    A patient must not be told "Stage 2 of 4" here and "of 5" one tab over."""
    screen_db.query(RehabPlan).update({"total_phases": None})
    screen_db.commit()

    assert _screen(screen_db).stage.total == 4  # the four phases in the plan


def test_the_article_used_as_the_hero_is_not_also_a_question(screen_db):
    """Otherwise the patient is offered "What happened to me?" twice on one
    screen — once as the card they just read and once as a question."""
    screen = _screen(screen_db)

    assert screen.explainer.education_id == "EDU-STROKE-001"
    assert "EDU-STROKE-001" not in {q.education_id for q in screen.questions}


def test_a_generated_card_outranks_the_curated_registry_entry(screen_db):
    """The card is written for this patient and carries its own read time."""
    _card(screen_db, card_id=9, read_time_minutes=4)

    screen = _screen(screen_db)

    assert screen.explainer.source == "card"
    assert screen.explainer.card_id == 9
    assert screen.explainer.read_minutes == 4
    # The registry entry it displaced becomes a question rather than vanishing.
    assert "EDU-STROKE-001" in {q.education_id for q in screen.questions}


def test_generic_material_that_matched_nobody_does_not_earn_the_badge(screen_db, monkeypatch):
    """The PERSONALIZED badge must follow whether the content actually matched
    this patient's condition, not whether the section rendered."""
    monkeypatch.setattr(
        patient_my_disease,
        "_fetch_education_entries",
        _registry(*(_entry(*a) for a in [
            (1, "EDU-GEN-001", "Pacing yourself", "Rest often.", "pacing", None),
        ])),
    )

    screen = _screen(screen_db)

    assert screen.explainer is None  # nothing in the "condition" category
    assert screen.personalization.is_personalized is False
    # The footer still reports what it knows about the patient.
    assert screen.personalization.basis == ["diagnosis", "recovery_stage", "recovery_day"]


def test_the_screen_survives_a_registry_that_is_not_migrated(screen_db, monkeypatch):
    """education_registry is PostgreSQL-shaped and may be missing entirely. The
    stage band comes from another table and is still true, so the page must not
    500 and must not lose the rest of itself."""
    from sqlalchemy.exc import ProgrammingError

    def _missing_relation(db, category, conditions, current_phase):
        raise ProgrammingError("SELECT ...", {}, Exception("missing relation"))

    monkeypatch.setattr(patient_my_disease, "_fetch_education_entries", _missing_relation)

    screen = _screen(screen_db)

    assert screen.questions == []
    assert screen.explainer is None
    assert screen.stage.day == 34
    assert screen.personalization.is_personalized is False


def test_at_most_six_questions_reach_a_screen_that_shows_three(screen_db, monkeypatch):
    monkeypatch.setattr(
        patient_my_disease,
        "_fetch_education_entries",
        _registry(
            *(
                _entry(i, f"EDU-Q-{i:03d}", f"Question {i}?", "Answer.", "lifestyle")
                for i in range(1, 12)
            )
        ),
    )

    assert len(_screen(screen_db).questions) == patient_my_disease._MAX_QUESTIONS
