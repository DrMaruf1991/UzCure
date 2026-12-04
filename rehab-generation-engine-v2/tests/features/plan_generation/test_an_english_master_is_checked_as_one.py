"""Root L2: an English-master run's language self-check judges the master in
English and every READY presentation in its own language.

STAGING (2026-10-10, jobs 092c21f0 uz, 8b29f360 ru, bdd24020 uz-cyrl): the
worker compared the English master (stamped "en", forced by
candidate_pipeline for clinical_master/1) with the REQUESTED language, so
every non-English generation reported `stamped='en' != resolved='uz'` and every
field "wrong script", was escalated `plan_self_check_failed` and blocked
approval with SELF_CHECK_UNREVIEWED - whatever its translations were.

The report is still honest: a wrong-script master, a foreign word inside a
READY presentation and a legacy (non-master) body in the wrong language are
all reported.
"""

from __future__ import annotations

from copy import deepcopy

import pytest

from app.features.plan_generation.application import plan_presentations as p
from app.features.plan_generation.domain import GeneratePlanCommand, PlanLanguage
from app.features.plan_generation.infrastructure.fixture_provider import fixture_translation
from app.features.plan_generation.jobs.worker import _language_self_report

PLAN = {"output_language": "en",
        "plan_metadata": {"diagnosis_short": "Rehabilitation after right knee surgery."},
        "phases": [{"goal": "Walk safely with a frame.", "exercises": [
            {"exercise_id": None, "need_id": "n1", "sets": 2, "reps": 8,
             "notes": "Stop if the right knee hurts."}]}]}


def _cmd(requested: str) -> GeneratePlanCommand:
    return GeneratePlanCommand(
        doctor_id=1, clinic_id=1, case_history_text="x" * 40,
        output_language=PlanLanguage.from_str(requested), output_language_requested=requested,
        output_language_source="request", presentation_contract_version=p.MASTER_CONTRACT,
    )


def _contract(requested: str, *, ready=True, damage=None):
    master = p.make_master(deepcopy(PLAN))
    texts = sorted(set(p._authored_texts(master).values()))
    pairs = {text: {lang: fixture_translation(text, lang) for lang in p.LANGUAGES[1:]} for text in texts}
    if damage is not None:
        damage(pairs)
    fidelity = {text: {lang: ready for lang in p.LANGUAGES[1:]} for text in texts}
    return master, p.derive_presentations(master=master, requested=requested, pairs=pairs, fidelity=fidelity)


@pytest.mark.parametrize("requested", ["ru", "uz", "uz-cyrl", "en"])
def test_an_english_master_with_ready_presentations_is_consistent(requested):
    master, views = _contract(requested)
    assert {row["state"] for row in views["presentations"].values()} == {"READY"}
    report = _language_self_report(_cmd(requested), deepcopy(master["plan"]), presentation=(master, views))
    assert report["consistent"] is True, report["mismatches"]
    assert report["body_language"] == "en" and report["resolved"] == requested
    assert report["presentations"] == {"ru": "READY", "uz": "READY", "uz-cyrl": "READY"}


@pytest.mark.parametrize("requested", ["ru", "uz-cyrl"])
def test_a_presentation_that_is_not_ready_is_observed_not_judged(requested):
    # A language with NO translations is not ready (translation_missing). A merely
    # unconfirmed translation is held and its language delivered (decision 2).
    master, views = _contract(requested, damage=lambda pairs: pairs.clear())
    report = _language_self_report(_cmd(requested), deepcopy(master["plan"]), presentation=(master, views))
    assert report["consistent"] is True, report["mismatches"]
    assert set(report["presentations"].values()) == {"UNVERIFIED"}


def test_without_the_master_contract_the_english_body_is_still_a_mismatch():
    """The reproduction of L2: judged against the requested language, the
    English master is inconsistent. A legacy body keeps exactly that check."""
    master, _ = _contract("uz")
    report = _language_self_report(_cmd("uz"), deepcopy(master["plan"]))
    assert report["consistent"] is False
    assert report["mismatches"][0] == "stamped='en' != resolved='uz'"


def test_a_master_that_is_not_english_is_reported():
    master, views = _contract("ru")
    # The master's OWN plan is what is judged against English (the persisted
    # body is the displayed presentation and is judged in its own language).
    master = deepcopy(master)
    master["plan"]["plan_metadata"]["diagnosis_short"] = "Реабилитация после операции на правом колене."
    public = deepcopy(master["plan"])
    report = _language_self_report(_cmd("ru"), public, presentation=(master, views))
    assert report["consistent"] is False
    assert any("diagnosis_short" in str(m) or "foreign" in str(m) or "script" in str(m)
               for m in report["mismatches"]), report["mismatches"]


def test_a_stamp_other_than_the_displayed_language_or_the_masters_is_reported():
    master, views = _contract("ru")
    # Valid stamps in master mode: the displayed language (persisted shape) or "en" (the master).
    for stamp in ("ru", "en"):
        public = {**deepcopy(master["plan"]), "output_language": stamp}
        report = _language_self_report(_cmd("ru"), public, presentation=(master, views))
        assert not [m for m in report["mismatches"] if m.startswith("stamped=")], report["mismatches"]
    public = {**deepcopy(master["plan"]), "output_language": "uz"}
    report = _language_self_report(_cmd("ru"), public, presentation=(master, views))
    assert "stamped='uz' not in {displayed='ru', 'en'}" in report["mismatches"]


def test_a_foreign_word_inside_a_ready_presentation_is_reported_in_its_language():
    def leak(pairs):
        english = "Walk safely with a frame."
        pairs[english]["ru"] = pairs[english]["ru"].rstrip(".") + " reassessment."

    master, views = _contract("ru", damage=leak)
    assert views["presentations"]["ru"]["state"] == "READY"
    report = _language_self_report(_cmd("ru"), deepcopy(master["plan"]), presentation=(master, views))
    assert report["consistent"] is False
    assert any(m.startswith("ru: ") and "reassessment" in m for m in report["mismatches"]), report["mismatches"]


# STAGING 2026-10-16, job 54185d9d (build cf20b230, ru request): the worker
# self-checks `outcome.plan.to_api_dict()`, and candidate_runner.presented_plan_body
# had already projected the DISPLAYED presentation into that plan and stamped it
# "ru". The check still judged it as the English master: "stamped='ru' !=
# master='en'", "script observed=cyrillic expected=latin", 90 wrong-script
# fields, escalated plan_self_check_failed. The same signature on every
# non-English job inspected (7d7c7567 uz). The fixture above never produced that
# shape, so root L2's test passed while staging failed.
@pytest.mark.parametrize("requested", ["ru", "uz", "uz-cyrl"])
def test_the_presented_body_the_worker_persists_is_judged_in_its_own_language(requested):
    from app.features.plan_generation.application.candidate_runner import presented_plan_body

    master, views = _contract(requested)
    presented, language = presented_plan_body({"clinical_master": master, "plan_presentations": views}, "en")
    assert language == requested
    presented["output_language"] = language  # candidate_runner.to_generation_outcome: plan.output_language = target_language
    report = _language_self_report(_cmd(requested), presented, presentation=(master, views))
    assert report["consistent"] is True, report["mismatches"]
    assert report["body_language"] == "en"
    assert report["presentations"] == {"ru": "READY", "uz": "READY", "uz-cyrl": "READY"}
