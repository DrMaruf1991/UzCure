"""B2 (Fable audit 5; Astra A-01 CRITICAL on live dcc2b56): VERIFY refused 1-3 sentences of one language and
the whole language stayed closed; the only remedy was a full paid regeneration that can fail the same way, and
the generated master could not be refreshed (GENERATED_MASTER).

Invariant: the doctor may write the refused sentences of that language for the UNCHANGED English; ONE
independent check (no translation request, master revision unchanged) decides; a confirmed language becomes
READY with the doctor's words, an unconfirmed one stays closed. Writer != judge holds: nothing the doctor wrote
is presented before the independent check confirms it."""
from __future__ import annotations

import asyncio
import json
import time
from types import SimpleNamespace

import pytest

from tests.bench import candidate_hooks
from tests.bench.schema_double import SchemaDrivenProvider
from tests.unit.test_candidate_clinical_attacks import CASE, _pipeline, hooks  # noqa: F401 (fixture)


def _refused_russian_job(hooks):  # noqa: F811
    def refuse_one_russian_text(req, value):
        value = candidate_hooks.verify(req, value)
        rows = value.get("presentation_fidelity") or []
        rows[0]["ru"] = False
        return value

    provider = SchemaDrivenProvider(hooks={**hooks, "verify_complete_artifact": refuse_one_russian_text})
    outcome = asyncio.run(_pipeline(provider).run(
        case_text=CASE, target_language="ru", source_ids=["src-1", "src-2"],
        presentation_contract_version="clinical_master/1"))
    # The read's one plan rule (generation_completion.has_plan): a result with no plan body has no plan
    # language, so the job's result carries its phases as the served result does.
    from copy import deepcopy
    return {"__meta": {"artifact": outcome.artifact},
            "phases": deepcopy((outcome.artifact.get("clinical_master") or {}).get("plan", {}).get("phases") or [])}


def _refused(views, language="ru"):
    """Decision 2 (2026-10-16): the verifier's refused sentences are HELD on a READY row (held_paths),
    no longer the unverified_detail of a closed one. Same shape as before: [{path, en, text}]."""
    row = views["presentations"][language]
    held = row.get("held_paths") or {}
    return [{"path": path, **(d or {})} for path, d in held.items()]


def _contract(result):
    from app.features.plan_generation.application.presentation_authority import active_contract

    return active_contract(result)


def test_attestation_holds_only_refused_paths_and_keeps_the_revision(hooks):  # noqa: F811
    from app.features.plan_generation.application.plan_presentations import (
        ATTESTATION_KEY, attest_presentation, master_revision_of)

    result = _refused_russian_job(hooks)
    master, views = _contract(result)
    detail = _refused(views)
    path = detail[0]["path"]
    attested = attest_presentation(result, "ru", {path: "Врач: исправленное предложение."}, master["revision"])
    new_master, _ = _contract(attested)
    assert new_master[ATTESTATION_KEY]["sentences"][path]["en"] == detail[0]["en"]
    assert new_master["revision"] == master["revision"] == master_revision_of(new_master)
    with pytest.raises(ValueError, match="ATTESTATION_PATH_NOT_REFUSED"):
        attest_presentation(result, "ru", {"plan_metadata.not_refused": "x"}, master["revision"])
    with pytest.raises(ValueError, match="ATTESTATION_NOT_NEEDED"):
        attest_presentation(result, "uz", {path: "x"}, master["revision"])
    with pytest.raises(ValueError, match="STALE_MASTER_REVISION"):
        attest_presentation(result, "ru", {path: "x"}, "0" * 64)


def test_a_pending_attestation_is_admitted_on_the_generated_master(hooks):  # noqa: F811
    from app.features.plan_generation.application.plan_presentations import attest_presentation
    from app.features.plan_generation.application.presentation_refresh_eligibility import (
        PRESENTATIONS_CURRENT, refresh_refusal)

    result = _refused_russian_job(hooks)
    master, views = _contract(result)
    result.setdefault("__meta", {})["clinical_master"] = master
    result["__meta"]["plan_presentations"] = views
    # Decision 2: the language is delivered with its sentence held, so there is nothing to refresh
    # (PRESENTATIONS_CURRENT, was GENERATED_MASTER); the attestation is the remedy and is admitted.
    assert refresh_refusal(result, job_current=True) == PRESENTATIONS_CURRENT
    path = _refused(views)[0]["path"]
    attested = attest_presentation(result, "ru", {path: "Врач: исправленное предложение."}, master["revision"])
    assert refresh_refusal(attested, job_current=True) is None


def _propagate(result, *, faithful: bool):
    from app.features.plan_generation.application.plan_presentations import (
        LANGUAGES, _verified_texts, presented_schema_valid, reusable_texts)
    from app.features.plan_generation.application.presentation_propagation import propagate

    master, views = _contract(result)
    reuse = {lang: reusable_texts(master, _verified_texts(master, views, lang) or {}) for lang in LANGUAGES[1:]}
    stages = []

    async def call(request):
        stages.append(request.generation_stage)
        payload = json.loads(request.user_message)
        entries = (payload.get("source") or {}).get("entries") or {}
        answer = {"faithful": {ident: {key: faithful for key in row["targets"]} for ident, row in entries.items()},
                  "issues": []}
        return SimpleNamespace(tool_input=answer)

    views2, final, provenance = asyncio.run(propagate(
        master=master, requested="ru", reuse=reuse, call=call, record=lambda *a: SimpleNamespace(),
        outcome=SimpleNamespace(calls=[]), deadline=time.monotonic() + 600, validate_body=presented_schema_valid))
    return master, views2, final, stages


def test_one_independent_check_and_no_translation_unlocks_the_language(hooks):  # noqa: F811
    from app.features.plan_generation.application.plan_presentations import ATTESTATION_KEY, attest_presentation
    from app.features.plan_generation.application.plan_presentations import TRANSLATE_STAGE, VERIFY_STAGE

    result = _refused_russian_job(hooks)
    master, views = _contract(result)
    detail = _refused(views)
    texts = {d["path"]: "Врач: исправленное предложение " + str(i) + "." for i, d in enumerate(detail)}
    attested = attest_presentation(result, "ru", texts, master["revision"])
    _, views2, final, stages = _propagate(attested, faithful=True)
    assert stages == [VERIFY_STAGE] and TRANSLATE_STAGE not in stages       # one check, no translation
    assert views2["presentations"]["ru"]["state"] == "READY"
    assert set(views2["presentations"]["ru"]["text_by_path"][p] for p in texts) == set(texts.values())
    assert views2["presentations"]["uz"]["state"] == "READY"                 # the others stay current
    assert ATTESTATION_KEY not in final and final["revision"] == master["revision"]
    assert all(s["verified"] for s in views2["attestation"]["sentences"].values())


def test_an_unconfirmed_doctor_sentence_keeps_the_language_closed(hooks):  # noqa: F811
    from app.features.plan_generation.application.plan_presentations import attest_presentation

    result = _refused_russian_job(hooks)
    master, views = _contract(result)
    detail = _refused(views)
    attested = attest_presentation(result, "ru", {detail[0]["path"]: "Неверный перевод."}, master["revision"])
    _, views2, _final, stages = _propagate(attested, faithful=False)
    assert len(stages) == 1
    assert views2["presentations"]["ru"]["state"] != "READY" and not views2["presentations"]["ru"].get("text_by_path")
    assert not any(s["verified"] for s in views2["attestation"]["sentences"].values())


def test_the_not_ready_read_names_each_refused_sentence_for_the_doctor(hooks):  # noqa: F811
    from app.features.plan_generation.application.presentation_authority import project_presentation

    result = _refused_russian_job(hooks)
    _projected, info = project_presentation(result, "ru")
    # Decision 2: the delivered view names its held sentences (held_sentences); the view is not withheld.
    assert info["not_ready"] is None and info["view_state"] == "READY"
    sentences = info["held_sentences"]
    detail = _refused(_contract(result)[1])
    assert [s["path"] for s in sentences] == [d["path"] for d in detail]
    assert all(s["en"] for s in sentences) and info["attestation_pending"] is False


# ── Fable audit 7 blocking findings, each pinned ──
def test_f9_an_attestation_never_touches_the_signed_artifact(hooks):  # noqa: F811
    from app.features.plan_generation.application.plan_presentations import ATTESTATION_KEY, attest_presentation

    result = _refused_russian_job(hooks)
    assert "clinical_master" not in result["__meta"]                      # an unedited job: the artifact's master
    master, views = _contract(result)
    path = _refused(views)[0]["path"]
    attested = attest_presentation(result, "ru", {path: "Врач: предложение."}, master["revision"])
    assert ATTESTATION_KEY not in attested["__meta"]["artifact"]["clinical_master"]
    assert ATTESTATION_KEY in attested["__meta"]["clinical_master"]
    assert attested["__meta"]["artifact"] == result["__meta"]["artifact"]  # signed artifact unchanged


def test_f10_a_failed_check_withdraws_the_attestation_and_keeps_its_outcome(hooks):  # noqa: F811
    from types import SimpleNamespace as NS

    from app.features.plan_generation.application.plan_presentations import ATTESTATION_KEY, attest_presentation
    from app.features.plan_generation.infrastructure.presentation_refresh import _withdraw_attestation

    result = _refused_russian_job(hooks)
    master, views = _contract(result)
    path = _refused(views)[0]["path"]
    job = NS(result_json=attest_presentation(result, "ru", {path: "Врач: предложение."}, master["revision"]))
    assert _withdraw_attestation(job, code="PRESENTATION_REFRESH_INCOMPLETE") is True
    meta = job.result_json["__meta"]
    assert ATTESTATION_KEY not in meta["clinical_master"]
    last = meta["presentation_attestation_history"][-1]
    assert last["outcome"] == "not_confirmed" and last["sentences"][path]["verified"] is False
    from app.features.plan_generation.application.presentation_authority import project_presentation
    _, info = project_presentation(job.result_json, "ru")
    # Decision 2: the view is delivered (sentence held), so the read states the last attestation itself.
    assert info["last_attestation"]["outcome"] == "not_confirmed"


def test_a_hold_sent_again_after_a_failed_check_re_arms_the_check():
    """Fable audit 8 #3: after F10 withdrew a refused attestation, the doctor sent the SAME words again; the
    finished row compared equal to its own snapshot and never re-armed: a pending hold that never ran."""
    from types import SimpleNamespace as NS

    from app.features.plan_generation.application.plan_presentations import ATTESTATION_KEY
    from app.features.plan_generation.infrastructure.presentation_refresh import _new_attestation

    hold = {"language": "ru", "sentences": {"p": {"en": "Walk.", "text": "Идите."}}}
    master = {"revision": "r", ATTESTATION_KEY: hold}
    failed = NS(status="failed", master_snapshot={"master": {"revision": "r", ATTESTATION_KEY: hold}})
    assert _new_attestation(master, failed) is True
    assert _new_attestation({"revision": "r"}, failed) is False            # no hold: nothing to check
    running = NS(status="running", master_snapshot={"master": master})
    assert _new_attestation(master, running) is False                        # an active check is never re-armed
