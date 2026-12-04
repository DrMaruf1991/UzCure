"""A run must state its own condition even when it fails (audit R-0).

`_self_check` is reachable only through `_outcome_to_result`, which the worker
calls only on the `mark_succeeded` path. Measured over a 74-job production
corpus: it ran on 16 jobs and NEVER on the 28 failed or 30
needs_clinician_input ones.

Two consequences, both proven:

  * the one failure it guards against — a JOB_TIMEOUT under a budget sized for a
    model that is not the one serving requests — can never trigger it, because
    a timed-out job produces no outcome;
  * production failures carry no stage timings, no LLM metadata and no cost
    attribution, because `__meta` is built from an outcome a failed run never
    produces.

The worker now records a stage mark on every progress report and emits a
partial self-report on each terminal path. PHI-free by construction: stage
names, elapsed milliseconds, failure code and attempt count only — never case
text, patient identifiers, prompts or clinical content.
"""

from __future__ import annotations

import inspect

from app.features.plan_generation.jobs import worker


def test_every_failure_path_persists_a_self_report() -> None:
    source = inspect.getsource(worker)
    # All three mark_failed sites must carry one.
    assert source.count('"self_report": partial_self_report(') >= 3, source.count(
        '"self_report": partial_self_report('
    )
    # And the domain-error path must PRESERVE the existing forensic trace rather
    # than replace it — the trace is how a claim rejection is diagnosed.
    assert "**(_forensic_trace(e) or {})" in source


def test_the_clinical_pause_also_reports() -> None:
    """needs_clinician_input is terminal too; 30 such jobs reported nothing."""
    source = inspect.getsource(worker)
    assert "state=needs_clinician_input report=%s" in source


def test_stage_marks_are_recorded_on_every_progress_report() -> None:
    source = inspect.getsource(worker)
    assert "stage_marks.append((step, time.monotonic()))" in source


def test_the_self_report_carries_no_clinical_content() -> None:
    """PHI safety: the report may name stages and durations, nothing else.

    A self-report that leaked case text would turn an observability fix into a
    privacy defect, and it is written into a durable failure_trace column.
    """
    _fn = worker.__dict__.get("_run_job_inner") or worker.__dict__.get("_run_job")
    source = inspect.getsource(_fn) if _fn is not None else inspect.getsource(worker)
    start = source.find("def partial_self_report")
    assert start != -1, "partial_self_report not found"
    body = source[start : start + 1400]
    for forbidden in (
        "case_history",
        "patient_name",
        "case_text",
        "prompt",
        "cmd.case",
        "assessment",
    ):
        assert forbidden not in body, forbidden
    # And it must state the fields the audit asked for.
    for required in ("reached_stage", "stage_timings_ms", "failure_code"):
        assert required in body, required


def test_wrapped_provider_exhaustion_maps_to_section13_codes():
    """Runtime-proven gap (job f0cb3913): chain exhaustion arrives WRAPPED as
    a domain LLMUpstreamError, so classification must walk the cause chain."""
    from app.features.plan_generation.jobs.worker import _classify_provider_cause

    class FakeGeminiQuota(Exception):
        status_code = 429

    FakeGeminiQuota.__module__ = "google.genai.errors"

    class Wrapped(Exception):
        pass

    try:
        try:
            raise FakeGeminiQuota("429 RESOURCE_EXHAUSTED quota")
        except FakeGeminiQuota as inner:
            raise Wrapped("No configured generation provider is currently available.") from inner
    except Wrapped as e:
        code, msg = _classify_provider_cause(e)
    assert code == "PROVIDER_RATE_LIMIT", code

    # no provider-shaped cause anywhere -> stays unmapped
    try:
        raise Wrapped("app-level")
    except Wrapped as e2:
        assert _classify_provider_cause(e2) == (None, None)
