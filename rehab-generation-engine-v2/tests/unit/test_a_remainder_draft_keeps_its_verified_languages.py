"""A partly refused plan presents its verified leaves in every language VERIFY confirmed (one delivery path).

Independent audit (Fable, D3, 2026-10-09): a d18 remainder - VERIFY refused a
phase's name and goal, the rest of the plan stands - kept only the English
master: its presentation rows stayed "not_attempted", so the Russian or Uzbek
doctor read English and approval waited on PRESENTATION_NOT_READY although the
AUTHOR had written each kept sentence's translations and VERIFY had confirmed
them in the same three calls. They are now derived from those pairs, with no
call; what VERIFY did not confirm stays closed.
"""

from __future__ import annotations

import asyncio

from tests.bench import candidate_hooks
from tests.bench.schema_double import SchemaDrivenProvider
from tests.unit.test_candidate_clinical_attacks import CASE, _pipeline, hooks  # noqa: F401 (fixture)


def _run(hooks, verify, language):  # noqa: F811
    provider = SchemaDrivenProvider(hooks={**hooks, "verify_complete_artifact": verify})
    return asyncio.run(_pipeline(provider).run(
        case_text=CASE, target_language=language, source_ids=["src-1", "src-2"],
        presentation_contract_version="clinical_master/1",
    ))


def _refuse_phase_title(req, value):
    value = candidate_hooks.verify(req, value)
    for row in value["verdicts"]:
        if row.get("claim_path") in {"phases.0.phase_name", "phases.0.goal"}:
            row["verdict"] = "UNSUPPORTED"
    return value


def test_a_remainder_presents_its_verified_text_in_the_doctors_language(hooks):  # noqa: F811
    outcome = _run(hooks, _refuse_phase_title, "ru")
    artifact = outcome.artifact
    # One delivery path (R-W7-1): the refused phase texts are withheld on the plan itself.
    assert artifact.get("delivery") != "DOCTOR_DRAFT" and outcome.disposition == "PROCEED", artifact.get("draft")
    views = artifact["plan_presentations"]
    assert artifact["clinical_master"]["language"] == "en"
    ru = views["presentations"]["ru"]
    assert ru["state"] == "READY", ru
    assert ru["text_by_path"], "the kept, verified sentences reached Russian"
    assert views["displayed_language"] == "ru"
    from app.features.plan_generation.application.candidate_runner import to_generation_outcome

    assert to_generation_outcome(outcome, "ru").plan.output_language == "ru"


def test_what_verify_did_not_confirm_stays_closed_in_the_remainder(hooks):  # noqa: F811
    def refuse_title_and_russian(req, value):
        value = _refuse_phase_title(req, value)
        for row in value.get("presentation_fidelity") or []:  # S8 wire: one row per ID
            row["ru"] = False
        return value

    outcome = _run(hooks, refuse_title_and_russian, "ru")
    rows = outcome.artifact["plan_presentations"]["presentations"]
    # candidate 44 (Fable C41): every authored Russian sentence the verifier refused is HELD by
    # name and delivered marked; the reviewed registry texts are presented by their identity
    # with the verifier's dissent recorded. No refused sentence is presented as verified.
    assert rows["ru"]["state"] == "READY" and rows["ru"]["reason"] == "author_translated_sentences_held", rows["ru"]
    assert rows["ru"]["held_paths"] and rows["ru"].get("reviewed_text_disputed")
    assert rows["uz"]["state"] == "READY"
    assert outcome.artifact["plan_presentations"]["displayed_language"] == "ru"
