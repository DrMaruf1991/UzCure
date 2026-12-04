"""Persisted in-progress rehabilitation session.

WHY THIS EXISTS. `sessions.py` could only record a COMPLETED session; there was
no server-side notion of one in progress. A patient who started an exercise
session, paused partway, and came back — or whose phone rang, or whose browser
was killed — had nothing to resume from.

The tempting shortcut is a timer in localStorage. It is the wrong answer for a
clinical product: if the tab dies mid-session the work disappears with no error,
while the interface had implied it was being tracked. That is the same class of
failure as reporting "saved" for data that only ever existed on the device.

`ExerciseSessionResult` is deliberately NOT this. It stores an outcome — reps,
form scores, duration — written once the work is done. This table stores the
LIFECYCLE, so the outcome has somewhere to come from.

STATE MACHINE (enforced in the API layer, and by a CHECK constraint here):

        start
    ● ────────▶ active ──pause──▶ paused
                  │  ▲              │
                  │  └───resume─────┘
        stop ◀────┤────────────────▶ stop
                  │
              complete
                  ▼
              completed

`stopped` and `completed` are TERMINAL and mean different things clinically:
stopped is abandonment (possibly because something hurt), completed is the work
finishing. Collapsing them would erase the distinction a clinician needs.
"""

from datetime import datetime, timezone

from sqlalchemy import (
    text,
    CheckConstraint,
    Column,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
)

from app.db.database import Base

# Single source of truth, imported by the API so the two cannot drift.
SESSION_ACTIVE = "active"
SESSION_PAUSED = "paused"
SESSION_COMPLETED = "completed"
SESSION_STOPPED = "stopped"

SESSION_STATES = (SESSION_ACTIVE, SESSION_PAUSED, SESSION_COMPLETED, SESSION_STOPPED)
TERMINAL_STATES = frozenset({SESSION_COMPLETED, SESSION_STOPPED})

#: state -> states legally reachable from it.
ALLOWED_TRANSITIONS = {
    SESSION_ACTIVE: frozenset({SESSION_PAUSED, SESSION_COMPLETED, SESSION_STOPPED}),
    SESSION_PAUSED: frozenset({SESSION_ACTIVE, SESSION_COMPLETED, SESSION_STOPPED}),
    SESSION_COMPLETED: frozenset(),
    SESSION_STOPPED: frozenset(),
}


class RehabSession(Base):
    """One patient's attempt at one day's rehabilitation session."""

    __tablename__ = "rehab_sessions"

    id = Column(Integer, primary_key=True, index=True)
    patient_id = Column(Integer, ForeignKey("patients.id"), nullable=False, index=True)
    # FK is `rehab_plans`, not `plans` — there is no `plans` table.
    # A session is clinically meaningful only in the context of the exact plan
    # the patient followed. RESTRICT preserves that lineage: ordinary plan
    # deletion must fail instead of silently turning a real outcome into an
    # untraceable record. GDPR explicitly deletes the patient's sessions first.
    plan_id = Column(
        Integer, ForeignKey("rehab_plans.id", ondelete="RESTRICT"), nullable=False, index=True
    )
    # Tenancy denormalization, matching the convention in plan_exercises and the
    # v947 batch: the table carries its own clinic_id for direct clinic-scoped
    # filtering rather than joining through patients on every query.
    clinic_id = Column(Integer, nullable=True, index=True)

    state = Column(String(16), nullable=False, default=SESSION_ACTIVE, index=True)

    started_at = Column(DateTime, nullable=False, default=lambda: datetime.now(timezone.utc))
    # Set on the most recent pause; cleared on resume. Used to accumulate
    # paused_seconds so ACTIVE time can be reported separately from wall-clock —
    # a 40-minute wall-clock session with 25 minutes paused is not 40 minutes of
    # exercise, and a clinician reading adherence needs the difference.
    paused_at = Column(DateTime, nullable=True)
    paused_seconds = Column(Integer, nullable=False, default=0)
    ended_at = Column(DateTime, nullable=True)

    # Why a session was abandoned. Free text, patient-supplied, optional.
    stop_reason = Column(Text, nullable=True)

    created_at = Column(DateTime, nullable=False, default=lambda: datetime.now(timezone.utc))
    updated_at = Column(
        DateTime,
        nullable=False,
        default=lambda: datetime.now(timezone.utc),
        onupdate=lambda: datetime.now(timezone.utc),
    )

    __table_args__ = (
        CheckConstraint(
            "state IN ('active', 'paused', 'completed', 'stopped')",
            name="ck_rehab_sessions_state",
        ),
        CheckConstraint("paused_seconds >= 0", name="ck_rehab_sessions_paused_seconds"),
        # The hot query is "does this patient have a session open right now".
        Index("ix_rehab_sessions_patient_state", "patient_id", "state"),
        # AT MOST ONE OPEN SESSION PER PATIENT, enforced by the database rather
        # than a check-then-insert in the API. Two rapid taps on "start", or two
        # devices, would race past an application-level guard and leave a patient
        # with two live sessions and no way to say which one their work belongs
        # to. Declared for BOTH dialects so the SQLite test lane enforces exactly
        # what Postgres does — a constraint that only exists in production is a
        # constraint no test can prove.
        Index(
            "uq_rehab_sessions_one_open_per_patient",
            "patient_id",
            unique=True,
            postgresql_where=text("state IN ('active', 'paused')"),
            sqlite_where=text("state IN ('active', 'paused')"),
        ),
    )

    @property
    def is_terminal(self) -> bool:
        return self.state in TERMINAL_STATES

    def can_transition_to(self, target: str) -> bool:
        return target in ALLOWED_TRANSITIONS.get(self.state, frozenset())

    def active_seconds(self, now: datetime | None = None) -> int:
        """Wall-clock elapsed MINUS time spent paused.

        Counts the in-flight pause too, so a session paused an hour ago does not
        keep accruing active time while nobody is exercising.
        """
        if not self.started_at:
            return 0
        end = self.ended_at or (now or datetime.now(timezone.utc))
        started = self.started_at
        # Rows written before a tz-aware default, or read back from a naive
        # column, must not blow up the subtraction.
        if started.tzinfo is None:
            started = started.replace(tzinfo=timezone.utc)
        if end.tzinfo is None:
            end = end.replace(tzinfo=timezone.utc)

        elapsed = int((end - started).total_seconds())
        paused = int(self.paused_seconds or 0)
        if self.state == SESSION_PAUSED and self.paused_at:
            p = (
                self.paused_at
                if self.paused_at.tzinfo
                else self.paused_at.replace(tzinfo=timezone.utc)
            )
            paused += int((end - p).total_seconds())
        return max(0, elapsed - paused)


class RehabSessionLineageArchive(Base):
    """Reversible quarantine for legacy sessions whose plan was never recorded.

    These rows cannot be placed in the operational session table without
    weakening its plan-lineage invariant, and production has no unique evidence
    from which a plan can be reconstructed. Archiving preserves the original
    record byte-for-byte for audit/recovery without inventing clinical data.
    """

    __tablename__ = "rehab_session_lineage_archive"

    id = Column(Integer, primary_key=True)
    original_session_id = Column(Integer, nullable=False, unique=True, index=True)
    patient_id = Column(
        Integer, ForeignKey("patients.id", ondelete="CASCADE"), nullable=False, index=True
    )
    original_plan_id = Column(Integer, nullable=True)
    clinic_id = Column(Integer, nullable=True, index=True)
    state = Column(String(16), nullable=False)
    started_at = Column(DateTime, nullable=False)
    paused_at = Column(DateTime, nullable=True)
    paused_seconds = Column(Integer, nullable=False)
    ended_at = Column(DateTime, nullable=True)
    stop_reason = Column(Text, nullable=True)
    created_at = Column(DateTime, nullable=False)
    updated_at = Column(DateTime, nullable=False)
    archive_reason = Column(String(64), nullable=False)
    source_migration = Column(String(64), nullable=False)
    archived_at = Column(
        DateTime(timezone=True),
        nullable=False,
        default=lambda: datetime.now(timezone.utc),
    )
