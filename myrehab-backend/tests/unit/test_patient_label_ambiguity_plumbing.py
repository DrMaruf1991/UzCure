"""The doctor's decisions travel request -> command -> worker unchanged, and the
refusal reaches the client with each line's source, number and bound key.

Admission and the worker must key lines identically, or a decision checked at
admission would not be the one the worker re-checks. Synthetic data only.
"""
import asyncio
import json

from fastapi import HTTPException
from starlette.requests import Request

from app.core.exception_handler import http_exception_handler
from app.features.plan_generation.api.schemas import GeneratePlanRequestDTO
from app.features.plan_generation.domain import GeneratePlanCommand
from app.features.plan_generation.domain.patient_label_ambiguity import (
    CODE,
    PatientLabelAmbiguous,
    admission_sources,
    ambiguous_label_keys,
    require_resolved,
)
from app.features.plan_generation.infrastructure.patient_context_snapshot import source_fingerprint
from app.features.plan_generation.jobs.worker import _candidate_source_texts

CASE = (
    "Patient: john smith, knee pain for 3 weeks.\n"
    "Synthetic case: knee pain after a fall, walks 200 m with a stick, goal stairs at home, no red flags."
)


def _snapshot():
    sources = [
        dict(source_id="document:12", kind="clinical_document",
             text="Discharge summary\nBemor: 58 yoshli ayol, metformin 1000 mg\nTashxis: gonartroz"),
        dict(source_id="document:13", kind="clinical_document", text="Gonarthrosis, left knee."),
    ]
    return dict(
        schema_version="patient360-generation-sources/1",
        subject=dict(patient_id=1, clinic_id=2, doctor_id=3),
        sources=sources,
        content_sha256=source_fingerprint(sources),
    )


def _command(withhold=(), release=()):
    dto = GeneratePlanRequestDTO(
        patient_id=1, case_history_text=CASE, document_ids=[12, 13], output_language="en",
        withhold_ambiguous_label_lines=list(withhold), release_ambiguous_label_lines=list(release),
    )
    return dto, GeneratePlanCommand(doctor_id=3, clinic_id=2, **dto.model_dump(), patient_context_snapshot=_snapshot())


def test_admission_and_worker_key_the_same_lines():
    dto, cmd = _command()
    admitted = ambiguous_label_keys(admission_sources(dto.case_history_text, _snapshot()))
    worker = ambiguous_label_keys(_candidate_source_texts(cmd))
    assert admitted == worker
    assert [key.rsplit("#", 1)[0] for key in admitted] == ["case_history#1", "document:12#2"]


def test_both_decisions_reach_the_worker_command_unchanged():
    case_key, document_key = ambiguous_label_keys(admission_sources(CASE, _snapshot()))
    dto, cmd = _command(withhold=[case_key], release=[document_key])
    assert cmd.withhold_ambiguous_label_lines == [case_key]
    assert cmd.release_ambiguous_label_lines == [document_key]
    assert require_resolved(
        _candidate_source_texts(cmd), cmd.withhold_ambiguous_label_lines, cmd.release_ambiguous_label_lines,
    ) == ([case_key], [document_key])


def test_empty_decisions_leave_the_idempotency_payload_shape_known():
    dto, _ = _command()
    submitted = dto.model_dump(mode="json")
    # routes.enqueue_plan_job pops both empty fields so earlier request hashes hold.
    assert submitted["withhold_ambiguous_label_lines"] == []
    assert submitted["release_ambiguous_label_lines"] == []


def _request():
    return Request({"type": "http", "method": "POST", "path": "/api/plans/jobs", "headers": [], "query_string": b""})


def test_the_refusal_envelope_carries_source_line_and_bound_key_only():
    keys = ambiguous_label_keys(admission_sources(CASE, _snapshot()))
    refused = PatientLabelAmbiguous(keys)
    exc = HTTPException(status_code=422, detail={"code": refused.code, "message": str(refused), "details": refused.locations()})
    response = asyncio.run(http_exception_handler(_request(), exc))
    body = json.loads(response.body)
    assert response.status_code == 422
    assert body["error"]["code"] == CODE
    assert [(row["source_id"], row["line"]) for row in body["error"]["details"]] == [("case_history", 1), ("document:12", 2)]
    assert [row["key"] for row in body["error"]["details"]] == keys
    text = response.body.decode()
    assert "john" not in text and "metformin" not in text


def test_unstructured_details_never_pass_through():
    exc = HTTPException(status_code=422, detail={"code": CODE, "message": "m", "details": [{"text": {"nested": "x"}}, "raw"]})
    body = json.loads(asyncio.run(http_exception_handler(_request(), exc)).body)
    assert body["error"]["details"] == []
