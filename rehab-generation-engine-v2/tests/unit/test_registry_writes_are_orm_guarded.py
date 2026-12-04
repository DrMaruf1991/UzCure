"""RC-031 guard on the guard: every registry identity write goes through the ORM.

The write refusal (app/models/exercise_library.py `after_flush`) sees ORM
writes only. A raw SQL or Core writer of `exercise_library` would bypass it,
so each one that exists is listed here with the columns it writes, none of
which is an identity column (canonical_name, specialty, safety_level,
is_active, approval_status). A new raw writer fails this test until it is
reviewed. Whatever a raw writer does, generation still withholds every
same-specialty conflict at read time (app.core.registry_identity), and the
deploy integrity check reports any conflict outside the reviewed list.

The scan covers whatever tree runs it: the engine alone, or the assembled
backend (host files included).
"""

from __future__ import annotations

import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]

_RAW_WRITE = re.compile(
    r"(?is)(\bupdate\s+exercise_library\b|\binsert\s+into\s+exercise_library\b"
    r"|table\(\s*['\"]exercise_library['\"]|\bupdate\(\s*ExerciseLibrary\b|\binsert\(\s*ExerciseLibrary\b"
    r"|query\(\s*ExerciseLibrary\s*\)[^\n]*\.update\(|bulk_(?:save_objects|insert_mappings|update_mappings))"
)

# file -> what it writes (reviewed 2026-10-09; no identity column in any).
REVIEWED_RAW_WRITERS = {
    "app/services/registry_clinical_metadata.py": "fills NULL clinical metadata columns (aliases, phases, conditions, contraindications, precautions, dosing, equipment, supervision)",
    "app/api/endpoints/plan_save.py": "times_used counter",
    "alembic/versions/v700_catchup_32_tables.py": "schema DDL only (batch_alter_table)",
    "alembic/versions/v711_add_video_status.py": "video_status backfill",
    "alembic/versions/v1139_registry_instructions.py": "instructions",
    "alembic/versions/v1140_instruction_locales.py": "instructions locales",
    "alembic/versions/v1141_complete_instruction_locales.py": "instructions locales",
    "alembic/versions/v1142_repair_truncated_instructions.py": "instructions",
    "alembic/versions/v1143_reviewed_exercise_text.py": "reviewed instruction and display text",
    "alembic/versions/v1226_metric_literal_in_english_text.py": "two English instructions state the metric value their reviewed translations state (no identity column)",
    "alembic/versions/v1227_metric_literal_remaining_rows.py": "the two remaining English instructions state the metric value their reviewed translations state (no identity column)",
    "alembic/versions/v1156_registry_cyrillic_text_without_latin_prose.py": "Uzbek Cyrillic text",
    "alembic/versions/v1157_registry_rows_unapproved_by_default.py": "approval_status server default (DDL only)",
    "alembic/versions/v1158_registry_canonical_names_follow_the_reviewed_source.py": "canonical_name from the reviewed source (its conflict set is the pinned review list)",
    "alembic/versions/v1185_uzbek_latin_follows_v1156.py": "Uzbek Latin text",
    "alembic/versions/v1186_contraindications_none_placeholder_is_not_recorded.py": "contraindications placeholder removal",
    "alembic/versions/v1203_native_media_binding.py": "schema DDL only (adds video_managed_object_id)",
    "alembic/versions/v1216_retire_non_exercise_registry_rows.py": "is_active=false for the 9 owner-retired F-04 identities only; a deactivation removes rows from the offerable set and cannot create an identity conflict",
}


def _raw_writers() -> set[str]:
    found = set()
    for folder in ("app", "alembic"):
        for path in (ROOT / folder).rglob("*.py"):
            if _RAW_WRITE.search(path.read_text(encoding="utf-8", errors="replace")):
                found.add(path.relative_to(ROOT).as_posix())
    return found


def test_every_raw_registry_writer_is_reviewed():
    unreviewed = sorted(_raw_writers() - set(REVIEWED_RAW_WRITERS))
    assert not unreviewed, (
        "raw SQL/Core writes to exercise_library bypass the RC-031 write refusal; write through the ORM "
        f"model or review the columns written: {unreviewed}"
    )


def test_the_detector_sees_each_form_it_names():
    for sample in ('op.execute("UPDATE exercise_library SET x=1")', "INSERT INTO exercise_library (a) VALUES (1)",
                   'sa.table(\n "exercise_library", sa.column("a"))', "db.execute(update(ExerciseLibrary))",
                   "db.query(ExerciseLibrary).filter(x).update({'a': 1})", "db.bulk_insert_mappings(M, rows)"):
        assert _RAW_WRITE.search(sample), sample
