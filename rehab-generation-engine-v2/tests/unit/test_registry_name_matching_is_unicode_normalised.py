"""OM-69: a registry name matches however its letters were typed.

Uzbek Latin writes oʻ/gʻ with U+02BB (a letter); a phrase typed with an ASCII
apostrophe or a typographic quote (punctuation) split that word in two, and a
decomposed Cyrillic letter (и + U+0306) never equalled the stored composed й.
Registry matching had no Unicode normalisation (registry_targeting.registry_name_key),
so the row the phrase names exactly was not offered. Runs the real SqlExerciseRepo.
"""

import asyncio

import pytest

from app.features.plan_generation.infrastructure.exercise_repo import SqlExerciseRepo
from tests.unit.test_registry_target_coverage import registry_db, row  # noqa: F401

UZ_LABEL = "Qzoʻtirgan holda qzgʻildirak"   # stored with U+02BB, as the registry authors it
CYRL_LABEL = "Қзйўл машқи"                     # stored composed (NFC)


def _offered(db, phrase):
    pool = asyncio.run(SqlExerciseRepo(db).pool_for(
        specialties=[], condition_keywords=[], functional_targets=[phrase], limit=40
    ))
    return [r.exercise_id for r in pool]


@pytest.mark.parametrize("phrase", [
    "Qzo'tirgan holda qzg'ildirak",            # ASCII apostrophe
    "Qzo‘tirgan holda qzg‘ildirak",  # left single quotation mark
    "Qzo’tirgan holda qzg’ildirak",  # right single quotation mark
    "Qzo`tirgan holda qzg`ildirak",            # backtick
    UZ_LABEL,
])
def test_an_uzbek_latin_label_matches_every_apostrophe_form(registry_db, phrase):
    registry_db.add_all([
        row("UZ_OWNED", [], display_name={"uz-Latn": UZ_LABEL}),
        row("OTHER", [], name="Independent movement"),
    ])
    registry_db.commit()
    assert _offered(registry_db, phrase) == ["UZ_OWNED"]


def test_a_decomposed_cyrillic_label_matches_its_composed_form(registry_db):
    import unicodedata

    registry_db.add(row("CYRL_OWNED", [], display_name={"uz-Cyrl": CYRL_LABEL}))
    registry_db.commit()
    assert _offered(registry_db, unicodedata.normalize("NFD", CYRL_LABEL)) == ["CYRL_OWNED"]
