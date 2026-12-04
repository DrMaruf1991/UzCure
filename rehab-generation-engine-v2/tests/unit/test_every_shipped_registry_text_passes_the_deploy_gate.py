"""Every registry name and instruction this repository ships passes the deploy's registry integrity checks.

2026-10-06, staging deploy of v2 81a54e6: the candidate image's check_canonical_registry_integrity
refused the live registry, 24 `uzbek_scripts_diverge` (all "meʼyor": the strict reader made ъ silent
after a vowel). Nothing in this suite ran those checks over the registry text the migrations write,
so the deploy was the first reader. This test applies the shipped catalogue (v1143) and every later
text migration in order, stores names the way the database holds them (`uz` mirrors `uz-Latn`), and
runs the gate's own per-row checks (exercise_locale.name_translation_problems and
incomplete_translations) over all of it.
"""
from __future__ import annotations

import json
from pathlib import Path

from app.core.exercise_locale import incomplete_translations, name_translation_problems

DATA = Path(__file__).resolve().parents[2] / "alembic" / "data"
# Text migrations after the v1143 catalogue, in revision order: {exercise_id: {field: {locale: [shipped, reviewed]}}}.
LATER_TEXT = ("registry_exercise_text_v1156_rg11.json", "registry_exercise_text_v1185_uz_latn.json")


def _shipped_registry() -> dict[str, dict]:
    rows = json.loads((DATA / "registry_exercise_text_v1143.json").read_text(encoding="utf-8"))
    for name in LATER_TEXT:
        path = DATA / name
        if not path.exists():
            continue
        for exercise_id, fields in json.loads(path.read_text(encoding="utf-8")).items():
            for field, locales in fields.items():
                stored = rows[exercise_id]["name" if field == "name" else "instructions"]
                for locale, (shipped, reviewed) in locales.items():
                    if stored.get(locale) == shipped:
                        stored[locale] = reviewed
    return rows


def test_the_deploy_gate_finds_nothing_in_the_registry_text_we_ship():
    problems = []
    for exercise_id, row in _shipped_registry().items():
        names = dict(row["name"])
        names.setdefault("uz", names.get("uz-Latn"))
        for language, kind in [*name_translation_problems(names), *incomplete_translations(dict(row["instructions"]))]:
            problems.append((exercise_id, language, kind))
    assert problems == [], f"{len(problems)} registry texts the deploy gate refuses: {problems[:10]}"
