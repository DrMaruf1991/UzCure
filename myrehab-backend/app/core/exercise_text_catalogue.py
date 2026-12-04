"""The reviewed four-language text of every canonical exercise.

One file holds the name and the patient instruction of each canonical exercise
in English, Russian, Uzbek Latin and Uzbek Cyrillic, reviewed clause by clause
against the English (v1143). Every other copy of that text is checked against
it: the database (migration v1143 and the deploy integrity gate), the registry
CSV the importer reads, and the Python registries the seeder and the cache
fallback read. A copy that drifts fails a test or the gate instead of reaching
a patient in one language and not another.
"""

from __future__ import annotations

import hashlib
import json
from functools import lru_cache
from pathlib import Path

CATALOGUE_PATH = Path(__file__).resolve().parents[2] / "alembic/data/registry_exercise_text_v1143.json"
CATALOGUE_SHA256 = "408defea78199ac505e6e7aa877cfbc0bf4bc837043fe4eecb91c707fe86951d"
LOCALES = ("en", "ru", "uz-Latn", "uz-Cyrl")


@lru_cache(maxsize=1)
def reviewed_exercise_text() -> dict[str, dict[str, dict[str, str]]]:
    """{exercise_id: {"name": {locale: text}, "instructions": {locale: text}}}."""
    raw = CATALOGUE_PATH.read_bytes()
    if hashlib.sha256(raw).hexdigest() != CATALOGUE_SHA256:
        raise ValueError("Reviewed exercise text catalogue hash mismatch")
    return json.loads(raw)


def reviewed_display_name(exercise_id: str) -> dict[str, str] | None:
    """The stored display_name shape: Uzbek Latin under both `uz` and `uz-Latn`."""
    entry = reviewed_exercise_text().get(exercise_id)
    if entry is None:
        return None
    name = entry["name"]
    return {"en": name["en"], "ru": name["ru"], "uz": name["uz-Latn"], "uz-Latn": name["uz-Latn"], "uz-Cyrl": name["uz-Cyrl"]}
