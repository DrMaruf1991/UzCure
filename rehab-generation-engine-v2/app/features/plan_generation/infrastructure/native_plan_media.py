"""The final server-owned media stage of a generation: native adoption by the worker.

P3 native gateway root (2026-10-08): the final binder emitted a clinically
reviewed registry row as BOUND with its raw static address. A reviewed
association is not permission to store or deliver bytes, and a public alias is
not a managed asset. This adapter is the only producer of the binder's
``managed_media`` outcomes (pipeline/registry_binding.NATIVE_MEDIA_REASON_CODES):

1. admission, in its own short transaction under the actual live worker claim:
   the registry row is still offered with the same recorded clinical review, it
   references an admitted private managed object, and current source rights
   permit the exact storage/commercial/redistribution use for this clinic,
   patient (or unlinked case), job, revision and exercise
   (native_media_adoption.prepare_worker_adoption);
2. staging outside any transaction (native_media_adoption.stage_adoption) --
   only an already-admitted immutable object is reused; no URL is fetched and
   no file outside the private store is read;
3. one SAVEPOINT that re-admits rights, claim and review and writes the usage
   receipt and the native plan media association together
   (native_media_adoption.adopt_worker_media), committed here before the
   managed identity is returned.

Nothing here creates a grant, a clinical review or a Doctor confirmation:
``previewed_at``, ``confirmed_at`` and ``confirmed_revision`` stay NULL, and the
plan offers the asset only for the Doctor's explicit confirmation. Every refusal
is an exact per-exercise reason; the exercise is kept and generation goes on.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from typing import Any, Callable, Mapping

from sqlalchemy.exc import SQLAlchemyError

from app.core.registry_media_authority import registry_media_review
from app.features.plan_generation.application.media_binding import exercise_fingerprint
from app.features.plan_generation.application.pipeline.registry_binding import native_media_requests
from app.features.plan_generation.infrastructure.native_media_adoption import (
    adopt_worker_media,
    prepare_worker_adoption,
    stage_adoption,
)
from app.features.plan_generation.infrastructure.source_permission_repo import (
    NoRegisteredObject,
    PermissionAuthorityError,
    PermissionRevisionConflict,
    SourcePermissionRepository,
)

logger = logging.getLogger(__name__)

ADMISSION_UNAVAILABLE = "NATIVE_MEDIA_ADMISSION_UNAVAILABLE"
SOURCE_AUTHORITY_UNAVAILABLE = "NATIVE_MEDIA_SOURCE_AUTHORITY_UNAVAILABLE"
STORAGE_UNAVAILABLE = "NATIVE_MEDIA_STORAGE_UNAVAILABLE"
REVIEW_CHANGED = "NATIVE_MEDIA_REVIEW_CHANGED"


def managed_media_url(job_id: str, asset_id: str) -> str:
    """The host-independent managed identity every plan surface carries."""
    return f"/api/plans/jobs/{job_id}/media/{asset_id}/content"


def _refused(reason: str) -> dict[str, str]:
    return {"reason_code": reason}


@dataclass(frozen=True)
class WorkerNativeMediaAdmission:
    """Admit the reviewed demonstrations of one running generation.

    ``permission_use`` is the worker's actual PlanSourceUse (context, session
    factory and live attempt) -- never a doctor identity. ``storage_configured``
    is whether this process has a private native store at all.
    """

    permission_use: Any
    storage_configured: bool
    clock: Callable[[], Any] | None = None

    async def __call__(self, plan: Mapping[str, Any], registry: Mapping[str, Any]) -> dict[str, dict[str, Any]]:
        from app.core.db_thread import db_in_thread

        return await db_in_thread(lambda: self.admit(plan, registry))

    def admit(self, plan: Mapping[str, Any], registry: Mapping[str, Any]) -> dict[str, dict[str, Any]]:
        return {path: self._admit_one(path, exercise, row) for path, exercise, row in native_media_requests(plan, registry)}

    def _admit_one(self, path: str, exercise: dict[str, Any], row: Any) -> dict[str, Any]:
        if not self.storage_configured:
            return _refused(STORAGE_UNAVAILABLE)
        context = self.permission_use.context
        attempt = self.permission_use.worker_attempt
        if attempt is None:
            # Adoption is a worker operation; a doctor principal never stands in.
            return _refused(ADMISSION_UNAVAILABLE)
        factory = self.permission_use.session_factory
        from app.models.exercise_library import ExerciseLibrary

        with factory() as db:
            try:
                library = (
                    db.query(ExerciseLibrary)
                    .filter(ExerciseLibrary.exercise_id == row.exercise_id, *ExerciseLibrary.offerable())
                    .populate_existing()
                    .one_or_none()
                )
                review = registry_media_review(library) if library is not None else None
                if review is None or review != row.video_content_review:
                    db.rollback()
                    return _refused(REVIEW_CHANGED)
                # The object THIS job's clinic resolves (own clinic-scoped registration,
                # else the public one); another clinic's object is never adopted.
                try:
                    identity = SourcePermissionRepository(db, clock=self.clock).resolve_plan_registered_object(
                        library.exercise_id, context, worker_attempt=attempt
                    )
                except NoRegisteredObject:
                    db.rollback()
                    return _refused(STORAGE_UNAVAILABLE)
                ticket = prepare_worker_adoption(
                    db, context=context, worker_attempt=attempt, registry_id=row.exercise_id,
                    exercise_path=path, exercise=exercise, resource_id=identity.resource_id,
                    resource_version=identity.resource_version, expected_size=identity.content_size,
                    content_type=identity.content_type, clock=self.clock,
                )
                # Admission locks end here, before any filesystem work.
                db.commit()
            except PermissionRevisionConflict:
                db.rollback()
                return _refused(REVIEW_CHANGED)
            except PermissionAuthorityError:
                db.rollback()
                return _refused(SOURCE_AUTHORITY_UNAVAILABLE)
            except (SQLAlchemyError, ValueError):
                db.rollback()
                logger.exception("native_media_admission_unavailable path=%s", path)
                return _refused(ADMISSION_UNAVAILABLE)
        if ticket.reuse_descriptor is None:
            # Only an admitted immutable object is reused; no URL or loose file is staged.
            return _refused(STORAGE_UNAVAILABLE)
        try:
            descriptor = stage_adoption(None, ticket, None, clock=self.clock)
        except PermissionAuthorityError:
            return _refused(SOURCE_AUTHORITY_UNAVAILABLE)
        except ValueError:
            logger.exception("native_media_descriptor_invalid path=%s", path)
            return _refused(STORAGE_UNAVAILABLE)
        with factory() as db:
            try:
                result = adopt_worker_media(db, ticket=ticket, descriptor=descriptor, clock=self.clock)
                db.commit()
            except PermissionRevisionConflict:
                db.rollback()
                return _refused(REVIEW_CHANGED)
            except PermissionAuthorityError:
                db.rollback()
                return _refused(SOURCE_AUTHORITY_UNAVAILABLE)
            except (SQLAlchemyError, ValueError):
                # An unknown commit outcome is never published; a replay of this
                # job/revision/exercise finds the committed association if one exists.
                db.rollback()
                logger.exception("native_media_adoption_unavailable path=%s", path)
                return _refused(ADMISSION_UNAVAILABLE)
        return {
            "asset_id": result.asset_id,
            "managed_object_id": result.object_id,
            "url": managed_media_url(context.job_id, result.asset_id),
            "registry_id": row.exercise_id,
            "registry_content_review": row.video_content_review,
            "exercise_fingerprint": exercise_fingerprint(exercise),
            "expires_at": result.expires_at.isoformat(),
        }


def worker_native_media_admission(permission_use: Any) -> WorkerNativeMediaAdmission:
    """The worker's admission, bound to its actual claim and this process's private store."""
    from app.core.config import get_settings

    settings = get_settings()
    configured = bool(settings.NATIVE_MEDIA_SOURCE_ROOT and settings.NATIVE_MEDIA_OBJECT_ROOT)
    return WorkerNativeMediaAdmission(permission_use=permission_use, storage_configured=configured)
