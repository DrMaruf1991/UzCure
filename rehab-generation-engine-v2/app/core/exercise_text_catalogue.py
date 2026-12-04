"""The reviewed four-language text of every canonical exercise.

One file holds the name and the patient instruction of each canonical exercise
in English, Russian, Uzbek Latin and Uzbek Cyrillic, reviewed clause by clause
against the English (v1143). Every other copy of that text is checked against
it: the database (migration v1143 and the deploy integrity gate), the registry
CSV the importer reads, and the Python registries the seeder and the cache
fallback read. A copy that drifts fails a test or the gate instead of reaching
a patient in one language and not another.

THE REVIEWED TEXT IS v1143 PLUS EVERY LATER TEXT MIGRATION (v2, 2026-10-06). v1156
and v1185 correct registry text in the database; this module returned only the v1143
file, so the deploy integrity gate refused the corrected rows
(`instruction_differs_from_reviewed_catalogue`, 22 in the staging rehearsal of
04479cb) and `provision_canonical_registry`, which runs after the migrations, would
write the uncorrected v1143 text into a rebuilt database. Each later correction file
holds [shipped, reviewed] per locale, is pinned by its own migration's hash, and is
applied here in revision order, over the shipped text only, as the migration does.
"""

from __future__ import annotations

import hashlib
import json
from functools import lru_cache
from pathlib import Path

CATALOGUE_PATH = Path(__file__).resolve().parents[2] / "alembic/data/registry_exercise_text_v1143.json"
CATALOGUE_SHA256 = "408defea78199ac505e6e7aa877cfbc0bf4bc837043fe4eecb91c707fe86951d"
LOCALES = ("en", "ru", "uz-Latn", "uz-Cyrl")

# THE ONE ENUMERATION OF THE TEXT MIGRATIONS AFTER v1143, in revision order:
# (alembic revision, its data file, the sha256 the migration pins). Every reader derives from it:
# this module composes the reviewed text from the files; the host test the assembly patches
# (host-integration/reviewed-text-chain-host-tests.patch) runs the revisions on a v1142 database
# and expects the integrity gate to pass; tests/unit/test_later_text_migrations_are_one_enumeration.py
# proves each revision exists, pins the listed file and corrects exactly the rows the file names.
# Candidate 45 (5eacfff2, 2026-10-18 04:37 UTC) failed its host gate because that patch carried its
# own copy of this list (v1156, v1185) while this module already composed v1226/v1227: two copies of
# one fact, one of them stale.
LATER_CORRECTIONS: tuple[tuple[str, str, str], ...] = (
    ("v1156_registry_cyrillic_text_without_latin_prose", "registry_exercise_text_v1156_rg11.json",
     "b09d930f3d99ab9d6001c77c716779912bfab9461617b3363593c02f24eef097"),
    ("v1185_uzbek_latin_follows_v1156", "registry_exercise_text_v1185_uz_latn.json",
     "cbf098f6b0caed56f7db8b12b7402bf267f2415193f5114b49e858449a3cfa16"),
    # v1226/v1227 (2026-10-17): the English instruction states the metric literal its reviewed
    # translations state ({"before", "after", "locales"} rows; the English only). Without them
    # the deploy integrity gate refused the migrated registry: instruction_differs_from_reviewed_
    # catalogue on the four rows (staging switch to 762eccf9, 2026-10-18 01:46 UTC).
    ("v1226_metric_literal_in_english_text", "registry_exercise_text_v1226_metric.json",
     "b97707ceaecd226d8a2ec7a47f40a4d3f0752e5157276afe1a43d2636013f640"),
    ("v1227_metric_literal_remaining_rows", "registry_exercise_text_v1227_metric.json",
     "3d6be904dd2a20efbbcb457a749ba039aa0f7f12fec4aaf569e277aab4d9446e"),
)
_FIELD = {"name": "name", "instructions": "instructions"}


@lru_cache(maxsize=1)
def reviewed_exercise_text() -> dict[str, dict[str, dict[str, str]]]:
    """{exercise_id: {"name": {locale: text}, "instructions": {locale: text}}}, after every text migration."""
    raw = CATALOGUE_PATH.read_bytes()
    if hashlib.sha256(raw).hexdigest() != CATALOGUE_SHA256:
        raise ValueError("Reviewed exercise text catalogue hash mismatch")
    catalogue = json.loads(raw)
    for _revision, filename, sha256 in LATER_CORRECTIONS:
        data = (CATALOGUE_PATH.parent / filename).read_bytes()
        if hashlib.sha256(data).hexdigest() != sha256:
            raise ValueError(f"{filename} hash mismatch")
        for exercise_id, fields in json.loads(data).items():
            if "before" in fields and "after" in fields:
                # a metric-literal row: the English instruction only, exact v1143 wording replaced
                stored = catalogue[exercise_id]["instructions"]
                if stored.get("en") == fields["before"]:
                    stored["en"] = fields["after"]
                continue
            for field, locales in fields.items():
                stored = catalogue[exercise_id][_FIELD[field]]
                for locale, (shipped, reviewed) in locales.items():
                    if locale in LOCALES and stored.get(locale) == shipped:
                        stored[locale] = reviewed
    return catalogue


def later_text_revisions() -> tuple[str, ...]:
    """The alembic revisions whose text this module composes over v1143, in order."""
    return tuple(revision for revision, _filename, _sha256 in LATER_CORRECTIONS)


@lru_cache(maxsize=1)
def english_corrections() -> dict[str, dict[str, str]]:
    """{exercise_id: {"before": the shipped (v1141/v1142/v1143) English instruction, "after": the
    reviewed English}} for every row a later text migration corrects IN ENGLISH (v1226/v1227: the
    metric literal the reviewed translations state). The v1143 review changed translations only;
    an English correction is recorded here with its exact shipped wording, so every copy and test
    tells a recorded correction from drift instead of asserting that English never changes."""
    rows: dict[str, dict[str, str]] = {}
    for _revision, filename, sha256 in LATER_CORRECTIONS:
        data = (CATALOGUE_PATH.parent / filename).read_bytes()
        if hashlib.sha256(data).hexdigest() != sha256:
            raise ValueError(f"{filename} hash mismatch")
        for exercise_id, fields in json.loads(data).items():
            if "before" in fields and "after" in fields:
                first = rows.get(exercise_id, {}).get("before", fields["before"])
                rows[exercise_id] = {"before": first, "after": fields["after"]}
    return rows


def reviewed_display_name(exercise_id: str) -> dict[str, str] | None:
    """The stored display_name shape: Uzbek Latin under both `uz` and `uz-Latn`."""
    entry = reviewed_exercise_text().get(exercise_id)
    if entry is None:
        return None
    name = entry["name"]
    return {"en": name["en"], "ru": name["ru"], "uz": name["uz-Latn"], "uz-Latn": name["uz-Latn"], "uz-Cyrl": name["uz-Cyrl"]}
