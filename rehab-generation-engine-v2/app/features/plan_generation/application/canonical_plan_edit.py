"""Bind explicit doctor registry selections from trusted catalogue records.

Whole-plan edits cannot supply provenance or bypass media confirmation. A
separate selection map names the canonical IDs; the server reads the approved
rows and supplies their identities, stored language, evidence and media.
"""
from __future__ import annotations

import re

from app.features.plan_generation.application.candidate_pipeline import bind_media
from app.features.plan_generation.domain import JobNotApprovable
from app.features.plan_generation.domain.approval_refusals import ApprovalRefusal


def bind_doctor_registry_selections(edited, selections, registry, language):
    if not selections:
        return
    meta = edited.setdefault("__meta", {})
    safety = meta.setdefault("safety", {})
    for path, exercise_id in selections.items():
        match = re.fullmatch(r"phases\.(0|[1-9]\d*)\.exercises\.(0|[1-9]\d*)", path)
        if not match or exercise_id not in registry:
            raise JobNotApprovable(
                "Choose an active approved exercise from the internal registry.",
                reason=ApprovalRefusal.REGISTRY_EXERCISE_NOT_AVAILABLE,
                details={"path": str(path)},
            )
        pi, ei = map(int, match.groups())
        try:
            phase = edited["phases"][pi]
            exercise = phase["exercises"][ei]
            phase_number = phase["phase_number"]
        except (KeyError, IndexError, TypeError):
            raise JobNotApprovable(
                "The selected exercise position is no longer present.",
                reason=ApprovalRefusal.SELECTION_POSITION_MISSING,
                details={"path": str(path)},
            ) from None
        if not isinstance(exercise, dict):
            raise JobNotApprovable(
                "The selected exercise position is invalid.",
                reason=ApprovalRefusal.SELECTION_POSITION_INVALID,
                details={"path": str(path)},
            )
        candidate = dict(exercise)
        # Catalogue fields are never taken from the submitted form.
        candidate.update(exercise_id=exercise_id, evidence_source="", evidence_level="", evidence_pmids=[])
        try:
            bound, media, _ = bind_media(
                {"phases": [{"exercises": [candidate]}]},
                {exercise_id: registry[exercise_id]},
                target_language=language,
            )
        except ValueError as exc:
            raise JobNotApprovable(
                str(exc),
                reason=ApprovalRefusal.REGISTRY_SELECTION_UNBINDABLE,
                details={"path": str(path)},
            ) from exc
        exercise = bound["phases"][0]["exercises"][0]
        phase["exercises"][ei] = exercise
        entries = meta.setdefault("exercise_provenance", [])
        entries[:] = [r for r in entries if (r.get("phase_number"), r.get("index")) != (phase_number, ei)]
        entries.append({
            "phase_number": phase_number, "index": ei, "name": exercise["name"],
            "exercise_id": exercise_id, "origin": "registry", "ai_suggested": False,
            "evidence_pmids": [], "evidence_source": exercise.get("evidence_source"),
            "evidence_level": exercise.get("evidence_level"), "selected_by": "doctor",
            "registry_provenance": exercise.get("registry_provenance"),
        })
        meta["exercise_provenance_binding"] = "authoritative_positions_v1"
        bindings = safety.setdefault("media_bindings", [])
        bindings[:] = [r for r in bindings if r.get("claim_path") != path]
        bindings.append({**media[0], "claim_path": path})
        meta.get("confirmed_media", {}).pop(path, None)
