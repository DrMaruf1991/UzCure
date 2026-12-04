"""The request must state its own language condition, so a machine can assert it.

WHY THIS FILE EXISTS
--------------------
Every Uzbek-Cyrillic defect in this system was found by reading code:
  * plan_writer truncated "uz-cyrl" to "uz-cy" (a stale VARCHAR(5) slice),
  * schemas/patient.py rejected "uz-cyrl" outright (a hardcoded regex),
  * notification_jobs fed the raw code into base-locale tables and went silent.
None of them were caught by a test, because the response looked identical
whether the language survived the pipeline or not. There was no observable.

`__meta.language` is that observable. It reports the whole chain

    requested -> (source) -> resolved -> stamped -> observed script

and collapses it to one boolean, `consistent`, that a caller can assert on every
single generation without knowing where a drop might happen.

These tests assert the REPORT IS HONEST — that it goes False when the chain is
actually broken. A self-report that always says "fine" is worse than none, so
each break below is simulated against the real reporter, not mocked away.
"""

from __future__ import annotations

import pytest

from app.features.plan_generation.domain import GeneratePlanCommand, PlanLanguage
from app.features.plan_generation.infrastructure.language_check import (
    expected_script,
    observed_script,
)
from app.features.plan_generation.jobs.worker import _language_self_report

CYRILLIC_BODY = "Беморга кунлик машқлар тайинланади. Тиззани аста-секин букинг."
LATIN_BODY = "Bemorga kunlik mashqlar tayinlanadi. Tizzani asta-sekin buking."
RUSSIAN_BODY = "Пациенту назначаются ежедневные упражнения."
ENGLISH_BODY = "The patient is prescribed daily exercises."

BODY_FOR = {
    PlanLanguage.EN: ENGLISH_BODY,
    PlanLanguage.UZ: LATIN_BODY,
    PlanLanguage.RU: RUSSIAN_BODY,
    PlanLanguage.UZ_CYRILLIC: CYRILLIC_BODY,
}


def _cmd(resolved: PlanLanguage, *, requested=None, source="default"):
    return GeneratePlanCommand(
        doctor_id=1,
        clinic_id=1,
        case_history_text="x" * 40,
        output_language=resolved,
        output_language_requested=requested,
        output_language_source=source,
    )


def _public(lang: PlanLanguage, *, stamped=None, body=None):
    return {
        "output_language": lang.value if stamped is None else stamped,
        "plan_metadata": {"diagnosis_short": body or BODY_FOR[lang]},
    }


# ── the happy path, for every language ──────────────────────────────────────


@pytest.mark.parametrize("lang", list(PlanLanguage))
def test_consistent_when_the_whole_chain_holds(lang):
    report = _language_self_report(_cmd(lang, requested=lang.value, source="request"), _public(lang))
    assert report["consistent"] is True, report["mismatches"]
    assert report["resolved"] == lang.value
    assert report["stamped"] == lang.value
    assert report["observed_script"] == report["expected_script"] == expected_script(lang)


@pytest.mark.parametrize("lang", list(PlanLanguage))
def test_report_names_the_source_it_came_from(lang):
    for source in ("request", "patient", "default"):
        r = _language_self_report(_cmd(lang, source=source), _public(lang))
        assert r["source"] == source


# ── the report must go FALSE on each real break ─────────────────────────────


def test_detects_the_truncation_that_shipped_to_production():
    """The exact prod defect: rehab_plans held 'uz-cy' while resolved was 'uz-cyrl'."""
    report = _language_self_report(
        _cmd(PlanLanguage.UZ_CYRILLIC, requested="uz-cyrl", source="request"),
        _public(PlanLanguage.UZ_CYRILLIC, stamped="uz-cy"),
    )
    assert report["consistent"] is False
    assert any("uz-cy" in m for m in report["mismatches"])


def test_detects_an_explicit_request_being_silently_downgraded():
    """Doctor asks for uz-cyrl, pipeline yields Latin uz — the collapse defect."""
    report = _language_self_report(
        _cmd(PlanLanguage.UZ, requested="uz-cyrl", source="request"),
        _public(PlanLanguage.UZ),
    )
    assert report["consistent"] is False
    assert any("uz-cyrl" in m for m in report["mismatches"])


def test_detects_the_model_answering_in_the_wrong_script():
    """Resolved + stamped uz-cyrl, but the LLM actually replied in Latin."""
    report = _language_self_report(
        _cmd(PlanLanguage.UZ_CYRILLIC, requested="uz-cyrl", source="request"),
        _public(PlanLanguage.UZ_CYRILLIC, body=LATIN_BODY),
    )
    assert report["consistent"] is False
    assert any("script" in m for m in report["mismatches"])


def test_detects_one_cyrillic_field_hidden_inside_a_latin_dominant_plan():
    """The live TKA defect: aggregate Latin hid one Cyrillic phase claim."""
    public = _public(PlanLanguage.UZ, body=LATIN_BODY * 8)
    public["phases"] = [
        {
            "phase_name": "Тизза эндопротезидан кейинги физиотерапия",
            "goal": "Ҳаракатчанлик ва мушак кучини яхшилаш.",
        }
    ]
    report = _language_self_report(_cmd(PlanLanguage.UZ), public)
    assert report["consistent"] is False
    assert report["field_script_mismatches"] == [
        "phases.0.phase_name",
        "phases.0.goal",
    ]


def test_detects_a_russian_plan_masquerading_as_uzbek_cyrillic():
    """Both are Cyrillic, so the SCRIPT is right and the LANGUAGE is not.

    A letter list (ы/щ vs ў/қ/ғ/ҳ) named the field here (ledger A08-2) until
    the owner's spec removed it (audit X3): which language a field is in is the
    verifier's LANGUAGE_MEANING_ERROR verdict. The report names the field the
    verifier judged, and the script observation stays "cyrillic".
    """
    cmd = _cmd(PlanLanguage.UZ_CYRILLIC, requested="uz-cyrl", source="request")
    public = _public(PlanLanguage.UZ_CYRILLIC, body=RUSSIAN_BODY)
    report = _language_self_report(
        cmd,
        public,
        verdicts=[
            {"claim_path": "plan.plan_metadata.diagnosis_short", "verdict": "LANGUAGE_MEANING_ERROR"}
        ],
    )
    assert report["observed_script"] == "cyrillic"
    assert report["consistent"] is False
    assert report["field_language_mismatches"] == ["plan.plan_metadata.diagnosis_short"]
    # The server never guesses it from letters.
    assert _language_self_report(cmd, public)["field_language_mismatches"] == []


def test_empty_plan_body_is_unknown_script_not_a_false_alarm():
    """An abstention has no prose; absence of evidence must not read as a break."""
    report = _language_self_report(
        _cmd(PlanLanguage.UZ_CYRILLIC, requested="uz-cyrl", source="request"),
        {"output_language": "uz-cyrl", "plan_metadata": {}},
    )
    assert report["observed_script"] == "unknown"
    assert report["consistent"] is True


# ── the script detector itself ──────────────────────────────────────────────


@pytest.mark.parametrize(
    "text,expected",
    [
        (CYRILLIC_BODY, "cyrillic"),
        (LATIN_BODY, "latin"),
        (RUSSIAN_BODY, "cyrillic"),
        (ENGLISH_BODY, "latin"),
        ("", "unknown"),
        ("123 / 456 — 78%", "unknown"),
        # Latin medical abbreviations inside Cyrillic prose stay Cyrillic.
        ("Беморда NYHA II ва BNP 120 pg/mL кузатилди", "cyrillic"),
    ],
)
def test_observed_script(text, expected):
    assert observed_script(text) == expected


def test_every_plan_language_declares_an_expected_script():
    for lang in PlanLanguage:
        assert expected_script(lang) in {"latin", "cyrillic"}


def test_uz_and_uz_cyrl_are_the_same_language_in_different_scripts():
    """The distinction the whole class of defects kept erasing."""
    assert expected_script(PlanLanguage.UZ) == "latin"
    assert expected_script(PlanLanguage.UZ_CYRILLIC) == "cyrillic"
