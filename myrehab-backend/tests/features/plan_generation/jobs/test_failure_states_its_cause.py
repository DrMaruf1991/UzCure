"""A failed generation must say WHY, not just that it failed.

Since 68fa422f the answer lives in two places and the split is the point:
`_cause_chain` feeds plain columns and logs, so it carries STRUCTURE only
(error_type/status/code) and never exception prose, which could echo clinical
input back into an unencrypted store. `_encrypted_cause_chain` feeds the
EncryptedJSON column and keeps the full text. The root cause is retained; what
changed is which column may hold it.
"""

from __future__ import annotations

import inspect


def test_cause_chain_flattens_raise_from():
    from app.features.plan_generation.jobs.worker import (
        _cause_chain,
        _encrypted_cause_chain,
    )

    try:
        try:
            try:
                raise ValueError("openai read timeout after 660s")
            except ValueError as inner:
                raise TimeoutError("provider deadline exceeded") from inner
        except TimeoutError as mid:
            raise RuntimeError("LLM unavailable") from mid
    except RuntimeError as top:
        chain = _encrypted_cause_chain(top)
        structured = _cause_chain(top)

    assert "RuntimeError" in chain
    assert "TimeoutError" in chain
    assert "openai read timeout after 660s" in chain, (
        "the ROOT cause was dropped — this is exactly the information the generic "
        "doctor-facing message discards"
    )

    # The other half of the split: the plain-column form names the types and
    # the provider code, and carries none of the prose.
    assert "RuntimeError" in structured and "PROVIDER_TIMEOUT" in structured
    assert "openai read timeout after 660s" not in structured, (
        "exception prose reached the unencrypted column"
    )


def test_cause_chain_terminates_on_a_self_referential_chain():
    from app.features.plan_generation.jobs.worker import _cause_chain

    a = ValueError("a")
    b = ValueError("b")
    a.__cause__ = b
    b.__cause__ = a
    assert _cause_chain(a)  # must not hang


def test_every_mark_failed_call_carries_a_detail():
    """A failure path that omits `detail` is a failure nobody can diagnose."""
    from app.features.plan_generation.jobs import worker

    src = inspect.getsource(worker)
    calls = src.count("job_repo.mark_failed(")
    with_detail = src.count("detail=")
    assert calls > 0
    assert with_detail >= calls, (
        f"{calls} mark_failed call(s) but only {with_detail} carry a detail — "
        "at least one failure path still reports nothing but the generic message"
    )


def test_error_detail_reaches_the_wire():
    from app.features.plan_generation.api.schemas import JobStatusResponse

    assert "error_detail" in JobStatusResponse.model_fields


def test_forensic_trace_is_encrypted_at_rest_and_never_reaches_job_status_api():
    from app.core.encryption import EncryptedJSON
    from app.features.plan_generation.api.schemas import JobStatusResponse
    from app.models.plan_generation_job import PlanGenerationJob

    assert isinstance(PlanGenerationJob.__table__.c.failure_trace_json.type, EncryptedJSON)
    assert "failure_trace_json" not in JobStatusResponse.model_fields
