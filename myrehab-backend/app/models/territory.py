"""Territorial continuity-of-care domain.

UzCure connects specialist treatment in Tashkent or a regional centre with the
patient's home community. A patient may be treated 400km from where they live,
and the people responsible for their recovery afterwards — the territorial
patronage nurse and the family doctor — need to know that patient exists, is
coming home, and is now theirs to follow.

Before this module the system had no way to express that. `Patient.region_code`
existed only as an equity-reporting string ("samarkand_rural_03"), and a nurse
could see a patient solely because a NurseVisit row already named her. There was
no way to answer "who is responsible for this patient now?".

Four tables carry the domain:

  territories             a configurable hierarchy, self-referencing by parent
  care_organizations      a primary-care organisation serving a territory
  territorial_assignments who is responsible for a patient, and since when
  territorial_assignment_events  why that changed, and who changed it

Deliberately NOT modelled here: any fixed set of Uzbekistan administrative
levels. `TerritoryLevel` carries a depth and a label supplied by configuration,
so a deployment can run mahalla -> district -> region -> national, or
village -> rayon -> viloyat, or a two-level pilot, without a migration. Nothing
in the API or the UI may assume a particular depth.
"""

from __future__ import annotations

from datetime import datetime, timezone

from sqlalchemy import (
    Boolean,
    Column,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
    text,
)
from sqlalchemy.orm import relationship

from app.db.database import Base


def _now() -> datetime:
    return datetime.now(timezone.utc)


class TerritoryLevel(Base):
    """One rung of the administrative hierarchy, supplied by configuration.

    `depth` orders the rungs (0 is the widest, national or equivalent). `code`
    is the stable identifier a deployment uses in imports; `label` is what the
    UI shows. Adding or renaming a rung is a data change, not a migration.
    """

    __tablename__ = "territory_levels"

    id = Column(Integer, primary_key=True, index=True)
    code = Column(String(50), nullable=False, unique=True, index=True)
    label = Column(String(120), nullable=False)
    depth = Column(Integer, nullable=False, index=True)
    # Statistics below this depth are suppressed for small populations; see
    # the aggregation rules in app/services/territory_statistics.py.
    is_reportable = Column(Boolean, nullable=False, default=True)
    created_at = Column(DateTime(timezone=True), default=_now, nullable=False)

    __table_args__ = (Index("ix_territory_levels_depth_code", "depth", "code"),)


class Territory(Base):
    """A place, at some rung of the hierarchy, with an optional parent.

    A patient's home catchment is a Territory. So is the district above it and
    the region above that, which is what makes aggregation possible without the
    caller knowing how many rungs a given deployment uses.
    """

    __tablename__ = "territories"

    id = Column(Integer, primary_key=True, index=True)
    # Matches Patient.region_code so existing rows can be resolved without a
    # backfill of the patient table.
    code = Column(String(50), nullable=False, unique=True, index=True)
    name = Column(String(200), nullable=False)
    level_id = Column(Integer, ForeignKey("territory_levels.id"), nullable=False, index=True)
    parent_id = Column(Integer, ForeignKey("territories.id"), nullable=True, index=True)
    # "rural" | "urban" | "semi_urban" — mirrors Patient.region_type so equity
    # reporting and territorial reporting agree on one vocabulary.
    settlement_type = Column(String(20), nullable=True, index=True)
    is_active = Column(Boolean, nullable=False, default=True, index=True)
    created_at = Column(DateTime(timezone=True), default=_now, nullable=False)

    level = relationship("TerritoryLevel", lazy="joined")
    parent = relationship("Territory", remote_side=[id], lazy="selectin")


class CareOrganization(Base):
    """A primary-care organisation responsible for a territory.

    The organisation, not the individual, holds the territorial mandate. Staff
    change; the responsibility does not. An assignment therefore always names an
    organisation, and names a GP and a nurse only as the current holders.
    """

    __tablename__ = "care_organizations"

    id = Column(Integer, primary_key=True, index=True)
    code = Column(String(50), nullable=False, unique=True, index=True)
    name = Column(String(200), nullable=False)
    territory_id = Column(Integer, ForeignKey("territories.id"), nullable=False, index=True)
    # "polyclinic" | "rural_medical_point" | "family_practice" | ... — free text
    # so a deployment can describe its own provider types.
    org_type = Column(String(50), nullable=True)
    is_active = Column(Boolean, nullable=False, default=True, index=True)
    created_at = Column(DateTime(timezone=True), default=_now, nullable=False)

    territory = relationship("Territory", lazy="joined")


class CareOrganizationMember(Base):
    """A clinician's membership of a care organisation, with a role in it.

    This is the organisational half of authorisation. Living in a territory does
    not make a record visible; being a current member of the organisation that
    holds that territory, in a role whose scope covers the request, does.
    """

    __tablename__ = "care_organization_members"

    id = Column(Integer, primary_key=True, index=True)
    organization_id = Column(
        Integer, ForeignKey("care_organizations.id"), nullable=False, index=True
    )
    user_id = Column(Integer, ForeignKey("users.id"), nullable=False, index=True)
    # "gp" | "patronage_nurse" | "coordinator"
    member_role = Column(String(30), nullable=False, index=True)
    is_active = Column(Boolean, nullable=False, default=True, index=True)
    # Absence and temporary cover: a member may be stood down for a period and
    # another member may hold their patients meanwhile.
    covering_for_user_id = Column(Integer, ForeignKey("users.id"), nullable=True, index=True)
    effective_from = Column(DateTime(timezone=True), default=_now, nullable=False)
    effective_to = Column(DateTime(timezone=True), nullable=True, index=True)
    created_at = Column(DateTime(timezone=True), default=_now, nullable=False)

    __table_args__ = (
        Index("ix_org_members_org_role_active", "organization_id", "member_role", "is_active"),
    )


class TerritorialAssignment(Base):
    """Who is responsible for a patient's community care, and since when.

    Effective-dated rather than mutated in place: a patient who moves, or whose
    nurse changes, gets a new row and the previous one is closed. The history is
    the record of who was responsible at any past moment, which is what makes an
    outcome attributable and a handover auditable.
    """

    __tablename__ = "territorial_assignments"

    id = Column(Integer, primary_key=True, index=True)
    patient_id = Column(Integer, ForeignKey("patients.id"), nullable=False, index=True)
    territory_id = Column(Integer, ForeignKey("territories.id"), nullable=False, index=True)
    organization_id = Column(
        Integer, ForeignKey("care_organizations.id"), nullable=False, index=True
    )
    gp_user_id = Column(Integer, ForeignKey("users.id"), nullable=True, index=True)
    nurse_user_id = Column(Integer, ForeignKey("users.id"), nullable=True, index=True)

    # Where the patient is in the hospital-to-home transition. The state model
    # is documented in app/services/territory_handover.py; responsibility must
    # be answerable at every one of them.
    handover_state = Column(String(40), nullable=False, default="treatment_center", index=True)
    # "active" | "superseded" | "closed"
    status = Column(String(20), nullable=False, default="active", index=True)

    # How the territory was determined, so a wrong assignment can be traced to
    # its cause: "region_code" | "manual" | "transferred" | "imported".
    resolved_by = Column(String(30), nullable=False, default="region_code")

    acknowledged_at = Column(DateTime(timezone=True), nullable=True)
    acknowledged_by_user_id = Column(Integer, ForeignKey("users.id"), nullable=True)
    first_contact_at = Column(DateTime(timezone=True), nullable=True)

    effective_from = Column(DateTime(timezone=True), default=_now, nullable=False, index=True)
    effective_to = Column(DateTime(timezone=True), nullable=True, index=True)
    supersedes_id = Column(Integer, ForeignKey("territorial_assignments.id"), nullable=True)

    created_by_user_id = Column(Integer, ForeignKey("users.id"), nullable=True)
    created_at = Column(DateTime(timezone=True), default=_now, nullable=False)

    __table_args__ = (
        # One live assignment per patient. A reassignment must close the old row
        # in the same transaction, so two teams can never both believe they own
        # the patient.
        # Partial unique index: one LIVE assignment per patient. Superseded and
        # closed rows stay for history, so the predicate is required — a plain
        # unique index would forbid the history this table exists to keep.
        Index(
            "uq_territorial_assignment_active_patient",
            "patient_id",
            unique=True,
            sqlite_where=text("status = 'active'"),
            postgresql_where=text("status = 'active'"),
        ),
        Index("ix_territorial_assignments_org_state", "organization_id", "handover_state"),
        Index("ix_territorial_assignments_nurse_status", "nurse_user_id", "status"),
        Index("ix_territorial_assignments_gp_status", "gp_user_id", "status"),
    )


class TerritorialAssignmentEvent(Base):
    """Every change of territorial responsibility, and why.

    Separate from audit_logs on purpose: audit_logs records access, this records
    the clinical chain of custody. Both are written; neither replaces the other.
    """

    __tablename__ = "territorial_assignment_events"

    id = Column(Integer, primary_key=True, index=True)
    assignment_id = Column(
        Integer, ForeignKey("territorial_assignments.id"), nullable=False, index=True
    )
    patient_id = Column(Integer, ForeignKey("patients.id"), nullable=False, index=True)
    # "created" | "reassigned" | "acknowledged" | "first_contact" |
    # "handover_state_changed" | "closed" | "coverage_started" | "coverage_ended"
    event_type = Column(String(40), nullable=False, index=True)
    old_value = Column(String(120), nullable=True)
    new_value = Column(String(120), nullable=True)
    reason = Column(Text, nullable=True)
    actor_user_id = Column(Integer, ForeignKey("users.id"), nullable=True, index=True)
    happened_at = Column(DateTime(timezone=True), default=_now, nullable=False, index=True)

    __table_args__ = (
        UniqueConstraint("id", name="uq_territorial_assignment_event_id"),
        Index("ix_territorial_assignment_events_patient_time", "patient_id", "happened_at"),
    )
