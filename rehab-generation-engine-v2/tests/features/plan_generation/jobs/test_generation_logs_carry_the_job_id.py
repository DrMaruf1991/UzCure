"""Generation log lines carry the job id the job table minted (ledger N3).

`SqlJobRepo.create` mints `uuid.uuid4().hex` (32 hex digits). The log context
validated it against the hyphenated request-id contract, so every generation
log line carried an empty job id. Driven through the real span the worker
opens (`telemetry.generation_span`), with an id minted exactly as `create` does.
"""

from __future__ import annotations

import uuid

from app.core.request_context import get_generation_context, set_generation_context
from app.core.telemetry import generation_span


def test_the_worker_span_binds_a_minted_job_id_to_the_log_context():
    job_id = uuid.uuid4().hex  # job_repo.SqlJobRepo.create
    with generation_span(job_id, "uz"):
        assert get_generation_context()[0] == job_id


def test_the_hyphenated_form_still_binds_and_free_text_never_does():
    dashed = str(uuid.uuid4())
    token = set_generation_context(dashed, "")
    try:
        assert get_generation_context()[0] == dashed
    finally:
        from app.core.request_context import reset_generation_context

        reset_generation_context(token)
    for hostile in ("patient Ivanov", "x" * 32, "", "0123456789abcdef0123456789abcdeg"):
        token = set_generation_context(hostile, "")
        try:
            assert get_generation_context()[0] == ""
        finally:
            from app.core.request_context import reset_generation_context

            reset_generation_context(token)
