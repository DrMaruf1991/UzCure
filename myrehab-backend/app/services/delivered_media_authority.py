"""Current media authority for delivered website projections; never mutate stored plans."""

from __future__ import annotations

import json
from urllib.parse import urlsplit

from app.core.registry_media_authority import registry_media_review
from app.models.exercise_library import ExerciseLibrary, _playable_video_url
from app.models.plan_exercise import PlanExercise
from app.models.plan_generation_job import PlanGenerationJob
from app.models.rehab_plan import RehabPlan


def patient_video(plan_exercise, library_row=None, *, without_video=False, doctor_confirmed=False):
    if without_video or plan_exercise is None:
        return None
    url = getattr(plan_exercise, "video_url", None)
    if not url:
        return None
    if (getattr(plan_exercise, "video_source", "") or "").lower() == "doctor_added":
        return url if doctor_confirmed else None
    review = registry_media_review(library_row) if library_row is not None else None
    if not review or review["video_url"] != url:
        return None
    from app.core.config import get_settings

    base = urlsplit(getattr(get_settings(), "VIDEO_BASE_URL", "") or "")
    target = urlsplit(url)
    ours = bool(
        base.netloc and target.scheme == "https" and target.netloc.lower() == base.netloc.lower()
    )
    return _playable_video_url(url, "verified") if ours else url


def _doctor_confirmation(exercise, plan, raw):
    """A historical source label is not a recorded Doctor confirmation."""
    from app.features.plan_generation.application.media_binding import confirmed_media

    if not isinstance(raw, dict) or not getattr(plan, "is_approved", False):
        return False
    if exercise.plan_id != plan.id or getattr(exercise, "clinic_id", None) != getattr(
        plan, "clinic_id", None
    ):
        return False
    try:
        phase_number = int(exercise.phase_number)
        index = int(exercise.sort_order) - phase_number * 100
        for pi, phase in enumerate(raw.get("phases") or []):
            if int(phase.get("phase_number") or pi + 1) != phase_number:
                continue
            rows = phase.get("exercises") or []
            if not 0 <= index < len(rows):
                return False
            source = rows[index]
            if (
                source.get("name") != exercise.exercise_name
                or source.get("video_url") != exercise.video_url
            ):
                return False
            return confirmed_media(raw, f"phases.{pi}.exercises.{index}", source)
    except (AttributeError, KeyError, TypeError, ValueError):
        return False
    return False


def _approving_jobs(db, plan_ids):
    """The newest approving job per plan, one read per batch."""
    newest = {}
    rows = (
        db.query(PlanGenerationJob)
        .filter(
            PlanGenerationJob.plan_id.in_(plan_ids),
            PlanGenerationJob.approved_at.isnot(None),
        )
        .populate_existing()
        .all()
        if plan_ids
        else []
    )
    for job in rows:
        if job.plan_id not in newest or job.approved_at > newest[job.plan_id].approved_at:
            newest[job.plan_id] = job
    return newest


def _master_confirms_media(exercise, plan, jobs, library_row=None):
    """Whether the approving job released this managed video.

    The occurrence is the job body's own exercise at the plan position, in
    whatever language that body is; the engine maps it to the clinical master.
    A library video also needs the registry review signed at bind time to be
    current now: a revoked or changed review keeps it quarantined.
    """
    from app.features.plan_generation.application.media_binding import (
        confirmed_media,
        exercise_at,
        library_binding,
        managed_media_path,
    )
    from app.features.plan_generation.application.pipeline.registry_binding import registry_review_digest

    if not getattr(plan, "is_approved", False):
        return False
    if exercise.plan_id != plan.id or getattr(exercise, "clinic_id", None) != getattr(
        plan, "clinic_id", None
    ):
        return False
    job = jobs.get(plan.id)
    result = getattr(job, "result_json", None)
    if not isinstance(result, dict):
        return False
    try:
        managed = managed_media_path(exercise.video_url or "")
        # /api/plans/jobs/<job>/media/<asset>/content
        if managed is None or managed.split("/")[4] != str(job.id):
            return False
        phase_number = int(exercise.phase_number)
        index = int(exercise.sort_order) - phase_number * 100
        path = f"phases.{phase_number - 1}.exercises.{index}"
        occurrence = exercise_at(result, path)
        if occurrence is None or occurrence.get("video_url") != exercise.video_url:
            return False
        library = library_binding(result, path)
        if library is not None and library.get("preview_candidate_url") == exercise.video_url:
            current = registry_media_review(library_row) if library_row is not None else None
            if (
                library.get("registry_id") != exercise.exercise_id
                or not current
                or registry_review_digest(current) != library.get("registry_review_digest")
            ):
                return False
        return bool(confirmed_media(result, path, occurrence))
    except (AttributeError, KeyError, TypeError, ValueError):
        return False


def plan_media_urls(db, exercises):
    """One registry read per batch; exact plan-specific Doctor attachments survive."""
    exercises = list(exercises)
    ids = {
        ex.exercise_id
        for ex in exercises
        if getattr(ex, "video_url", None) and getattr(ex, "video_source", None) != "doctor_added"
    }
    rows = (
        db.query(ExerciseLibrary)
        .filter(ExerciseLibrary.exercise_id.in_(ids))
        .populate_existing()
        .all()
        if ids
        else []
    )
    by_id = {r.exercise_id: r for r in rows}
    plan_ids = {ex.plan_id for ex in exercises if getattr(ex, "video_url", None)}
    plans = (
        db.query(RehabPlan).filter(RehabPlan.id.in_(plan_ids)).populate_existing().all()
        if plan_ids
        else []
    )
    original_reviews = {}
    original_plans = {}
    for plan in plans:
        raw = plan.ai_raw_response or {}
        if isinstance(raw, str):
            try:
                raw = json.loads(raw)
            except (ValueError, TypeError):
                raw = {}
        bindings = (
            (((raw.get("__meta") or {}).get("safety") or {}).get("media_bindings") or [])
            if isinstance(raw, dict)
            else []
        )
        original_plans[plan.id] = (plan, raw)
        original_reviews[plan.id] = [b for b in bindings if isinstance(b, dict)]
    from app.features.plan_generation.application.media_binding import managed_media_path

    managed = {
        ex.id: ex.plan_id
        for ex in exercises
        if getattr(ex, "video_source", None) != "doctor_added"
        and managed_media_path(getattr(ex, "video_url", None) or "")
    }
    jobs = _approving_jobs(db, set(managed.values()))
    result = {}
    for ex in exercises:
        if ex.id in managed:
            # Server-managed media is not a registry URL: no registry review applies.
            owning = original_plans.get(ex.plan_id)
            confirmed = owning and _master_confirms_media(ex, owning[0], jobs, by_id.get(ex.exercise_id))
            result[ex.id] = ex.video_url if confirmed else None
            continue
        library = by_id.get(ex.exercise_id)
        owning = original_plans.get(ex.plan_id)
        url = patient_video(
            ex,
            library,
            doctor_confirmed=bool(
                getattr(ex, "video_source", None) == "doctor_added"
                and owning
                and _doctor_confirmation(ex, *owning)
            ),
        )
        if url and getattr(ex, "video_source", None) != "doctor_added":
            current = registry_media_review(library)
            if not any(
                b.get("registry_id") == ex.exercise_id
                and b.get("registry_content_review") == current
                and (
                    b.get("canonical_video_url") == ex.video_url
                    if "canonical_video_url" in b
                    # Legacy records have no explicit canonical identity.
                    # Recognize only exact stored/current configured URLs;
                    # never normalize or discard arbitrary query parameters.
                    else b.get("video") in (ex.video_url, url)
                )
                for b in original_reviews.get(ex.plan_id, [])
            ):
                url = None
        result[ex.id] = url
    return result


def task_media_urls(db, tasks):
    """Materialized task URLs are snapshots, never independent review authority."""
    tasks = list(tasks)
    wanted = [t for t in tasks if getattr(t, "plan_exercise_id", None)]
    if not wanted:
        return {}
    ids = {t.plan_exercise_id for t in wanted}
    rows = db.query(PlanExercise).filter(PlanExercise.id.in_(ids)).populate_existing().all()
    by_id = {ex.id: ex for ex in rows}
    urls = plan_media_urls(db, rows)
    result = {}
    for task in wanted:
        ex = by_id.get(task.plan_exercise_id)
        # IDs originate in the scoped task query; validate the parent and tenant
        # again before using any related row, including a corrupt FK snapshot.
        if (
            ex is None
            or ex.plan_id != task.plan_id
            or (ex.clinic_id is not None and ex.clinic_id != task.clinic_id)
        ):
            continue
        result[task.id] = urls.get(ex.id)
    return result
