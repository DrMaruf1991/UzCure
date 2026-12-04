"""All explicitly attached source documents retain their durable identities."""

import copy
from types import SimpleNamespace

import pytest
from pydantic import ValidationError

from app.features.plan_generation.api.schemas import GeneratePlanRequestDTO
from app.features.plan_generation.domain.entities import GeneratePlanCommand

from app.features.plan_generation.infrastructure.patient_context_snapshot import source_fingerprint
from app.features.plan_generation.jobs.worker import _candidate_source_texts


def request(**changes):
    return dict(
        patient_id=1,
        output_language="en",
        case_history_text=("Synthetic adult recovering after knee surgery, walking with a frame at home. "
                           "Attached documents provide exact historical observations for the clinician to review before rehabilitation planning."),
        **changes,
    )


def snapshot():
    sources = [
        dict(source_id=f"document:{i}", kind="clinical_document", text=text)
        for i, text in (
            (11, "  First historical source; RIGHT arm.\n"),
            (12, "Второй документ; доза 2.5 мг.  "),
        )
    ]
    return dict(
        schema_version="patient360-generation-sources/1",
        subject=dict(patient_id=1, clinic_id=2, doctor_id=3),
        sources=sources,
        content_sha256=source_fingerprint(sources),
    )


def test_public_request_and_worker_command_retain_all_document_ids():
    dto = GeneratePlanRequestDTO(**request(document_id=12, document_ids=[11, 12]))
    cmd = GeneratePlanCommand(
        doctor_id=3, clinic_id=2, **dto.model_dump(), patient_context_snapshot=snapshot()
    )
    assert dto.document_ids == cmd.document_ids == [11, 12]
    texts = _candidate_source_texts(cmd)
    assert texts["document:11"] == "  First historical source; RIGHT arm.\n"
    assert texts["document:12"] == "Второй документ; доза 2.5 мг.  "


@pytest.mark.parametrize("bad", [[0], [-1], [True], ["11"], [11, None]])
def test_invalid_document_identity_is_explicitly_rejected(bad):
    with pytest.raises(ValidationError):
        GeneratePlanRequestDTO(**request(document_ids=bad))


def test_legacy_single_document_request_still_works():
    dto = GeneratePlanRequestDTO(**request(document_id=12))
    cmd = GeneratePlanCommand(
        doctor_id=3, clinic_id=2, **dto.model_dump(), patient_context_snapshot=snapshot()
    )
    assert _candidate_source_texts(cmd)["document:12"].endswith("2.5 мг.  ")


@pytest.mark.parametrize("missing", [11, 12, 13])
def test_recovery_never_reads_a_bound_document_absent_from_snapshot_and_names_it(missing):
    """NEVER-FAIL d31: left out (never re-read, never borrowed), named to the doctor."""
    from app.features.plan_generation.jobs.worker import _documents_not_attached

    frozen = copy.deepcopy(snapshot())
    frozen["sources"] = [s for s in frozen["sources"] if s["source_id"] != f"document:{missing}"]
    frozen["content_sha256"] = source_fingerprint(frozen["sources"])
    cmd = SimpleNamespace(
        **request(document_id=12, document_ids=[11, 12, missing]),
        doctor_id=3,
        clinic_id=2,
        patient_context_snapshot=frozen,
    )
    texts = _candidate_source_texts(cmd)
    assert f"document:{missing}" not in texts
    assert _documents_not_attached(SimpleNamespace(**vars(cmd), documents_not_attached=[])) == (missing,)
