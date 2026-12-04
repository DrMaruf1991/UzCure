"""Root NEW-3 / LOC-1: one canonical locale identifier per language, at every boundary.

STAGING (2026-10-11, E-26/E-29): `GET /api/plans/jobs/{id}?presentation_language=uz-Cyrl`
and `=uz-Latn` answered 422 while `uz`, `uz-cyrl`, `ru` answered 200; submit accepted
the aliases; the registry stores instructions under `uz-Latn`/`uz-Cyrl`; the plan JSON
says `uz`/`uz-cyrl`. Each layer kept its own map.

Invariant: the canonical identifiers are PlanLanguage's values - en, ru, uz, uz-cyrl.
Every inbound boundary (read query, edit body, submit body, registry content keys)
folds the aliases through PlanLanguage and every outbound field carries the
canonical value; an unknown tag is refused everywhere alike.
"""

from __future__ import annotations

import ast
import glob
import json
import typing
from pathlib import Path

import pytest
from pydantic import ValidationError

from app.core.exercise_locale import exercise_locale
from app.features.plan_generation.api.schemas import EditRequestDTO, GeneratePlanRequestDTO
from app.features.plan_generation.application.plan_presentations import LANGUAGES
from app.features.plan_generation.domain.entities import PlanLanguage
from tests.features.plan_generation.api import review_route_harness as harness
from tests.features.plan_generation.contract.synthetic_presentations import current_presentations

CANONICAL = ("en", "ru", "uz", "uz-cyrl")
SPELLINGS = {"uz": "uz", "uz-Latn": "uz", "uz-latn": "uz", "uz-Cyrl": "uz-cyrl", "uz-cyrl": "uz-cyrl",
             "ru": "ru", "en": "en"}
UNKNOWN = ("uz-Arab", "xx", "")
ROOT = Path(__file__).resolve().parents[4]
CASE = ("Adult six weeks after right total knee replacement, walking indoors with a frame, "
        "knee flexion limited to ninety degrees, mild swelling after activity, no wound concerns reported.")


def test_the_canonical_set_is_the_one_every_layer_emits():
    assert tuple(language.value for language in PlanLanguage) == CANONICAL == LANGUAGES


@pytest.fixture
def api(monkeypatch):
    return harness.build(monkeypatch)


@pytest.mark.parametrize("spelling", sorted(SPELLINGS))
def test_the_read_route_accepts_every_spelling_and_serves_the_canonical_key(api, spelling):
    client, factory = api
    job_id = f"locale-{spelling}"
    harness.add_job(factory, job_id=job_id, result=current_presentations(harness.plan(), "en"))
    read = client.get(f"/api/plans/jobs/{job_id}", params={"presentation_language": spelling})
    assert read.status_code == 200, read.text
    presentation = read.json()["result"]["__meta"]["presentation"]
    assert presentation["displayed_language"] == SPELLINGS[spelling]
    assert presentation["requested_view_language"] == SPELLINGS[spelling]
    assert set(presentation["locale_states"]) == set(CANONICAL)


@pytest.mark.parametrize("spelling", UNKNOWN[:2])
def test_the_read_route_refuses_a_tag_no_language_answers_to(api, spelling):
    client, factory = api
    harness.add_job(factory, job_id="locale-unknown", result=current_presentations(harness.plan(), "en"))
    assert client.get("/api/plans/jobs/locale-unknown", params={"presentation_language": spelling}).status_code == 422


@pytest.mark.parametrize("spelling", sorted(SPELLINGS))
def test_the_edit_and_submit_bodies_accept_the_same_spellings(spelling):
    edit = EditRequestDTO(edited_result={}, edited_language=spelling, expected_edit_count=0)
    assert edit.edited_language == SPELLINGS[spelling]
    submit = GeneratePlanRequestDTO.model_validate(
        {"case_history_text": CASE, "output_language": spelling})
    assert PlanLanguage.canonical(submit.output_language) == SPELLINGS[spelling]


@pytest.mark.parametrize("spelling", UNKNOWN)
def test_the_edit_and_submit_bodies_refuse_the_same_unknown_tags(spelling):
    with pytest.raises(ValidationError):
        EditRequestDTO(edited_result={}, edited_language=spelling, expected_edit_count=0)
    if spelling:
        with pytest.raises(ValidationError) as refused:
            GeneratePlanRequestDTO.model_validate({"case_history_text": CASE, "output_language": spelling})
        assert [error["loc"] for error in refused.value.errors()] == [("output_language",)]
    with pytest.raises(ValueError):
        PlanLanguage.canonical(spelling)


@pytest.mark.parametrize("spelling", sorted(SPELLINGS))
def test_the_registry_content_key_is_read_through_the_same_map(spelling):
    assert exercise_locale(spelling) == PlanLanguage(SPELLINGS[spelling]).storage_key


def test_every_stored_registry_key_names_exactly_one_canonical_language():
    """The reviewed instruction content (exercise_library.instructions, imported from
    data/registry-import/instruction-content) is keyed en/ru/uz-Latn/uz-Cyrl: each key
    folds to one canonical language and the storage map covers exactly those keys."""
    keys = set()
    for path in glob.glob(str(ROOT / "data" / "registry-import" / "instruction-content" / "*.json")):
        for record in json.loads(Path(path).read_text(encoding="utf-8")).get("records") or []:
            keys.update((record.get("instructions") or {}).keys())
    assert keys, "no registry instruction content found"
    assert {PlanLanguage.canonical(key) for key in keys} == set(CANONICAL)
    assert keys == {language.storage_key for language in PlanLanguage}


# ── invariant guards: the class cannot come back silently ─────────────────────
_LANGUAGE_IDS = {"en", "ru", "uz", "uz-cyrl", "uz-latn", "uz_cyrl", "uz_latn", "uz-latin", "uz-cyrillic"}
# PlanLanguage owns the plan-content maps (storage_key). language_utils is the
# separate UI-locale concept (en/ru/uz, uz-cyrl folds to uz), documented there.
_THE_MAPS = {"app/features/plan_generation/domain/entities.py", "app/core/language_utils.py"}


def test_no_other_layer_keeps_its_own_language_map():
    """Staging NEW-3 came from four hand-written maps (read query Literal, exercise_locale,
    review_localization, sources.py) that disagreed. A dict literal mapping language
    identifiers to language identifiers anywhere else in app/ is a fifth copy."""
    found = []
    for path in sorted((ROOT / "app").rglob("*.py")):
        relative = path.relative_to(ROOT).as_posix()
        if relative in _THE_MAPS:
            continue
        for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
            if not isinstance(node, ast.Dict) or not node.keys:
                continue
            keys = [k.value.lower() for k in node.keys if isinstance(k, ast.Constant) and isinstance(k.value, str)]
            values = [v.value.lower() for v in node.values if isinstance(v, ast.Constant) and isinstance(v.value, str)]
            if (len(keys) == len(node.keys) and len(values) == len(node.values)
                    and sum(key in _LANGUAGE_IDS for key in keys) >= 2 and all(v in _LANGUAGE_IDS for v in values)):
                found.append(f"{relative}:{node.lineno}")
    assert found == [], f"derive these from PlanLanguage (canonical/storage_key/wire_key): {found}"


def test_every_outbound_language_field_names_the_canonical_set():
    from app.features.plan_generation.api.review_schemas import PresentationDetails
    from app.features.plan_generation.api.schemas import ApproveActivateResponse

    for model, field in ((PresentationDetails, "language"), (ApproveActivateResponse, "output_language"),
                         (EditRequestDTO, "edited_language")):
        assert _literal_values(model.model_fields[field].annotation) == set(CANONICAL), (model.__name__, field)


def _literal_values(annotation) -> set:
    if typing.get_origin(annotation) is typing.Literal:
        return set(typing.get_args(annotation))
    return set().union(*(_literal_values(arg) for arg in typing.get_args(annotation)))


def test_the_wire_keys_are_derived_from_the_one_map():
    from app.features.plan_generation.application.llm_functions import PRESENTATION_TEXT_KEYS
    from app.features.plan_generation.application.presentation_propagation import WIRE_KEY

    assert WIRE_KEY == {language.value: language.wire_key for language in PlanLanguage}
    assert PRESENTATION_TEXT_KEYS == {k: v for k, v in WIRE_KEY.items() if k != "en"}
