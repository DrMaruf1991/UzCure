from datetime import datetime, timezone
from types import SimpleNamespace
from uuid import uuid4

from fastapi import FastAPI, HTTPException
from fastapi.routing import APIRoute
from fastapi.testclient import TestClient

from app.api.endpoints import evidence_ledger_api
from app.api.deps import get_current_clinic_id
from app.db.database import get_db
from app.models.doctor_patient import DoctorPatient
from app.models.evidence_ledger import EvidenceLedger
from app.models.patient import Patient
from app.models.plan_item_evidence import PlanItemEvidence
from app.models.plan_lineage import PlanLineage


class _FakeQuery:
    def __init__(self, result=None):
        self._result = result if result is not None else []

    def filter(self, *args, **kwargs):
        return self

    def order_by(self, *args, **kwargs):
        return self

    def limit(self, *_):
        return self

    def subquery(self):
        return self

    def all(self):
        if isinstance(self._result, list):
            return self._result
        return [self._result] if self._result else []

    def first(self):
        if isinstance(self._result, list):
            return self._result[0] if self._result else None
        return self._result


class _FakeDB:
    def __init__(self, assigned: bool = True):
        self._query_results = {}
        self.committed = False
        # Default Patient stub — any patient lookup resolves to this record
        # unless the test overrides via ``set_result(Patient, ...)``.
        self._default_patient = SimpleNamespace(id=0, clinic_id=1)
        # Evidence-ledger endpoints now enforce per-patient access via
        # ``assert_patient_access``; for a doctor that issues
        # ``db.query(DoctorPatient.id)...first()``. ``assigned`` toggles whether
        # that lookup finds an active assignment (allow) or not (403).
        self._assigned = assigned

    def set_result(self, model, result):
        self._query_results[model] = result

    def query(self, model):
        if model is DoctorPatient.id:
            return _FakeQuery(SimpleNamespace(id=1) if self._assigned else None)
        if model is Patient and model not in self._query_results:
            return _FakeQuery(self._default_patient)
        return _FakeQuery(self._query_results.get(model, []))

    def add(self, _obj):
        return None

    def commit(self):
        self.committed = True

    def rollback(self):
        self.committed = False

    def refresh(self, _obj):
        return None


class _AuthError:
    @staticmethod
    def unauthorized():
        raise HTTPException(status_code=401, detail="Unauthorized")

    @staticmethod
    def forbidden():
        raise HTTPException(status_code=403, detail="Forbidden")


def _verified_doctor():
    return SimpleNamespace(id=77, role="doctor", is_active=True)


def _admin():
    return SimpleNamespace(id=99, role="admin", is_active=True)


def _get_verified_doctor_dependencies(router):
    deps = set()
    for route in getattr(router, "routes", []):
        if isinstance(route, APIRoute):
            for dep in route.dependant.dependencies:
                if getattr(dep.call, "__name__", "") == "verified_doctor_checker":
                    deps.add(dep.call)
    return deps


def _build_client(db: _FakeDB, auth_override=_verified_doctor, clinic_id: int = 1) -> TestClient:
    app = FastAPI()
    app.include_router(evidence_ledger_api.router, prefix="/api/evidence-ledger")

    def _override_get_db():
        yield db

    app.dependency_overrides[get_db] = _override_get_db
    app.dependency_overrides[get_current_clinic_id] = lambda: clinic_id
    for dep in _get_verified_doctor_dependencies(evidence_ledger_api.router):
        app.dependency_overrides[dep] = auth_override

    return TestClient(app)


def test_get_patient_ledger_returns_entries():
    db = _FakeDB()
    db.set_result(
        EvidenceLedger,
        [
            SimpleNamespace(
                plan_id=uuid4(),
                patient_id=123,
                generated_at=datetime(2026, 4, 13, tzinfo=timezone.utc),
                is_fully_compliant=True,
                requires_doctor_review=False,
                doctor_review_reasons=[],
                guideline_pack_ids=["stroke_pack_v3"],
                safety_rules_fired=["F2"],
                exercise_ids_prescribed=["EX001"],
                exercises_removed_by_fortress=[],
                unresolved_drugs=[],
                overall_evidence_tier=2,
                constraint_violations=[],
                violation_count=0,
                worst_violation_severity=None,
            )
        ],
    )
    client = _build_client(db)

    response = client.get("/api/evidence-ledger/patient/123")

    assert response.status_code == 200
    payload = response.json()
    assert payload["patient_id"] == 123
    assert payload["total"] == 1
    assert payload["entries"][0]["overall_evidence_tier"] == 2


def test_get_patient_ledger_rejects_limit_over_50():
    client = _build_client(_FakeDB())

    response = client.get("/api/evidence-ledger/patient/123?limit=51")

    assert response.status_code == 422


def test_get_patient_ledger_requires_authorization():
    client = _build_client(_FakeDB(), auth_override=_AuthError.unauthorized)

    response = client.get("/api/evidence-ledger/patient/123")

    assert response.status_code == 401


def test_get_plan_evidence_returns_ledger_and_items():
    db = _FakeDB()
    plan_id = uuid4()
    db.set_result(
        EvidenceLedger,
        SimpleNamespace(
            plan_id=plan_id,
            patient_id=888,
            generated_at=datetime(2026, 4, 13, tzinfo=timezone.utc),
            is_fully_compliant=False,
            drug_verification={"reviewed": True},
            fortress_results={"safe": True},
            guideline_pack_ids=["gp1"],
            plan_hash="abc123",
            signing_key_version=1,
        ),
    )
    db.set_result(
        PlanItemEvidence,
        [
            SimpleNamespace(
                item_id=uuid4(),
                exercise_id="EX001",
                evidence_tier=2,
                dose_assigned={"sets": 3, "reps": 10},
                dose_envelope_from_registry={"min": 2, "max": 4},
                fortress_v2_registry={"ok": True},
                fortress_v3_dose={"ok": True},
                fortress_v4_contra={"ok": True},
                fortress_v5_drug={"ok": True},
                fortress_v7_evidence={"ok": True},
            )
        ],
    )
    client = _build_client(db)

    response = client.get(f"/api/evidence-ledger/plan/{plan_id}")

    assert response.status_code == 200
    payload = response.json()
    assert payload["plan_id"] == str(plan_id)
    assert payload["ledger"]["patient_id"] == 888
    assert payload["ledger"]["signing_key_version"] == 1
    assert payload["items"][0]["evidence_tier"] == 2
    assert len(payload["items"]) == 1


def test_get_plan_evidence_rejects_invalid_uuid():
    client = _build_client(_FakeDB())

    response = client.get("/api/evidence-ledger/plan/not-a-uuid")

    assert response.status_code == 400


def test_get_plan_evidence_returns_404_when_not_found():
    db = _FakeDB()
    db.set_result(EvidenceLedger, None)
    client = _build_client(db)

    response = client.get(f"/api/evidence-ledger/plan/{uuid4()}")

    assert response.status_code == 404


def test_get_plan_lineage_returns_timeline():
    db = _FakeDB()
    db.set_result(
        PlanLineage,
        [
            SimpleNamespace(
                sequence_number=1,
                plan_id=uuid4(),
                reason="initial",
                phase_at_generation="phase_1",
                previous_plan_id=None,
                improvements_from_previous=["pain_reduced"],
                drug_changes_from_previous=[],
                created_at=datetime(2026, 4, 13, tzinfo=timezone.utc),
            )
        ],
    )
    client = _build_client(db)

    response = client.get("/api/evidence-ledger/lineage/501")

    assert response.status_code == 200
    payload = response.json()
    assert payload["patient_id"] == 501
    assert payload["lineage"][0]["sequence"] == 1


def test_get_plan_lineage_forbidden_for_non_doctor():
    client = _build_client(_FakeDB(), auth_override=_AuthError.forbidden)

    response = client.get("/api/evidence-ledger/lineage/501")

    assert response.status_code == 403


# --- Per-patient access contract (tightened from clinic-wide to assignment) ---


def test_get_patient_ledger_denied_for_doctor_without_assignment():
    # Verified doctor in the clinic but NOT assigned to this patient -> 403.
    db = _FakeDB(assigned=False)
    client = _build_client(db)

    response = client.get("/api/evidence-ledger/patient/123")

    assert response.status_code == 403


def test_get_plan_lineage_denied_for_doctor_without_assignment():
    db = _FakeDB(assigned=False)
    client = _build_client(db)

    response = client.get("/api/evidence-ledger/lineage/501")

    assert response.status_code == 403


def test_get_patient_ledger_refused_for_admin_without_assignment():
    # Pinned 200 until 2026-09-29 ("the cross-clinic platform operator").
    # The evidence ledger is clinical content; system administration is not
    # clinical access (app/api/deps/patient_access.py), assignment or not.
    db = _FakeDB(assigned=False)
    db.set_result(EvidenceLedger, [])
    client = _build_client(db, auth_override=_admin)

    response = client.get("/api/evidence-ledger/patient/123")

    assert response.status_code == 403


def test_get_plan_evidence_denied_for_doctor_without_assignment():
    # The plan_id path (via _resolve_ledger_entry) is now access-checked too.
    db = _FakeDB(assigned=False)
    plan_id = uuid4()
    db.set_result(
        EvidenceLedger,
        SimpleNamespace(plan_id=plan_id, patient_id=888, generated_at=None),
    )
    client = _build_client(db)

    response = client.get(f"/api/evidence-ledger/plan/{plan_id}")

    assert response.status_code == 403


def test_submit_signoff_creates_signoff_and_commits(monkeypatch):
    db = _FakeDB()
    plan_id = uuid4()

    # Signoff endpoint resolves the ledger entry before recording the row,
    # so the test DB must expose a matching EvidenceLedger.
    db.set_result(
        EvidenceLedger,
        SimpleNamespace(plan_id=plan_id, patient_id=321, generated_at=None),
    )

    def _fake_create_signoff(**kwargs):
        assert kwargs["action"] == "APPROVE"
        assert kwargs["plan_id"] == plan_id
        return SimpleNamespace(id=9001, action="APPROVE")

    monkeypatch.setattr(evidence_ledger_api, "create_signoff", _fake_create_signoff)
    client = _build_client(db)

    response = client.post(
        "/api/evidence-ledger/signoff",
        json={
            "plan_id": str(plan_id),
            "action": "APPROVE",
            "plan_json": {"plan": "data"},
        },
    )

    assert response.status_code == 200
    payload = response.json()
    assert payload["signoff_id"] == 9001
    assert payload["plan_id"] == str(plan_id)
    assert db.committed is True


def test_submit_signoff_rejects_invalid_plan_id():
    client = _build_client(_FakeDB())

    response = client.post(
        "/api/evidence-ledger/signoff",
        json={"plan_id": "bad-id", "action": "APPROVE", "plan_json": {}},
    )

    assert response.status_code == 400


def test_submit_signoff_rejects_invalid_action_with_400():
    """Unknown action used to bubble up as 500 via service ValueError.

    The handler now pre-validates against the allow-list so the client
    gets an actionable 400 instead of 'INTERNAL_ERROR'.
    """
    db = _FakeDB()
    plan_id = uuid4()
    db.set_result(
        EvidenceLedger,
        SimpleNamespace(plan_id=plan_id, patient_id=321, generated_at=None),
    )
    client = _build_client(db)

    response = client.post(
        "/api/evidence-ledger/signoff",
        json={"plan_id": str(plan_id), "action": "YOLO", "plan_json": {}},
    )

    assert response.status_code == 400
    # FastAPI's default error body shape without the app-level exception
    # handler: {"detail": "..."}. The production app wraps this via
    # register_exception_handlers, but test harness isolates the router.
    assert "YOLO" in response.json()["detail"]


def test_submit_signoff_handles_persistence_failure_as_structured_500(monkeypatch):
    """FK violation / DB error during commit must be caught and converted
    to an HTTPException(500) with a clear message — not an opaque unhandled
    exception that would surface as an empty INTERNAL_ERROR envelope."""
    db = _FakeDB()
    plan_id = uuid4()
    db.set_result(
        EvidenceLedger,
        SimpleNamespace(plan_id=plan_id, patient_id=321, generated_at=None),
    )

    def _boom(**_kwargs):
        raise RuntimeError("simulated DB FK violation")

    monkeypatch.setattr(evidence_ledger_api, "create_signoff", _boom)
    client = _build_client(db)

    response = client.post(
        "/api/evidence-ledger/signoff",
        json={"plan_id": str(plan_id), "action": "APPROVE", "plan_json": {}},
    )

    assert response.status_code == 500
    # Handler's explicit error message, not the framework default
    assert "signoff" in response.json()["detail"].lower()
    # Session must be rolled back so subsequent requests don't inherit the
    # poisoned transaction.
    assert db.committed is False


def test_submit_signoff_validates_required_fields():
    client = _build_client(_FakeDB())

    response = client.post("/api/evidence-ledger/signoff", json={"plan_id": str(uuid4())})

    assert response.status_code == 422


def test_pending_reviews_returns_service_results(monkeypatch):
    db = _FakeDB()
    # Seed a Patient result so the clinic-scope filter includes the row.
    db.set_result(Patient, [SimpleNamespace(id=42)])

    monkeypatch.setattr(
        evidence_ledger_api,
        "get_pending_reviews",
        lambda _db, doctor_id: [
            {"plan_id": str(uuid4()), "doctor_id": doctor_id, "patient_id": 42}
        ],
    )

    # Make ``db.query(Patient.id)`` return the seeded ids. The handler calls
    # ``db.query(Patient.id).filter(...).all()`` and expects row tuples.
    def _patient_ids_query(model):
        if model is Patient.id:
            return _FakeQuery([(42,)])
        if model is Patient:
            return _FakeQuery([SimpleNamespace(id=42)])
        return _FakeQuery(db._query_results.get(model, []))

    db.query = _patient_ids_query  # type: ignore[assignment]

    client = _build_client(db)

    response = client.get("/api/evidence-ledger/pending-reviews")

    assert response.status_code == 200
    payload = response.json()
    assert len(payload["pending"]) == 1
    assert payload["pending"][0]["doctor_id"] == 77


def test_pending_reviews_requires_authorization():
    client = _build_client(_FakeDB(), auth_override=_AuthError.unauthorized)

    response = client.get("/api/evidence-ledger/pending-reviews")

    assert response.status_code == 401

