"""Read current registry authority; serialized generation metadata is not enough."""

from app.core.registry_media_authority import registry_media_review
from app.models.exercise_library import ExerciseLibrary


def current_registry_media_records(db, result, *, lock=False):
    bindings = ((result.get("__meta") or {}).get("safety") or {}).get("media_bindings") or []
    ids = {
        str(b.get("registry_id")) for b in bindings if isinstance(b, dict) and b.get("registry_id")
    }
    if not ids:
        return {}
    query = (
        db.query(ExerciseLibrary).filter(ExerciseLibrary.exercise_id.in_(ids)).populate_existing()
    )
    if lock:
        query = query.with_for_update(read=True)
    return {row.exercise_id: row for row in query.all()}


def current_registry_media_reviews(db, result):
    return {
        eid: review
        for eid, row in current_registry_media_records(db, result).items()
        if (review := registry_media_review(row)) is not None
    }
