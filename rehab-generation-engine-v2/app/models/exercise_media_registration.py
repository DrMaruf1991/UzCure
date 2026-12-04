"""A clinic's own registration of a registry video as a clinic-scoped managed object.

``exercise_library`` is ONE global registry row per exercise, so its single column
``video_managed_object_id`` can name only an object every clinic may resolve: a
public-scope object (clinic_id NULL). A clinic-scoped licence produces a
clinic-scoped object (managed_media_objects.clinic_id = that clinic), and its
registration is recorded here, keyed (exercise_id, clinic_id), resolved only by
that clinic. Before this table the global column took the clinic-scoped object,
so one clinic's licence decided every other clinic's availability (the registry
row was "already registered" for all of them while only one could read it).

Resolution order for a clinic: its own row here, else the global public object,
else an explicit refusal (``registered_object_id``). Rows are written only by the
controlled catalogue registration unit of work under the verified catalogue
principal (RLS exercise_media_registration_*, v1208). No grant, review or
clinical decision is stored here.
"""

from datetime import datetime, timezone

from sqlalchemy import CheckConstraint, Column, DateTime, ForeignKey, Integer, String, UniqueConstraint

from app.db.database import Base


class ExerciseMediaRegistration(Base):
    __tablename__ = "exercise_media_registrations"

    id = Column(Integer, primary_key=True)
    exercise_id = Column(String(100), ForeignKey("exercise_library.exercise_id"), nullable=False)
    clinic_id = Column(Integer, ForeignKey("clinics.id"), nullable=False)
    managed_object_id = Column(String(36), ForeignKey("managed_media_objects.id"), nullable=False)
    created_by = Column(Integer, ForeignKey("users.id"), nullable=False)
    created_at = Column(DateTime(timezone=True), nullable=False,
                        default=lambda: datetime.now(timezone.utc))

    __table_args__ = (
        UniqueConstraint("exercise_id", "clinic_id", name="uq_exercise_media_registration_scope"),
        CheckConstraint("clinic_id > 0", name="ck_exercise_media_registration_clinic"),
    )
