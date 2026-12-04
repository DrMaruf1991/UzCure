"""Every MyHub section is scoped to the doctor's verified specialty and subspecialties.

User requirements ADD-SPEC-002/003/004 (ledgers/USER-ADDENDUM-2026-09-17-specialty-myhub.md):
News, Board Exams, Clinical Cases and Congress/CME show the doctor's specialty (and
subspecialties), never all medical fields; the moment the specialty changes, the next
request reflects it; a specialty that is not confirmed gets an honest state, not a feed;
each item carries its real source.

Defect (coord/requests/backend-o4-myhub-specialty-scoping.md): journal-feed and
board-questions filtered by doctor only; fellowships and digest had no filter at all;
clinical cases compared raw strings ("Neurosurgery" never matched "neurosurgery") after
reading only limit*5 newest rows; the EB feed ignored subspecialties; a pending doctor
received 200 from four of the reads; nothing could set a news item's is_saved.

Rows are inserted by the test (local content tables are empty; producers are scheduled
LLM/PubMed jobs). Requires Postgres; skips on SQLite.
"""

from tests.session_cookies import access_token as _session_access_token
import os
from datetime import datetime, timedelta, timezone

import pytest

pytestmark = [
    pytest.mark.integration,
    pytest.mark.skipif(
        "sqlite" in os.environ.get("DATABASE_URL", "sqlite:///").lower(),
        reason="MyHub specialty scope journey requires Postgres",
    ),
]

from fastapi.testclient import TestClient

from app.core.security import get_password_hash
from app.db.database import SessionLocal
from app.main import app

PWD = "MyHubScope123!"
SLUG = "myhub_scope"
NEUROSURGEON, NEUROLOGIST, PENDING, SYSTEM_ADMIN = (
    "+998955300001",
    "+998955300002",
    "+998955300003",
    "+998955300004",
)

READS = {
    "news": "/api/doctor/education/journal-feed",
    "board": "/api/doctor/education/board-questions?limit=20",
    "cases": "/api/doctor/education/clinical-cases?limit=10",
    "events": "/api/doctor/education/cme/events",
    "fellowships": "/api/doctor/education/cme/fellowships",
    "digest": "/api/doctor/education/cme/digest",
}

# Content tags as producers actually write them: a canonical key, an LLM's display
# spelling, another field, a retired placeholder, and nothing.
# Titles use a label per tag: readers collapse titles that differ only in case.
TAGS = {
    "neurosurgery": "ns-key",
    "Neurosurgery": "ns-display",
    "neurology": "neurology",
    "cardiology": "cardiology",
    "general": "general",
    None: "untagged",
}


@pytest.fixture
def world():
    from app.models.clinic import Clinic
    from app.models.cme_event import CMEEvent
    from app.models.doctor import Doctor
    from app.models.doctor_board_question import DoctorBoardQuestion
    from app.models.doctor_clinic_membership import DoctorClinicMembership
    from app.models.doctor_clinical_case import DoctorClinicalCase
    from app.models.doctor_journal_feed import DoctorJournalFeed
    from app.models.eb_notification import EBEvidenceStore
    from app.models.user import User

    db = SessionLocal()
    clinic = Clinic(slug=SLUG, name=SLUG)
    db.add(clinic)
    db.flush()

    def user(phone, role):
        row = User(role=role, is_active=True, hashed_password=get_password_hash(PWD))
        row.phone = phone
        row.full_name = f"O-INT {role}"
        db.add(row)
        db.flush()
        return row

    admin = user(SYSTEM_ADMIN, "admin")
    doctors = {}
    for phone, specialty, subs, status, verified in (
        (NEUROSURGEON, "neurosurgery", None, "verified", True),
        (NEUROLOGIST, "neurology", ["neurosurgery"], "verified", True),
        (PENDING, "cardiology", None, "pending", False),
    ):
        account = user(phone, "doctor")
        doctor = Doctor(
            user_id=account.id,
            is_verified=verified,
            verified_by_user_id=admin.id if verified else None,
            specialty=specialty,
            subspecialties=subs,
            specialty_status=status,
        )
        db.add(doctor)
        db.add(
            DoctorClinicMembership(doctor_user_id=account.id, clinic_id=clinic.id, status="active")
        )
        db.flush()
        doctors[phone] = doctor

    for doctor in doctors.values():
        for index, (tag, label) in enumerate(TAGS.items()):
            db.add(
                DoctorJournalFeed(
                    doctor_id=doctor.id,
                    specialty=tag,
                    title=f"news {label}",
                    source_pmid=f"{doctor.id}0{index}",
                    journal_name="J Neurosurg",
                    appraisal_signals={"study_design": "RCT"},
                )
            )
            db.add(
                DoctorBoardQuestion(
                    doctor_id=doctor.id,
                    specialty=tag,
                    question_text_en=f"board {label}",
                    options={"A": "a", "B": "b"},
                    correct_answer="A",
                    reference="AANS/CNS guideline 2024",
                )
            )
    for tag, label in TAGS.items():
        db.add(
            DoctorClinicalCase(
                case_type="case_of_week",
                title=f"case {label}",
                specialty=tag,
                created_at=datetime.now(timezone.utc) - timedelta(days=1),
                content={
                    "references": ["AANS/CNS guideline 2024"],
                    "evidence_source": "AANS/CNS",
                },
            )
        )
        for event_type in ("conference", "fellowship"):
            db.add(
                CMEEvent(
                    name=f"{event_type} {label}",
                    event_type=event_type,
                    organizer="EANS",
                    registration_url="https://example.org/register",
                    specialties=[tag] if tag else None,
                )
            )
        # Evidence tags are written by the ingestion job as vocabulary keys only
        # (eb_ingestion_service.ingest_for_specialty), never display spellings.
        if tag and tag == tag.lower():
            db.add(EBEvidenceStore(title=f"evidence {label}", specialty_tags=[tag], is_active=True))
    db.flush()
    # Newer rows of another field used to crowd an older in-scope case out of the
    # limit*5 window the reader fetched before filtering.
    for index in range(60):
        db.add(
            DoctorClinicalCase(
                case_type="case_of_week",
                title=f"crowd {index}",
                specialty="cardiology",
                content={},
            )
        )
    db.commit()
    ids = {phone: doctor.user_id for phone, doctor in doctors.items()}
    db.close()
    return ids


def _session(phone):
    client = TestClient(app)
    response = client.post(
        "/api/auth/login", json={"phone": phone, "password": PWD}, headers={"X-Clinic-Slug": SLUG}
    )
    assert response.status_code == 200, (phone, response.text[:200])
    client.cookies.clear()
    return client, {
        "Authorization": f"Bearer {_session_access_token(response)}",
        "X-Clinic-Slug": SLUG,
    }


def _titles(client, headers):
    seen = {}
    for section, path in READS.items():
        response = client.get(path, headers=headers)
        assert response.status_code == 200, (section, response.status_code, response.text[:200])
        body = response.json()
        items = body["events"] + body["fellowships"] if section == "digest" else body
        seen[section] = sorted(
            item.get("title") or item.get("question_en") or item.get("name") for item in items
        )
    feed = client.get("/api/eb-feed/feed", headers=headers)
    assert feed.status_code == 200, feed.text[:200]
    seen["evidence"] = sorted(item["title"] for item in feed.json())
    return seen


def _only(section_titles, *expected):
    return sorted(section_titles) == sorted(expected)


def test_a_neurosurgeon_sees_only_neurosurgery_in_every_section(world):
    client, headers = _session(NEUROSURGEON)

    assert _titles(client, headers) == {
        "news": ["news ns-display", "news ns-key"],
        "board": ["board ns-display", "board ns-key"],
        "cases": ["case ns-display", "case ns-key"],
        "events": ["conference ns-display", "conference ns-key"],
        "fellowships": ["fellowship ns-display", "fellowship ns-key"],
        "digest": [
            "conference ns-display",
            "conference ns-key",
            "fellowship ns-display",
            "fellowship ns-key",
        ],
        "evidence": ["evidence ns-key"],
    }


def test_a_subspecialty_widens_to_that_subspecialty_and_nothing_else(world):
    client, headers = _session(NEUROLOGIST)

    seen = _titles(client, headers)

    assert _only(seen["evidence"], "evidence neurology", "evidence ns-key"), seen["evidence"]
    for section, prefix in (
        ("news", "news"),
        ("board", "board"),
        ("cases", "case"),
        ("events", "conference"),
        ("fellowships", "fellowship"),
    ):
        assert _only(
            seen[section],
            f"{prefix} ns-display",
            f"{prefix} neurology",
            f"{prefix} ns-key",
        ), (section, seen[section])


def test_every_item_carries_its_real_source(world):
    client, headers = _session(NEUROSURGEON)

    news = client.get(READS["news"], headers=headers).json()
    assert news and all(item["source_pmid"] and item["journal_name"] for item in news)
    board = client.get(READS["board"], headers=headers).json()
    assert board and all(item["reference"] == "AANS/CNS guideline 2024" for item in board)
    cases = client.get(READS["cases"], headers=headers).json()
    assert cases and all(item["references"] == ["AANS/CNS guideline 2024"] for item in cases)
    assert all(item["evidence_source"] == "AANS/CNS" for item in cases)
    events = client.get(READS["events"], headers=headers).json()
    assert events and all(item["organizer"] and item["registration_url"] for item in events)


def test_a_pending_specialty_gets_the_honest_state_on_every_read(world):
    client, headers = _session(PENDING)

    for section, path in READS.items():
        response = client.get(path, headers=headers)
        assert response.status_code == 409, (section, response.status_code, response.text[:200])
        assert "verified_specialty_required" in response.text, section


def test_a_specialty_change_is_reflected_on_the_next_request(world):
    doctor, headers = _session(NEUROSURGEON)
    assert "news ns-key" in _titles(doctor, headers)["news"]

    admin, admin_headers = _session(SYSTEM_ADMIN)
    changed = admin.put(
        f"/api/admin/doctors/{world[NEUROSURGEON]}/specialty",
        json={"specialty": "cardiology"},
        headers=admin_headers,
    )
    assert changed.status_code == 200, changed.text[:200]

    seen = _titles(doctor, headers)
    assert seen["news"] == ["news cardiology"]
    assert seen["board"] == ["board cardiology"]
    # Ten newest cardiology cases (the 60 "crowd" rows are newer than "case cardiology").
    assert len(seen["cases"]) == 10
    assert all(title.startswith("crowd ") for title in seen["cases"]), seen["cases"]
    assert seen["events"] == ["conference cardiology"]
    assert seen["fellowships"] == ["fellowship cardiology"]
    assert seen["evidence"] == ["evidence cardiology"]


def _own_rows(world, phone):
    from app.models.doctor import Doctor
    from app.models.doctor_board_question import DoctorBoardQuestion
    from app.models.doctor_journal_feed import DoctorJournalFeed

    db = SessionLocal()
    try:
        doctor_id = db.query(Doctor.id).filter(Doctor.user_id == world[phone]).scalar()
        news = {
            row.specialty: row.id
            for row in db.query(DoctorJournalFeed).filter(DoctorJournalFeed.doctor_id == doctor_id)
        }
        board = {
            row.specialty: row.id
            for row in db.query(DoctorBoardQuestion).filter(
                DoctorBoardQuestion.doctor_id == doctor_id
            )
        }
    finally:
        db.close()
    return news, board


def test_an_item_outside_the_scope_cannot_be_acted_on(world):
    client, headers = _session(NEUROSURGEON)
    news, board = _own_rows(world, NEUROSURGEON)
    base = "/api/doctor/education"
    answer = {"selected_option": "A"}

    outside_read = client.post(f"{base}/journal-feed/{news['cardiology']}/read", headers=headers)
    inside_read = client.post(f"{base}/journal-feed/{news['neurosurgery']}/read", headers=headers)
    outside_answer = client.post(
        f"{base}/board-questions/{board['cardiology']}/answer", json=answer, headers=headers
    )
    inside_answer = client.post(
        f"{base}/board-questions/{board['neurosurgery']}/answer", json=answer, headers=headers
    )

    assert outside_read.status_code == 404, outside_read.text[:200]
    assert inside_read.status_code == 200, inside_read.text[:200]
    assert outside_answer.status_code == 404, outside_answer.text[:200]
    assert inside_answer.status_code == 200, inside_answer.text[:200]


def test_saving_a_news_item_is_a_real_write(world):
    client, headers = _session(NEUROSURGEON)
    base = "/api/doctor/education/journal-feed"
    item = next(i for i in client.get(base, headers=headers).json() if i["title"] == "news ns-key")
    assert item["is_saved"] is False

    saved = client.post(f"{base}/{item['id']}/save", headers=headers)
    assert saved.status_code == 200, saved.text[:200]
    assert saved.json()["is_saved"] is True
    listed = {i["id"]: i["is_saved"] for i in client.get(base, headers=headers).json()}
    assert listed[item["id"]] is True

    unsaved = client.delete(f"{base}/{item['id']}/save", headers=headers)
    assert unsaved.status_code == 200, unsaved.text[:200]
    assert unsaved.json()["is_saved"] is False


# ─── Producers write what the scope can find ────────────────────────────────


def test_an_admin_entered_event_is_found_by_its_specialty(world):
    admin, admin_headers = _session(SYSTEM_ADMIN)
    created = admin.post(
        "/api/admin/cme/events",
        json={"name": "EANS Congress", "event_type": "conference", "specialties": ["Neurosurgery"]},
        headers=admin_headers,
    )
    assert created.status_code == 201, created.text[:200]
    assert created.json()["specialties"] == ["neurosurgery"]

    client, headers = _session(NEUROSURGEON)
    names = [e["name"] for e in client.get(READS["events"], headers=headers).json()]
    assert "EANS Congress" in names


async def test_the_case_of_the_week_is_generated_per_specialty(world, monkeypatch):
    import json

    from app.models.doctor_clinical_case import DoctorClinicalCase
    from app.services import clinical_case_generation_service as mod

    class _Router:
        async def generate_subtask(self, prompt, max_tokens, system_instruction=None):
            payload = {"title": "Chiari decompression", "specialty": "Neurosurgery", "content": {}}
            return type("R", (), {"text": json.dumps(payload)})()

    async def _no_translation(case):
        return None

    monkeypatch.setattr(mod, "get_llm_router", lambda: _Router())
    monkeypatch.setattr(mod, "_attach_translations", _no_translation)
    db = SessionLocal()
    try:
        db.add(
            DoctorClinicalCase(
                case_type="case_of_week",
                title="this week's cardiology case",
                specialty="cardiology",
                content={},
                week_label=mod._current_week_label(),
            )
        )
        db.commit()

        case = await mod.ClinicalCaseGenerationService().generate_case_of_week(db, "neurosurgery")
        db.commit()
    finally:
        db.close()

    assert case is not None, "another specialty's case of the week blocked this one"
    assert case.specialty == "neurosurgery"


async def test_producers_skip_doctors_without_a_confirmed_specialty(world, monkeypatch):
    from app.models.doctor import Doctor
    from app.models.user import User
    from app.services import board_prep_generation_service as board_mod
    from app.services import notification_jobs
    from app.workers import education_news_worker

    db = SessionLocal()
    try:
        placeholder = User(role="doctor", is_active=True, hashed_password="x")
        placeholder.phone = "+998955300009"
        db.add(placeholder)
        db.flush()
        db.add(Doctor(user_id=placeholder.id, is_verified=True, specialty="unspecified"))
        db.commit()
        confirmed = {
            doctor_id
            for (doctor_id,) in db.query(Doctor.id).filter(Doctor.specialty_status == "verified")
        }
    finally:
        db.close()

    searched: list = []

    async def _fetch(db, doctor_id, specialty, max_results=10, subspecialties=None):
        searched.append((doctor_id, specialty))
        return {"specialty": specialty, "ingested": 0}

    monkeypatch.setattr(education_news_worker, "fetch_pubmed_for_doctor", _fetch)
    monkeypatch.setattr(notification_jobs, "copy_feed_to_doctors", lambda *a, **k: 0)
    report = await notification_jobs.doctor_journal_feed_ingestion_job()
    assert report["errors"] == 0, report
    assert {specialty for _, specialty in searched} == {"neurosurgery", "neurology"}

    generated: list = []

    class _Service:
        async def generate_session(self, db, doctor_id, session_type):
            generated.append(doctor_id)
            return []

    monkeypatch.setattr(board_mod, "BoardPrepGenerationService", _Service)
    await notification_jobs.doctor_board_prep_generation_job()
    assert set(generated) == confirmed
