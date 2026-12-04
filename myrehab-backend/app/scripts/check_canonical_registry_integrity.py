"""Fail deployment if canonical identities, translations or approved media mappings drift.

The shipped ID/video manifests are the baseline, not a fixed minimum row count.
Additional doctor-created canonical records are allowed. Missing demonstrations
are checked only for manifest entries; other exercises need not have videos.
Stored text must equal the reviewed four-language catalogue (v1143), whose
translations were reviewed clause by clause against the English; the checks
here then prove every locale is present, complete by the objective signs, and
that Uzbek Latin and Uzbek Cyrillic are one text in two scripts.
"""

from __future__ import annotations

import csv
import hashlib
import json
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from urllib.parse import urlsplit
from urllib.request import Request, urlopen

from sqlalchemy import text

from app.core.config import get_settings
from app.core.registry_media_authority import registry_media_review
from app.core.exercise_locale import incomplete_translations, name_translation_problems
from app.core.exercise_text_catalogue import LOCALES, reviewed_display_name, reviewed_exercise_text
from app.db.database import SessionLocal
from app.models.exercise_library import ExerciseLibrary, _playable_video_url
from app.features.plan_generation.application.registry_naming import validated_registry_name
from app.features.plan_generation.domain.entities import PlanLanguage


def inspect_registry(rows, source_rows, media_rows, base_url, unrecovered_rows=()):
    errors = []
    ids = [r.exercise_id for r in rows]
    expected = [r["ExerciseID"] for r in source_rows]
    media_ids = [r["ExerciseID"] for r in media_rows]
    for name, values in [
        ("database", ids),
        ("exercise_manifest", expected),
        ("video_manifest", media_ids),
    ]:
        if len(set(values)) != len(values):
            errors.append({"kind": "duplicate_identity", "source": name})
    by_id = {r.exercise_id: r for r in rows}
    for eid in expected:
        row = by_id.get(eid)
        if row is None:
            errors.append({"kind": "missing_exercise", "id": eid})
            continue
        if not row.is_active or row.approval_status != "approved":
            errors.append({"kind": "canonical_exercise_not_active_approved", "id": eid})
        for key, lang in [
            ("en", PlanLanguage.EN),
            ("ru", PlanLanguage.RU),
            ("uz-Latn", PlanLanguage.UZ),
            ("uz-Cyrl", PlanLanguage.UZ_CYRILLIC),
        ]:
            if validated_registry_name((row.display_name or {}).get(key), lang) is None:
                errors.append(
                    {"kind": "missing_or_invalid_translation", "id": eid, "language": key}
                )
    if media_rows and (not base_url or urlsplit(base_url).scheme != "https"):
        errors.append({"kind": "missing_https_video_base"})
    for mapping in media_rows:
        eid = mapping["ExerciseID"]
        row = by_id.get(eid)
        if row is None:
            errors.append({"kind": "orphan_video_mapping", "id": eid})
            continue
        expected_url = base_url.rstrip("/") + "/" + mapping["BlobPath"].strip()
        if row.video_url != expected_url or row.video_status not in {"verified", "pending_review"}:
            errors.append({"kind": "video_mapping_mismatch", "id": eid})
    # ASSETS THAT DO NOT EXIST ARE STATED, NEVER PROMISED. An unrecovered
    # demonstration (exercise_video_unrecovered.csv, with its evidence) must not
    # be served as playable, and must not also sit in the manifest of mapped
    # videos: either would put a dead link in front of a doctor or patient.
    mapped_ids = set(media_ids)
    for entry in unrecovered_rows:
        eid = entry["ExerciseID"]
        if eid in mapped_ids:
            errors.append({"kind": "video_both_mapped_and_unrecovered", "id": eid})
        row = by_id.get(eid)
        if row is not None and row.video_status == "verified" and row.video_url:
            errors.append({"kind": "unrecovered_video_marked_playable", "id": eid})
    return {
        "unrecovered_video_assets": len(list(unrecovered_rows)),
        "expected_exercises": len(expected),
        "database_exercises": len(rows),
        "expected_video_mappings": len(media_rows),
        "verified_video_rows": sum(
            bool(registry_media_review(r)) for r in rows
        ),
        "pending_content_review_rows": sum(bool(r.video_url) and not registry_media_review(r) for r in rows),
        "errors": errors,
        "pass": not errors,
        "translation_scope": "reviewed catalogue v1143 (clause-by-clause against English); presence, completeness signs and Uzbek script parity enforced here",
    }


def inspect_media_delivery(targets, opener=urlopen):
    """Check approved assets once, with bounded concurrency and no retries.

    Return identities and status only: signed URLs must never enter build logs.
    This runs at deployment, never in rehabilitation generation.
    """
    def check(target):
        exercise_id, url = target
        try:
            with opener(Request(url, method="HEAD"), timeout=20) as response:
                media_type = response.headers.get("Content-Type", "").split(";")[0]
                length = int(response.headers.get("Content-Length") or 0)
                if response.status == 200 and media_type.startswith("video/") and length > 0:
                    return None
                return {"id": exercise_id, "kind": "unplayable_internal_video", "status": response.status}
        except Exception as exc:
            return {"id": exercise_id, "kind": "unreachable_internal_video", "error": type(exc).__name__}

    started = time.perf_counter()
    with ThreadPoolExecutor(max_workers=8) as executor:
        failures = [item for item in executor.map(check, targets) if item is not None]
    return {"tested": len(targets), "failures": failures, "elapsed_ms": round((time.perf_counter() - started) * 1000, 3)}


def inspect_instruction_integrity(rows, baseline):
    by_id = {row.exercise_id: row for row in rows}
    errors = []
    for exercise_id, languages in baseline.items():
        row = by_id.get(exercise_id)
        saved = getattr(row, "instructions", None) or {}
        for language in languages:
            if not isinstance(saved.get(language), str) or not saved[language].strip():
                errors.append({"kind": "missing_canonical_instruction", "id": exercise_id, "language": language})
    return errors


def inspect_name_integrity(rows, canonical_ids):
    return [
        {"kind": kind, "id": row.exercise_id, "language": language}
        for row in rows
        if row.exercise_id in canonical_ids
        for language, kind in name_translation_problems(getattr(row, "display_name", None))
    ]


def inspect_reviewed_text(rows, catalogue):
    """Every canonical name and instruction must be the reviewed text, in every locale."""
    by_id = {row.exercise_id: row for row in rows}
    errors = []
    for eid, reviewed in catalogue.items():
        row = by_id.get(eid)
        if row is None:
            continue
        names = getattr(row, "display_name", None) or {}
        expected_names = reviewed_display_name(eid)
        for key, expected_text in expected_names.items():
            if names.get(key) != expected_text:
                errors.append({"kind": "name_differs_from_reviewed_catalogue", "id": eid, "language": key})
        instructions = getattr(row, "instructions", None) or {}
        for locale in LOCALES:
            if instructions.get(locale) != reviewed["instructions"][locale]:
                errors.append({"kind": "instruction_differs_from_reviewed_catalogue", "id": eid, "language": locale})
    return errors


def inspect_instruction_completeness(rows):
    return [
        {"kind": kind, "id": row.exercise_id, "language": language}
        for row in rows
        for language, kind in incomplete_translations(getattr(row, "instructions", None))
    ]


# Versioned catalogue identity, not a clinical template. A release must not
# make its integrity check pass by shipping a truncated baseline alongside
# a truncated database. Updating these requires an explicit catalogue release.
# The hashes are of CRLF bytes; .gitattributes pins that for every checkout and archive.
CATALOGUE_BASELINES = {
    "exercise_registry_v5_2461.csv": "ac89f49f8f2a138505a4106d5ee08a17630fd367c17791e27f8c17765c234cb3",
    "exercise_video_manifest.csv": "09942c5767d9f039be79f8d769b1d20dcfe878d2152c0d60202eabc4a4e210a3",
    "exercise_video_unrecovered.csv": "f87c0cfca5d478f4d6507e71fedc50e741a371f72a09946ab09230445e4e85fb",
}


def main():
    root = Path("/app/data/registry-import")
    for filename, expected in CATALOGUE_BASELINES.items():
        if hashlib.sha256((root / filename).read_bytes()).hexdigest() != expected:
            print(
                json.dumps(
                    {"pass": False, "error": "catalogue_baseline_hash_mismatch", "file": filename}
                )
            )
            raise SystemExit(2)
    with (root / "exercise_registry_v5_2461.csv").open(encoding="utf-8-sig", newline="") as f:
        source = list(csv.DictReader(f))
    with (root / "exercise_video_manifest.csv").open(encoding="utf-8-sig", newline="") as f:
        media = list(csv.DictReader(f))
    with (root / "exercise_video_unrecovered.csv").open(encoding="utf-8-sig", newline="") as f:
        unrecovered = list(csv.DictReader(f))
    with SessionLocal() as db:
        db.execute(text("SET TRANSACTION READ ONLY"))
        rows = db.query(ExerciseLibrary).all()
        result = inspect_registry(
            rows, source, media, get_settings().VIDEO_BASE_URL or "", unrecovered_rows=unrecovered
        )
        baseline = json.loads((Path(__file__).resolve().parents[2] / "alembic/data/registry_instructions_v1140.json").read_text(encoding="utf-8"))
        result["errors"].extend(inspect_instruction_integrity(rows, baseline))
        result["errors"].extend(inspect_instruction_completeness(rows))
        result["errors"].extend(inspect_name_integrity(rows, {r["ExerciseID"] for r in source}))
        result["errors"].extend(inspect_reviewed_text(rows, reviewed_exercise_text()))
        result["pass"] = not result["errors"]
        result["source_instruction_exercises"] = len(baseline)
        result["canonical_exercises_without_source_instructions"] = len(source) - len(baseline)
        result["instruction_locale_counts"] = {
            locale: sum(bool((r.instructions or {}).get(locale)) for r in rows)
            for locale in ("en", "ru", "uz-Latn", "uz-Cyrl")
        }
        result["database"] = db.get_bind().url.database
        result["playable_url_values"] = sum(
            bool(registry_media_review(r)) for r in rows
        )
        targets = [
            (r.exercise_id, _playable_video_url(r.video_url, "verified"))
            for r in rows if r.video_status in {"verified", "pending_review"} and r.video_url
        ]
        db.rollback()
    if result["pass"] and "--check-media" in sys.argv:
        result["media_delivery"] = inspect_media_delivery(targets)
        result["pass"] = not result["media_delivery"]["failures"]
    print(json.dumps(result))
    if not result["pass"]:
        raise SystemExit(2)


if __name__ == "__main__":
    main()
