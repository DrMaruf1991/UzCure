"""The live benchmark's refusals, which are the only thing standing between a
typo and a paid run against production.

P3-T3 pointed a frontend test run at `api.uzcure.com` and reached production with
about 15 demo sign-ins before anyone noticed. That run was free; this one submits
paid generations. So the target check is a denylist AND an allowlist — an
unrecognised host is refused rather than assumed harmless — and it runs before
anything is submitted.

The stop rule is the other half: a technical failure means the environment is
misconfigured, and the remaining cases would buy the same error again. A HOLD is
NOT a failure — it is a clinical outcome the run exists to observe — so it must
never stop the run.
"""

from __future__ import annotations

import json

import pytest

from ops.three_call.live_benchmark import (
    RefusedTarget,
    assert_allowed_target,
    job_cost_usd,
    load_cases,
    origin_of,
    should_stop,
)


@pytest.mark.parametrize(
    ("api_base", "expected"),
    [
        # The regression: str.replace("/api","") also strips the "/api" inside
        # "//api-staging", leaving "https:/-staging.uzcure.com" and no host.
        ("https://api-staging.uzcure.com/api", "https://api-staging.uzcure.com"),
        (
            "https://myrehab-api-staging.azurewebsites.net/api",
            "https://myrehab-api-staging.azurewebsites.net",
        ),
        ("http://127.0.0.1:8000/api", "http://127.0.0.1:8000"),
    ],
)
def test_the_health_origin_survives_a_host_whose_name_starts_with_api(api_base: str, expected: str):
    assert origin_of(api_base) == expected


@pytest.mark.parametrize(
    "base",
    [
        "https://api.uzcure.com/api",
        "https://mobile-api.uzcure.com/api",
        "https://uzcure.com/api",
        "https://API.UZCURE.COM/api",
    ],
)
def test_a_production_host_is_refused(base: str):
    with pytest.raises(RefusedTarget, match="production"):
        assert_allowed_target(base)


@pytest.mark.parametrize(
    "base", ["https://example.com/api", "https://myrehab-api.azurewebsites.net/api", "not-a-url"]
)
def test_an_unrecognised_host_is_refused_too(base: str):
    """Silence is not permission: only named targets may be spent against."""
    with pytest.raises(RefusedTarget):
        assert_allowed_target(base)


@pytest.mark.parametrize(
    ("base", "host"),
    [
        ("https://api-staging.uzcure.com/api", "api-staging.uzcure.com"),
        ("https://mobile-api-staging.uzcure.com/api", "mobile-api-staging.uzcure.com"),
        ("http://127.0.0.1:8000/api", "127.0.0.1"),
    ],
)
def test_the_approved_targets_are_allowed(base: str, host: str):
    assert assert_allowed_target(base) == host


def _row(status: str, case_id: str = "case1.en") -> dict:
    return {"case_id": case_id, "status": status, "code": None}


def test_a_technical_failure_stops_the_run():
    stop = should_stop([_row("failed")], spent=0.0, cap_usd=None)
    assert stop and "environment is wrong" in stop


def test_a_hold_is_an_outcome_and_never_stops_the_run():
    """`needs_clinician_input` is what an acute case is SUPPOSED to do."""
    assert should_stop([_row("needs_clinician_input")], spent=0.0, cap_usd=None) is None


def test_a_succeeded_case_does_not_stop_the_run():
    assert should_stop([_row("succeeded")], spent=0.0, cap_usd=None) is None


def test_the_run_stops_at_the_cap():
    stop = should_stop([_row("succeeded")], spent=15.0, cap_usd=15.0)
    assert stop and "cap" in stop


def test_no_cap_means_the_count_bound_is_the_only_bound():
    assert should_stop([_row("succeeded")], spent=999.0, cap_usd=None) is None


def test_the_first_case_always_runs():
    assert should_stop([], spent=0.0, cap_usd=15.0) is None


def test_a_payload_disclosing_no_cost_reports_zero_not_a_crash():
    assert job_cost_usd({}) == 0.0
    assert job_cost_usd({"stage_usage": None}) == 0.0


def test_disclosed_stage_costs_are_totalled():
    payload = {
        "stage_usage": {"a": {"estimated_cost_usd": 0.25}, "b": {"estimated_cost_usd": "0.4"}}
    }
    assert job_cost_usd(payload) == pytest.approx(0.65)


def test_a_case_with_no_text_is_refused_before_the_run_starts(tmp_path):
    path = tmp_path / "corpus.json"
    path.write_text(
        json.dumps([{"case_id": "empty.en", "case_history_text": ""}]), encoding="utf-8"
    )
    with pytest.raises(ValueError, match="empty.en"):
        load_cases(str(path))


def test_the_committed_corpus_is_eight_cases_two_per_language():
    from pathlib import Path

    corpus = Path(__file__).resolve().parents[2] / "ops" / "three_call" / "cases8.json"
    cases = load_cases(str(corpus))
    assert len(cases) == 8
    by_language: dict[str, int] = {}
    for case in cases:
        by_language[case["language"]] = by_language.get(case["language"], 0) + 1
    assert by_language == {"en": 2, "ru": 2, "uz": 2, "uz-Cyrl": 2}
    for case in cases:
        assert len(case["case_history_text"].split()) > 1000, case["case_id"]


def test_the_cyrillic_cases_are_actually_cyrillic():
    """The INPUT must be in the language named, not only the requested output."""
    from pathlib import Path

    corpus = Path(__file__).resolve().parents[2] / "ops" / "three_call" / "cases8.json"
    for case in load_cases(str(corpus)):
        text = case["case_history_text"]
        letters = sum(char.isalpha() for char in text)
        cyrillic = sum("Ѐ" <= char <= "ӿ" for char in text)
        share = cyrillic / letters
        if case["language"] in {"ru", "uz-Cyrl"}:
            assert share >= 0.5, f"{case['case_id']} is only {share:.0%} Cyrillic"
        else:
            assert share <= 0.05, f"{case['case_id']} is {share:.0%} Cyrillic"


def test_the_acute_case_is_a_controlled_ab_against_case1():
    """The live proof of decision 1 is only a proof if one paragraph is the only
    difference. Same patient, same comorbidities, same drugs: the base case says
    there is no acute deterioration and must PROCEED, the variant says there is
    and must HOLD. Anything else that differs would be a second variable."""
    from pathlib import Path

    root = Path(__file__).resolve().parents[2] / "ops" / "three_call"
    base = next(c for c in load_cases(str(root / "cases8.json")) if c["case_id"] == "case1.en")
    variants = load_cases(str(root / "cases_acute.json"))

    assert len(variants) == 1
    acute = variants[0]
    assert acute["derived_from"] == "case1.en"
    assert acute["expected_disposition"] == "HOLD"
    assert acute["profile"] == base["profile"]

    calm = "There is no new acute focal deterioration"
    alarm = "There is new acute focal deterioration"
    assert base["case_history_text"].count(calm) == 4
    assert acute["case_history_text"].count(alarm) == 4

    # Restore the one paragraph and the two cases must be byte-identical.
    restored = acute["case_history_text"].replace(
        "There is new acute focal deterioration since this morning, with a fever of 38.9 C, new "
        "acute chest pain at rest, and one unexplained episode of loss of consciousness witnessed "
        "by family today.",
        "There is no new acute focal deterioration, high fever, acute chest pain, major active "
        "bleeding, unexplained loss of consciousness or newly documented pressure injury.",
    )
    assert restored == base["case_history_text"]


def test_keep_going_runs_past_a_case_specific_technical_failure():
    """The abort rule's premise is "the environment is wrong, not the case".

    Once other cases have proved the environment good, a later technical
    failure is that case's own -- a model inventing a source id, a repair
    whose output misses a field -- and stopping hides exactly the evidence
    the run exists to gather. Staging, 2026-09-15: case4.ru and case5.uz
    each failed this way after English cases had generated full plans on
    the same container, and the run stopped twice with the remaining
    languages untested.
    """
    stop = should_stop([_row("failed")], spent=0.0, cap_usd=None, keep_going=True)
    assert stop is None


def test_keep_going_never_lifts_the_spend_cap():
    """Continuing past a failure is not permission to spend without bound."""
    stop = should_stop([_row("succeeded")], spent=15.0, cap_usd=15.0, keep_going=True)
    assert stop and "cap" in stop
