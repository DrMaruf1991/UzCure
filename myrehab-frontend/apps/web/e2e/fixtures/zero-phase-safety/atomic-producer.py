"""Export one whole synthetic bound atomic exchange through real PG owners."""
import hashlib
import json
from datetime import datetime, timezone
from pathlib import Path
import uuid

import pytest
from sqlalchemy import text

from tests.features.plan_generation.api import test_approval as approval
from tests.features.plan_generation.api import review_route_harness as harness
from tests.features.plan_generation.contract.scenarios import Scenario, plan, result_of

BACKEND = "acf7f21982674812a8dd8a60ccf6678ddb635915"


@pytest.fixture
def bound_seed(monkeypatch):
    # Explicit synthetic identity BEFORE seed, unsigned construction or presentation signing.
    monkeypatch.setattr(approval, "_TEST_PATIENT_ID", 42)
    monkeypatch.setattr(approval, "_TEST_CLINIC_ID", harness.CLINIC_ID)
    approval._disable_rate_limit.__wrapped__(monkeypatch)
    seeded = approval._seed_fk_targets.__wrapped__()
    next(seeded)
    yield
    seeded.close()


@pytest.fixture
def client(bound_seed, monkeypatch):
    owner = approval.client.__wrapped__(monkeypatch)
    yield next(owner)
    owner.close()


def test_export_whole_bound_atomic_exchange(client):
    from app.db.database import SessionLocal
    from app.features.plan_generation.api import routes
    from app.features.plan_generation.infrastructure.plan_writer import SqlPlanWriter
    from app.features.plan_generation.infrastructure.activation_transaction import SqlActivationTransaction

    assert routes.SqlPlanWriter is SqlPlanWriter and routes.SqlActivationTransaction is SqlActivationTransaction
    scenario = Scenario("bound_atomic_patient_42", plan({"plan_metadata.patient_id": "42"},
                        safety_alerts=[], __meta={}), first=None)
    result = result_of(scenario)
    assert result["plan_metadata"]["patient_id"] == "42"
    job_id = uuid.uuid4().hex
    harness.add_job(SessionLocal, job_id=job_id, result=result, patient_id=42,
                    edit_count=0, request_payload={"output_language": "en"})
    before = client.get(f"/api/plans/jobs/{job_id}")
    assert before.status_code == 200, before.text
    succeeded = before.json()
    assert succeeded["patient_id"] == 42 and succeeded["status"] == "succeeded"
    assert succeeded["review"]["readiness"]["ready_for_decision"] is True
    presentation = succeeded["result"]["__meta"]["presentation"]
    request = {"expected_patient_id": 42, "expected_edit_count": 0,
               "expected_master_revision": presentation["master_revision"],
               "note": "Reviewed against the case; supervision arranged.",
               "critical_safety_acknowledged": False, "finding_dispositions": []}
    response = client.post(f"/api/plans/jobs/{job_id}/approve-activate", json=request)
    assert response.status_code == 201, response.text
    receipt = response.json()
    assert receipt["patient_id"] == 42 and receipt["output_language"] == "en"
    assert receipt["reviewed_edit_count"] == receipt["activated_edit_count"] == 0
    assert receipt["status"] == "delivered" and receipt["replayed"] is False
    reopened = client.get(f"/api/plans/jobs/{job_id}")
    assert reopened.status_code == 200, reopened.text
    approved = reopened.json()
    assert approved["patient_id"] == 42 and approved["status"] == "approved"
    assert approved["plan_id"] == receipt["plan_id"] and approved["edit_count"] == 0
    recovered = client.get(f"/api/plans/jobs/{job_id}/activation")
    assert recovered.status_code == 200 and recovered.json() == {**receipt, "replayed": True}
    with SessionLocal() as db:
        assert db.execute(text("SELECT count(*) FROM plan_generation_calls")).scalar_one() == 0
        assert db.execute(text("SELECT count(*) FROM plan_activation_receipts")).scalar_one() == 1
    files = ["tests/independence/test_export_safety_atomic_activation.py",
        "tests/features/plan_generation/contract/scenarios.py",
        "tests/features/plan_generation/contract/synthetic_presentations.py",
        "tests/features/plan_generation/api/review_route_harness.py",
        "app/features/plan_generation/api/routes.py",
        "app/features/plan_generation/application/activate_use_case.py",
        "app/features/plan_generation/application/approval_use_case.py",
        "app/features/plan_generation/infrastructure/activation_transaction.py",
        "app/features/plan_generation/infrastructure/plan_writer.py"]
    exchange = {"schema": "uzcure-atomic-activation-fixture/1", "succeeded_job": succeeded,
        "approve_request": request, "approve_response": {"status": 201, "body": receipt},
        "approved_job": approved, "activation_response": {"status": 200, "body": recovered.json()},
        "provenance": {"backend_commit": BACKEND, "synthetic": True,
            "producer_command": "python -m pytest tests/independence/test_export_safety_atomic_activation.py",
            "source_sha256": {name: hashlib.sha256(Path(name).read_bytes()).hexdigest() for name in files},
            "captured_at": datetime.now(timezone.utc).isoformat(),
            "owners": ["SqlPlanWriter", "SqlActivationTransaction"], "provider_calls": 0}}
    Path("/proof-logs/safety-atomic-activation-exchange.json").write_text(json.dumps(exchange, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
