"""A doctor's confirmation is about content, and stands only while that content does.

P4 (Codex DB-01..03b, Claude audit 2026-10-06). The doctor resolves a review
question through an edit: a draft exercise confirmed as written
(`__meta.exercise_confirmations`), the programme length confirmed
(`__meta.timeline_confirmation`), the acute activation permitted
(`__meta.acute_review`), the server's disclosure sentences confirmed
(`__meta.disclosure_confirmation`), and, at approval, a disposition on each
finding. Every edit copies the server's `__meta` into the new revision, and the
gates read only a state ("CONFIRMED", an exercise id, "ACTIVATION_PERMITTED"),
so a confirmation outlived any later edit of what it confirmed: a plan changed
to 99 repetitions and 52 weeks was approved on the old confirmations.

THE RULE. Each record carries `subject_fingerprint`: the SHA-256 of the
canonical JSON of exactly the content it reviewed (its subject, below), taken
from the revision the edit stores. A gate counts a record only while that
fingerprint equals the fingerprint of the same subject in the plan it is
asked about; a record without one counts for nothing (fail closed). An edit
that changes a record's subject removes the record and appends a server entry
to `__meta.review_invalidations` (what, where, which revision, by whom), so the
item is awaiting again and the screen can say why. A record whose subject the
edit did not touch is kept: no needless re-work.

THE SUBJECTS. Schema structure only, no clinical vocabulary or threshold:
- a draft exercise: the exercise's clinical fields at its path
  (media_binding.exercise_fingerprint: its media fields have their own
  confirmation, `confirmed_media`);
- the programme length: total weeks and days and each phase's span;
- the acute activation permission: the whole plan the patient would receive
  (every top-level key except the server's records and read projections). The
  permission is that THIS plan may be activated despite the acute concern; no
  rule here decides which change to it is "material", because that would be a
  clinical judgement in code;
- the disclosures: the content at each confirmed claim path;
- a verification finding: the content at its `claim_path`. Its id is what a
  disposition names, so when that content changes the finding is re-identified
  (old id + new fingerprint) and a disposition made on the old content names an
  id that is no longer in the plan.
"""

from __future__ import annotations

import hashlib
import json
from copy import deepcopy
from datetime import datetime, timezone
from typing import Any, Iterable, Mapping

from app.features.plan_generation.application.claim_provenance_projection import (
    _MISSING,
    clinical_claim_value,
)
from app.features.plan_generation.application.media_binding import (
    _MEDIA_FIELDS,
    exercise_at,
    exercise_fingerprint,
)
from app.features.plan_generation.domain.findings import (
    FINDING_DISPOSITION,
    REVIEW_INVALIDATIONS,
    finding_id,
    safety_alert_ids,
)

SUBJECT_FINGERPRINT = "subject_fingerprint"

EXERCISE_CONFIRMATION = "exercise_confirmation"
TIMELINE_CONFIRMATION = "timeline_confirmation"
ACUTE_REVIEW = "acute_review"
DISCLOSURE_CONFIRMATION = "disclosure_confirmation"

# Why a record stopped counting: its subject changed, or it carries no binding
# (a record written before records were bound to their content).
SUBJECT_CHANGED = "SUBJECT_CHANGED"
UNBOUND_RECORD = "UNBOUND_RECORD"

# Top-level keys that are not the plan the patient receives: the server's own
# records (`__meta`, verification findings, case facts, claim provenance) and
# the read projections the doctor's screen is sent.
_NOT_PLAN_CONTENT = frozenset({"__meta", "findings", "case_facts", "claim_provenance", "start_date_default"})


def content_fingerprint(value: Any) -> str:
    """SHA-256 of the canonical JSON of `value` (sorted keys, no whitespace)."""
    if value is _MISSING:
        value = {"__absent__": True}
    canonical = json.dumps(value, sort_keys=True, ensure_ascii=False, separators=(",", ":"), default=str)
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def _exercise_content(exercise: Any) -> Any:
    if not isinstance(exercise, dict):
        return exercise
    try:
        return exercise_fingerprint(exercise)
    except Exception:  # a row the exercise model refuses is still content
        return content_fingerprint({k: v for k, v in exercise.items() if k not in _MEDIA_FIELDS})


def exercise_subject(result: Mapping[str, Any] | None, path: str) -> str | None:
    """The fingerprint of the draft exercise at `path`, or None when none is there."""
    exercise = exercise_at(dict(result or {}), path) if isinstance(result, Mapping) else None
    return _exercise_content(exercise) if exercise is not None else None


def timeline_subject(result: Mapping[str, Any] | None) -> str:
    """The programme length: total weeks and days and each phase's span."""
    body = result if isinstance(result, Mapping) else {}
    metadata = body.get("plan_metadata") if isinstance(body.get("plan_metadata"), Mapping) else {}
    return content_fingerprint(
        {
            "total_duration_weeks": metadata.get("total_duration_weeks"),
            "total_duration_days": metadata.get("total_duration_days"),
            "phases": [
                [phase.get("duration"), phase.get("duration_days")]
                for phase in body.get("phases") or []
                if isinstance(phase, Mapping)
            ],
        }
    )


def plan_subject(result: Mapping[str, Any] | None) -> str:
    """The whole plan the patient would receive, as the acute permission saw it."""
    body = result if isinstance(result, Mapping) else {}
    content = {key: value for key, value in body.items() if key not in _NOT_PLAN_CONTENT}
    if "phases" in content:
        content["phases"] = [_phase_content(phase) for phase in content.get("phases") or []]
    if "safety_alerts" in content:
        # Without the id the read annotates (a display projection of the words).
        content["safety_alerts"] = clinical_claim_value(body, "safety_alerts")
    return content_fingerprint(content)


def paths_subject(result: Mapping[str, Any] | None, paths: Iterable[str]) -> str:
    """The content at each of `paths`."""
    body = result if isinstance(result, Mapping) else {}
    return content_fingerprint({str(path): subject_at(body, str(path)) for path in sorted(set(map(str, paths)))})


def _phase_content(phase: Any) -> Any:
    if not isinstance(phase, Mapping):
        return phase
    return {**phase, "exercises": [_exercise_content(e) for e in phase.get("exercises") or []]}


def subject_at(result: Mapping[str, Any] | None, path: str) -> Any:
    """The content at `path` as a subject: an exercise, or anything holding
    exercises, by the exercise's clinical fields, so the read projections the
    review screen echoes back (`dose_applicability`, media display state) are
    never mistaken for a change of the content a decision was about."""
    body = result if isinstance(result, Mapping) else {}
    value = clinical_claim_value(body, path)
    if value is _MISSING:
        return {"__absent__": True}
    parts = path.split(".")
    if parts[0] != "phases":
        return value
    if len(parts) == 1 and isinstance(value, list):
        return [_phase_content(phase) for phase in value]
    if len(parts) == 2:
        return _phase_content(value)
    if len(parts) == 3 and parts[2] == "exercises" and isinstance(value, list):
        return [_exercise_content(e) for e in value]
    if len(parts) == 4 and parts[2] == "exercises":
        return _exercise_content(value)
    if len(parts) == 5 and parts[2] == "exercises":
        exercise = clinical_claim_value(body, ".".join(parts[:4]))
        if isinstance(exercise, dict):
            try:
                from app.features.plan_generation.domain.entities import Exercise

                return Exercise.model_validate(exercise).model_dump().get(parts[4], {"__absent__": True})
            except Exception:
                return value
    return value


def is_bound(record: Any, fingerprint: str | None) -> bool:
    """True when `record` names exactly this content."""
    return (
        isinstance(record, Mapping)
        and fingerprint is not None
        and bool(record.get(SUBJECT_FINGERPRINT))
        and record.get(SUBJECT_FINGERPRINT) == fingerprint
    )


def disclosure_confirmation_bound(result: Mapping[str, Any] | None, record: Any) -> bool:
    paths = record.get("claim_paths") if isinstance(record, Mapping) else None
    return isinstance(paths, list) and is_bound(record, paths_subject(result, paths))


# ── the edit ────────────────────────────────────────────────────────────────


def _entry(
    kind: str, *, revision: int, doctor_id: int, at: str, record: Any = None, reason: str | None = None, **fields: Any
) -> dict:
    if reason is None:
        bound = isinstance(record, Mapping) and record.get(SUBJECT_FINGERPRINT)
        reason = SUBJECT_CHANGED if bound else UNBOUND_RECORD
    entry = {
        "kind": kind,
        "reason": reason,
        "revision": revision,
        "doctor_id": doctor_id,
        "at": at,
        **fields,
    }
    if isinstance(record, Mapping):
        entry["confirmed_revision"] = record.get("revision")
        entry["previous"] = {k: deepcopy(v) for k, v in record.items() if k != SUBJECT_FINGERPRINT}
    return entry


def rebind_reviews(
    reviewed: Mapping[str, Any],
    edited: dict[str, Any],
    *,
    revision: int,
    doctor_id: int,
    fresh: Mapping[str, Any],
) -> list[dict]:
    """Bind this edit's new records to the content stored; retire records whose content changed.

    `edited` is the revision about to be stored, complete. `fresh` names the
    records this edit itself wrote ({"timeline": bool, "acute": bool,
    "disclosure": bool, "exercises": set of paths, "replaced_exercises": {path:
    the confirmation a new one replaced}}); they are stamped with the
    fingerprint of their subject in `edited`. Every other record must still
    match its subject or it is removed and an invalidation entry is appended
    to `__meta.review_invalidations`. Returns the entries this edit added.
    """
    meta = edited.get("__meta")
    if not isinstance(meta, dict):
        meta = {}
    # The records as the reviewed revision held them: a record this edit
    # replaced with the doctor's new decision is still retired by name when
    # its own content changed, so the audit keeps the decision it replaced.
    reviewed_meta = reviewed.get("__meta") if isinstance(reviewed.get("__meta"), Mapping) else {}
    at = datetime.now(timezone.utc).isoformat()
    added: list[dict] = []

    def settle(key: str, kind: str, fingerprint: str | None, new: bool, **fields: Any) -> None:
        record = meta.get(key)
        if not isinstance(record, dict):
            return
        if new:
            prior = reviewed_meta.get(key)
            if isinstance(prior, Mapping) and not is_bound(prior, fingerprint):
                added.append(_entry(kind, revision=revision, doctor_id=doctor_id, at=at, record=prior, **fields))
            record[SUBJECT_FINGERPRINT] = fingerprint
        elif not is_bound(record, fingerprint):
            meta.pop(key)
            added.append(_entry(kind, revision=revision, doctor_id=doctor_id, at=at, record=record, **fields))

    settle("timeline_confirmation", TIMELINE_CONFIRMATION, timeline_subject(edited), bool(fresh.get("timeline")),
           path=str((meta.get("timeline_confirmation") or {}).get("claim_path") or "") or None)
    settle("acute_review", ACUTE_REVIEW, plan_subject(edited), bool(fresh.get("acute")))
    disclosure = meta.get("disclosure_confirmation")
    disclosure_paths = disclosure.get("claim_paths") if isinstance(disclosure, dict) else None
    settle("disclosure_confirmation", DISCLOSURE_CONFIRMATION,
           paths_subject(edited, disclosure_paths) if isinstance(disclosure_paths, list) else None,
           bool(fresh.get("disclosure")))

    confirmations = meta.get("exercise_confirmations")
    if isinstance(confirmations, dict):
        new_paths = set(fresh.get("exercises") or ())
        replaced = fresh.get("replaced_exercises") or {}
        for path in list(confirmations):
            record = confirmations[path]
            fingerprint = exercise_subject(edited, path)
            if path in new_paths and isinstance(record, dict) and fingerprint is not None:
                prior = replaced.get(path)
                if isinstance(prior, Mapping) and not is_bound(prior, fingerprint):
                    added.append(_entry(EXERCISE_CONFIRMATION, revision=revision, doctor_id=doctor_id, at=at,
                                        record=prior, path=path))
                record[SUBJECT_FINGERPRINT] = fingerprint
            elif not is_bound(record, fingerprint):
                confirmations.pop(path)
                added.append(_entry(EXERCISE_CONFIRMATION, revision=revision, doctor_id=doctor_id, at=at,
                                    record=record, path=path))

    added.extend(_rebind_findings(reviewed, edited, revision=revision, doctor_id=doctor_id, at=at))

    if added:
        meta[REVIEW_INVALIDATIONS] = [*(meta.get(REVIEW_INVALIDATIONS) or []), *added]
        edited["__meta"] = meta
    return added


def _rebind_findings(reviewed: Mapping[str, Any], edited: dict[str, Any], *, revision: int, doctor_id: int, at: str) -> list[dict]:
    """Re-identify every finding whose subject this edit changed.

    A verification finding (`findings[]`, server-owned, carried into every
    revision) is about the content at its `claim_path`: when that content
    changes, it gets a new id derived from the old one and the new content, so
    no disposition made on the old content names it. A safety alert's id is
    its own words, so a reworded alert already has a new id; its old id is
    recorded so a disposition naming it is refused by name.
    """
    added: list[dict] = []
    for row in edited.get("findings") or []:
        if not isinstance(row, dict) or not row.get("finding_id") or not row.get("claim_path"):
            continue
        path = str(row["claim_path"])
        before, after = subject_at(reviewed, path), subject_at(edited, path)
        if content_fingerprint(before) == content_fingerprint(after):
            continue
        old = str(row["finding_id"])
        row["finding_id"] = finding_id(old, content_fingerprint(after))
        added.append(_entry(FINDING_DISPOSITION, revision=revision, doctor_id=doctor_id, at=at,
                            reason=SUBJECT_CHANGED, path=path, previous_finding_id=old, finding_id=row["finding_id"]))
    kept = {fid for fid in safety_alert_ids(edited.get("safety_alerts")) if fid}
    for index, fid in enumerate(safety_alert_ids(reviewed.get("safety_alerts"))):
        if fid and fid not in kept:
            added.append(_entry(FINDING_DISPOSITION, revision=revision, doctor_id=doctor_id, at=at,
                                reason=SUBJECT_CHANGED, path=f"safety_alerts.{index}", previous_finding_id=fid, finding_id=None))
    return added
