"""A fresh-tab correction reads exact submitted input, never restarts its job."""
import pytest
from sqlalchemy import event

from app.models.plan_generation_job import PlanGenerationJob
from .test_job_routes_recheck_assignment import api, _assign, _job  # noqa: F401


def seed(factory, **changes):
    with factory() as db:
        row = db.get(PlanGenerationJob, "assigned-job")
        row.status = "failed"
        row.request_payload = {
            "patient_id": 5,
            "case_history_text": "  English case with exact spacing.\nDo not load left leg.  ",
            "patient_gender": "male", "output_language": "en",
            "document_id": 44,
            "__trace_context": {"secret": "operator-only"},
            "patient_context_snapshot": {"not": "exposed"},
            "clinician_override": True,
            **changes,
        }
        db.commit()


def test_exact_case_allowlist_and_no_writes(api):
    client, factory = api
    _assign(factory)
    seed(factory)
    statements = []
    engine = factory.kw["bind"]
    def capture(conn, cursor, statement, parameters, context, executemany):
        statements.append(statement)
    event.listen(engine, "before_cursor_execute", capture)
    try:
        response = client.get("/api/plans/jobs/assigned-job/case-input?patient_id=5")
    finally:
        event.remove(engine, "before_cursor_execute", capture)
    assert response.status_code == 200
    assert response.headers["cache-control"] == "private, no-store"
    assert response.json() == {
        "job_id": "assigned-job", "patient_id": 5,
        "case_history_text": "  English case with exact spacing.\nDo not load left leg.  ",
        "patient_gender": "male", "output_language": "en",
        "attachments_require_review": True,
    }
    assert all(s.lstrip().upper().startswith("SELECT") for s in statements)
    with factory() as db:
        assert db.get(PlanGenerationJob, "assigned-job").status == "failed"


@pytest.mark.parametrize("job,patient", [("other-doctor", 5), ("other-clinic", 5), ("assigned-job", 6), ("missing", 5)])
def test_wrong_scope_is_not_found(api, job, patient):
    client, factory = api
    _assign(factory)
    seed(factory)
    with factory() as db:
        db.add_all([_job("other-doctor", doctor_id=8), _job("other-clinic", clinic_id=12)])
        db.commit()
    assert client.get(f"/api/plans/jobs/{job}/case-input?patient_id={patient}").status_code == 404


def test_current_assignment_required_and_payload_patient_must_match(api):
    client, factory = api
    seed(factory)
    assert client.get("/api/plans/jobs/assigned-job/case-input?patient_id=5").status_code == 403
    _assign(factory)
    seed(factory, patient_id=6)
    assert client.get("/api/plans/jobs/assigned-job/case-input?patient_id=5").status_code == 404


@pytest.mark.parametrize("language", ["en", "ru", "uz", "uz-cyrl"])
def test_resolved_language_and_attachment_absence(api, language):
    client, factory = api
    _assign(factory)
    seed(factory, output_language=language, document_id=None)
    body = client.get("/api/plans/jobs/assigned-job/case-input?patient_id=5").json()
    assert body["output_language"] == language
    assert body["attachments_require_review"] is False
