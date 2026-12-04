"""Silent root (live dcc2b56, 2026-10-13; Fable audit 5 F1-F4): VERIFY judged 1-3 of 75-111 presentation texts
not equivalent in a language and said, per text, what differs (presentation_issues). The pipeline collected
those issues (outcome.presentation_issues) and nothing read them; derive_presentations collapsed the language's
per-path problems to one reason and a count. The whole language was locked (UNVERIFIED, no body) and the doctor
was never told which sentence, in which language, was refused.

Invariant: every text the server does not present in a language is named, per path, on that language's row
(`unverified_detail`), and the doctor receives one typed finding per locked language naming those paths; the
verifier's own note is kept with it. Decision 2 keeps authored text visible with an explicit hold; the doctor still receives the refused paths and approval remains blocked."""
from __future__ import annotations

import asyncio

from tests.bench import candidate_hooks
from tests.bench.schema_double import SchemaDrivenProvider
from tests.unit.test_candidate_clinical_attacks import CASE, _pipeline, hooks  # noqa: F401 (fixture)


def _run(hooks, verify):  # noqa: F811
    provider = SchemaDrivenProvider(hooks={**hooks, "verify_complete_artifact": verify})
    return asyncio.run(_pipeline(provider).run(
        case_text=CASE, target_language="ru", source_ids=["src-1", "src-2"],
        presentation_contract_version="clinical_master/1",
    ))


def _refuse_one_russian_text(req, value):
    value = candidate_hooks.verify(req, value)
    rows = value.get("presentation_fidelity") or []
    assert rows, "the fixture VERIFY judges presentation texts"
    rows[0]["ru"] = False
    value.setdefault("presentation_issues", []).append(
        {"id": rows[0]["id"], "language": "ru", "issue": "the Russian narrows the stop rule"})
    return value


def test_the_refused_sentence_is_named_per_path_and_reaches_the_doctor(hooks):  # noqa: F811
    outcome = _run(hooks, _refuse_one_russian_text)
    rows = outcome.artifact["plan_presentations"]["presentations"]
    ru = rows["ru"]
    assert ru["state"] == "READY" and ru.get("text_by_path")
    held = ru.get("held_paths") or {}
    assert held, "unconfirmed text is visible only with an explicit hold"
    detail = [{"path": path, **value} for path, value in held.items()]
    assert detail and all(d["problem"] == "semantic_fidelity_not_verified" for d in detail), detail
    paths = sorted(d["path"] for d in detail)
    assert len(paths) == len(held)
    from app.features.plan_generation.application.presentation_authority import held_sentences_blocker
    result = {"__meta": {"artifact": outcome.artifact}}
    blocker = held_sentences_blocker(result)
    assert blocker and blocker["language"] == "ru" and blocker["paths"] == paths
    assert rows["uz"]["state"] == "READY" and not rows["uz"].get("unverified_detail")
    found = [f for f in outcome.findings if f.get("kind") == "presentation_text_not_equivalent"]
    assert len(found) == 1, found
    finding = found[0]
    assert finding["language"] == "ru" and sorted(finding["paths"]) == paths
    assert finding["outcome"] == "PROCEED"  # a record of why the language is closed, not a decision
    assert finding["verifier_notes"] == ["the Russian narrows the stop rule"]
    # The doctor's served review names each refused sentence on its own row, under its own copy key.
    from app.features.plan_generation.application.candidate_runner import to_generation_outcome

    served = [f for f in to_generation_outcome(outcome, "ru").plan.findings
              if getattr(f, "code", None) == "PRESENTATION_TEXT_NOT_EQUIVALENT"]
    assert sorted(f.claim_path for f in served) == paths, served
    assert all(f.message_key == "finding.PRESENTATION_TEXT_NOT_EQUIVALENT" for f in served)


def test_every_finding_kind_it_emits_has_copy_in_four_languages():
    from app.features.plan_generation.application.review_localization import _TEXT

    copy = _TEXT["PRESENTATION_TEXT_NOT_EQUIVALENT"]
    assert len(copy) == 4 and all(isinstance(t, str) and t.strip() for t in copy)
