"""POST /api/plans/jobs states the limits it enforces, in the unit it enforces (FE-7, N5).

FE-7: the case history is 20 to 900 WORDS, but a `min_length=20` on the field
answered any text under 20 CHARACTERS with pydantic's "at least 20 characters"
before the word rule ran, so a doctor who typed "knee pain" was told about
characters and never saw CASE_HISTORY_TOO_SHORT.

N5: `document_ids` had no bound, so one request could name any number of ids,
each an ownership read and a Patient360 capture before admission.

Both are driven through the real route with the production error envelope.
"""

from __future__ import annotations

from types import SimpleNamespace

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.api.deps import get_current_clinic_id, require_verified_doctor
from app.db.database import get_db
from app.features.plan_generation.api.routes import router


@pytest.fixture
def client(monkeypatch):
    monkeypatch.setattr(
        "app.features.plan_generation.api.routes.schedule_job", lambda job_id, payload: None
    )
    app = FastAPI()
    from app.core.exception_handler import register_exception_handlers

    register_exception_handlers(app)
    app.include_router(router, prefix="/api/plans")
    app.dependency_overrides[get_db] = lambda: SimpleNamespace()
    app.dependency_overrides[require_verified_doctor()] = lambda: SimpleNamespace(
        id=7, role="doctor"
    )
    app.dependency_overrides[get_current_clinic_id] = lambda: 11
    return TestClient(app)


def _details(response) -> list[dict]:
    body = response.json()
    assert response.status_code == 422, body
    assert body["error"]["code"] == "VALIDATION_ERROR"
    return body["error"]["details"]


@pytest.mark.parametrize("text", ["knee pain", "pain", "Right knee, 3 days"])
def test_a_case_history_under_20_characters_is_refused_in_words(client, text):
    details = _details(client.post("/api/plans/jobs", json={"case_history_text": text}))
    messages = " ".join(row["message"] for row in details)
    assert "CASE_HISTORY_TOO_SHORT" in messages
    assert f"has {len(text.split())} words" in messages
    assert "character" not in messages


def test_a_short_history_of_many_characters_gets_the_same_word_reason(client):
    text = "Postoperative anterior cruciate reconstruction"  # 4 words, 46 characters
    details = _details(client.post("/api/plans/jobs", json={"case_history_text": text}))
    assert any("CASE_HISTORY_TOO_SHORT" in row["message"] for row in details)


def test_document_ids_are_bounded_and_refused_not_truncated(client):
    from app.features.plan_generation.api.schemas import MAX_ATTACHED_DOCUMENTS

    history = " ".join(["word"] * 25)
    over = list(range(1, MAX_ATTACHED_DOCUMENTS + 2))
    details = _details(
        client.post("/api/plans/jobs", json={"case_history_text": history, "document_ids": over})
    )
    assert any(row["field"].endswith("document_ids") for row in details)
    assert any(row["type"] == "too_long" for row in details)
