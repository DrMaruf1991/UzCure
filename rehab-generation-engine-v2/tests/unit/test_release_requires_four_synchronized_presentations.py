"""AUDITOR R20: an English-only plan whose other three presentations are
MISSING was approvable (approval_blockers checked only the requested language).
Release requires all four presentations, each materializing against the
master's own revision; the doctor's review gate is unchanged."""
from copy import deepcopy

import pytest

from app.features.plan_generation.application.approval_readiness import approval_blockers
from app.features.plan_generation.application.plan_presentations import (
    LANGUAGES, _authored_texts, content_revision, empty_presentations, make_master,
)

SCRIPT = {"ru": "Текст", "uz": "Matn", "uz-cyrl": "Матн"}
SUFFIX = {"ru": "абвгдежзиклмнопрстуфх", "uz": "abcdefghijklmnoprstuv", "uz-cyrl": "абвгдежзиклмнопрстуфх"}


def result_with(ready, requested="en"):
    from tests.features.plan_generation.api.review_route_harness import plan
    import re
    result = plan()
    body = {k: deepcopy(v) for k, v in result.items() if k != "__meta"}
    body["output_language"] = "en"
    master = make_master(body)
    views = empty_presentations(master, requested)
    for language in ready:
        texts = {path: " ".join([SCRIPT[language], *re.findall(r"\d+(?:[.,]\d+)?", text), SUFFIX[language][i]])
                 for i, (path, text) in enumerate(_authored_texts(master).items())}
        views["presentations"][language].update(state="READY", text_by_path=texts,
                                                revision=content_revision([master["revision"], language, texts]))
    result["__meta"]["artifact"] = {"clinical_master": master, "plan_presentations": views}
    return result


def reasons(result):
    return [b.reason for b in approval_blockers(status="succeeded", result=result, episode_status="open",
                                                current_revision=0, expected_edit_count=0)]


def test_an_english_only_plan_is_not_released():
    result = result_with(ready=())
    assert "PRESENTATION_NOT_READY" in reasons(result)


def test_an_unversioned_unapproved_plan_cannot_bypass_release_gate():
    from tests.features.plan_generation.api.review_route_harness import plan
    assert "PRESENTATION_NOT_READY" in reasons(plan())


@pytest.mark.parametrize("missing", ["ru", "uz", "uz-cyrl"])
def test_any_one_missing_language_blocks_release(missing):
    result = result_with(ready=[lang for lang in LANGUAGES[1:] if lang != missing], requested="ru" if missing != "ru" else "uz")
    blockers = approval_blockers(status="succeeded", result=result, episode_status="open",
                                 current_revision=0, expected_edit_count=0)
    found = [b for b in blockers if b.reason == "PRESENTATION_NOT_READY"]
    assert found and found[0].details == {"language": missing, "state": "MISSING"}


def test_four_synchronized_presentations_do_not_block():
    assert "PRESENTATION_NOT_READY" not in reasons(result_with(ready=LANGUAGES[1:]))


def test_the_requested_view_state_still_reads_the_requested_language_only():
    from app.features.plan_generation.application.presentation_authority import project_presentation
    _, info = project_presentation(result_with(ready=["ru"], requested="ru"), "ru")
    assert info["requested_state"] == "READY"


def _blocker_for(result):
    blockers = approval_blockers(status="succeeded", result=result, episode_status="open",
                                 current_revision=0, expected_edit_count=0)
    return [b.details for b in blockers if b.reason == "PRESENTATION_NOT_READY"]


@pytest.mark.parametrize("language", ["ru", "uz", "uz-cyrl"])
def test_an_unverified_language_blocks_release(language):
    """Owner 2026-10-09: missing OR unverified presentations block approval."""
    result = result_with(ready=LANGUAGES[1:])
    result["__meta"]["artifact"]["plan_presentations"]["presentations"][language]["state"] = "UNVERIFIED"
    assert _blocker_for(result) == [{"language": language, "state": "UNVERIFIED"}]


def test_an_uzbek_latin_presentation_written_in_cyrillic_blocks_release():
    """A uz-Latn reader must not receive Cyrillic prose. The gate refuses it as
    INVALID; this is the refusal candidate04's stale fixture tripped, kept."""
    result = result_with(ready=LANGUAGES[1:])
    row = result["__meta"]["artifact"]["plan_presentations"]["presentations"]["uz"]
    row["text_by_path"] = {path: "Матн " + text.split(" ", 1)[-1] for path, text in row["text_by_path"].items()}
    master = result["__meta"]["artifact"]["clinical_master"]
    row["revision"] = content_revision([master["revision"], "uz", row["text_by_path"]])
    assert _blocker_for(result) == [{"language": "uz", "state": "INVALID"}]
