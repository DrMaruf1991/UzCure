"""Read current registry authority; serialized generation metadata is not enough."""

from app.core.registry_media_authority import registry_media_review
from app.models.exercise_library import ExerciseLibrary


def bound_registry_ids(result) -> list[str]:
    """The registry exercises whose videos a result binds, sorted.

    Not clinical content (registry keys only). Stamped on the job beside every
    result (`plan_generation_jobs.media_registry_ids`, v1181) so an unchanged
    poll of a finished plan reads its media authority without decrypting the
    plan (HX F-08).
    """
    if not isinstance(result, dict):
        return []
    bindings = ((result.get("__meta") or {}).get("safety") or {}).get("media_bindings") or []
    ids = {str(b.get("registry_id")) for b in bindings if isinstance(b, dict) and b.get("registry_id")}
    # A confirmed registry demonstration's review is rechecked on every read and
    # under the approval lock (media_binding._confirmed_native_review_changed).
    confirmations = (result.get("__meta") or {}).get("confirmed_media") or {}
    ids |= {str(c.get("registry_exercise_id")) for c in confirmations.values()
            if isinstance(c, dict) and c.get("registry_exercise_id")}
    return sorted(ids)


def registry_media_records_for_ids(db, ids, *, lock=False):
    if not ids:
        return {}
    query = (
        db.query(ExerciseLibrary).filter(ExerciseLibrary.exercise_id.in_(list(ids))).populate_existing()
    )
    if lock:
        query = query.with_for_update(read=True)
    return {row.exercise_id: row for row in query.all()}


def current_registry_media_records(db, result, *, lock=False):
    return registry_media_records_for_ids(db, bound_registry_ids(result or {}), lock=lock)


def registry_media_reviews_for_ids(db, ids):
    return {
        eid: review
        for eid, row in registry_media_records_for_ids(db, ids).items()
        if (review := registry_media_review(row)) is not None
    }


def current_registry_media_reviews(db, result):
    return registry_media_reviews_for_ids(db, bound_registry_ids(result or {}))
