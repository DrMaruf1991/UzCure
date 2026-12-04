"""Structured care-transition packet — v7 section 27 (line 549).

    "For specialist-center/home/GP/patronage/other-hospital transitions, create
     an authorized handover with relevant treatment reason, problems,
     procedures, reconciled medications, rehab phase/plan, restrictions,
     monitoring, pending investigations, appointments, red flags, functional
     status, required local contact, responsible team, and coordination
     details. Preserve sender, receiver, version, timestamp, acknowledgement,
     completeness, and audit state."

    "transition packets are generated from reconciled/qualified data and retain
     sender, receiver, version, timestamp, completeness and acknowledgement"
                                                                  — section 76

    "handover reaches and is acknowledged by the correct GP/patronage team"

WHY COMPLETENESS IS A COLUMN AND NOT A CALCULATION

The dangerous failure of a handover is not a missing packet — someone notices a
missing packet. It is a packet that looks complete and is not. A receiving GP
reading no entry under "red flags" will reasonably conclude there are none,
when the truth may be that nobody checked.

So every section carries an explicit state, and there is no way to leave one
out:

    PRESENT         data is included
    NONE_CONFIRMED  a clinician affirmed there is nothing to report
    UNKNOWN         not available, not checked, or not retrievable

NONE_CONFIRMED and UNKNOWN look identical on a page that only renders content.
They are opposite clinical facts. Separating them is the entire point of
`section_states`, and `SECTION_KEYS` exists so a forgotten section becomes an
explicit UNKNOWN rather than a silent gap.

An incomplete packet may still be sent. Sometimes a patient transfers before
everything is known, and refusing to send would be worse than sending with the
gaps named. What must never happen is sending one that hides them.

WHY THERE IS NO clinic_id COLUMN

A handover crosses an organisational boundary — that is its purpose. A single
`clinic_id` tenancy column with a row-level policy filtering on it would make
the packet invisible to the receiver, which is the one party who must read it.

This follows the same shape the codebase already uses for `cross_clinic_access`
(origin_clinic_id / viewing_clinic_id): name the two sides explicitly rather
than pretend there is one owner. Authorisation is therefore enforced in the
service layer — the sender must hold access to the patient, and only a current
member of the receiving organisation may acknowledge.

Packet content is PHI and encrypted at rest. `section_states` is not: it records
only whether a section is known, which the receiving system needs in order to
warn, and which reveals nothing clinical on its own.
"""

from sqlalchemy import (
    CheckConstraint,
    Column,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    JSON,
    String,
    Text,
    UniqueConstraint,
)
from sqlalchemy.sql import func

from app.core.encryption import EncryptedText
from app.db.database import Base

# The sections v7 names, in the order a receiving clinician reads them. A packet
# must declare a state for EVERY key: the tuple is what turns "nobody filled
# this in" into a visible UNKNOWN instead of an absence that reads as "none".
SECTION_KEYS: tuple[str, ...] = (
    "treatment_reason",
    "problems",
    "procedures",
    "reconciled_medications",
    "rehab_phase_plan",
    "restrictions",
    "monitoring",
    "pending_investigations",
    "appointments",
    "red_flags",
    "functional_status",
    "local_contact",
    "responsible_team",
    "coordination_details",
)

# Sections where an UNKNOWN is not merely incomplete but actively hazardous:
# a receiver who does not know the restrictions, the red flags or what the
# patient is actually taking can cause harm by acting normally. These do not
# block sending — they are surfaced so the receiver is told what they are
# missing rather than left to assume.
SAFETY_CRITICAL_SECTIONS: frozenset[str] = frozenset(
    {"reconciled_medications", "restrictions", "red_flags"}
)

SECTION_PRESENT = "present"
SECTION_NONE_CONFIRMED = "none_confirmed"
SECTION_UNKNOWN = "unknown"
SECTION_STATES: frozenset[str] = frozenset(
    {SECTION_PRESENT, SECTION_NONE_CONFIRMED, SECTION_UNKNOWN}
)

# draft   -> editable, not yet anyone else's business
# sent    -> frozen; a receiver may be reading it
# acknowledged -> a named person at the receiver confirmed they have it
# cancelled    -> withdrawn before acknowledgement
# superseded   -> a later version replaced it; kept, never edited
STATUS_DRAFT = "draft"
STATUS_SENT = "sent"
STATUS_ACKNOWLEDGED = "acknowledged"
STATUS_CANCELLED = "cancelled"
STATUS_SUPERSEDED = "superseded"

TRANSITION_TYPES: frozenset[str] = frozenset(
    {
        "specialist_to_gp",
        "specialist_to_home",
        "specialist_to_patronage",
        "hospital_to_hospital",
        "gp_to_specialist",
        "discharge_to_community",
    }
)


class CareTransitionPacket(Base):
    """One version of a handover from one care setting to another.

    Versions are rows, not edits. A packet that has been sent is never modified:
    correcting it means issuing a new version that supersedes this one, because
    the receiver may already have acted on what they were given, and rewriting
    history under them would leave no way to tell what they actually saw.
    """

    __tablename__ = "care_transition_packets"
    __table_args__ = (
        # A handover with no destination cannot reach anybody. One of the two
        # receiver columns must be set: a CareOrganization for GP/patronage
        # transitions, a Clinic for hospital-to-hospital.
        CheckConstraint(
            "receiver_org_id IS NOT NULL OR receiver_clinic_id IS NOT NULL",
            name="ck_care_transition_has_receiver",
        ),
        CheckConstraint(
            "status IN ('draft', 'sent', 'acknowledged', 'cancelled', 'superseded')",
            name="ck_care_transition_status",
        ),
        CheckConstraint("version >= 1", name="ck_care_transition_version"),
        # Two rows claiming to be version 3 of the same handover would make
        # "which one did they acknowledge" unanswerable.
        UniqueConstraint("root_id", "version", name="uq_care_transition_version"),
        Index("ix_care_transition_receiver_org", "receiver_org_id", "status"),
        Index("ix_care_transition_patient", "patient_id", "status"),
    )

    id = Column(Integer, primary_key=True)
    patient_id = Column(
        Integer, ForeignKey("patients.id", ondelete="CASCADE"), nullable=False, index=True
    )

    # --- sender -----------------------------------------------------------
    sender_clinic_id = Column(
        Integer, ForeignKey("clinics.id", ondelete="RESTRICT"), nullable=False, index=True
    )
    sender_user_id = Column(
        Integer, ForeignKey("users.id", ondelete="RESTRICT"), nullable=False, index=True
    )

    # --- receiver ---------------------------------------------------------
    # The ORGANISATION holds the mandate, not the individual — staff change and
    # the responsibility does not. This mirrors TerritorialAssignment, and is
    # why a handover is addressed to an org rather than to a person who may be
    # on leave when it arrives.
    receiver_org_id = Column(
        Integer, ForeignKey("care_organizations.id", ondelete="RESTRICT"), nullable=True, index=True
    )
    receiver_clinic_id = Column(
        Integer, ForeignKey("clinics.id", ondelete="RESTRICT"), nullable=True, index=True
    )

    transition_type = Column(String(40), nullable=False, index=True)

    # --- versioning -------------------------------------------------------
    # root_id groups every version of the same handover. Version 1 sets it to
    # its own id, so a packet always has a chain identity even before it is
    # amended.
    root_id = Column(Integer, nullable=True, index=True)
    version = Column(Integer, nullable=False, default=1)
    supersedes_id = Column(
        Integer, ForeignKey("care_transition_packets.id", ondelete="RESTRICT"), nullable=True
    )

    status = Column(String(20), nullable=False, default=STATUS_DRAFT, index=True)

    # --- content ----------------------------------------------------------
    # The clinical body, encrypted at rest. A JSON document keyed by
    # SECTION_KEYS, holding only the sections whose state is PRESENT.
    content = Column(EncryptedText, nullable=True)

    # Which sections are known, confirmed-empty, or unknown. Deliberately NOT
    # encrypted: the receiving system must be able to warn about gaps, and
    # "we do not know this patient's restrictions" carries no clinical detail.
    section_states = Column(JSON, nullable=False, default=dict)

    # Conflicts that could not be reconciled deterministically travel WITH the
    # packet. v7 forbids silently choosing between conflicting clinical facts,
    # so an unresolved medication disagreement arrives as a disagreement.
    unresolved_conflicts = Column(JSON, nullable=False, default=list)

    # --- lifecycle --------------------------------------------------------
    created_at = Column(DateTime(timezone=True), server_default=func.now(), nullable=False)
    sent_at = Column(DateTime(timezone=True), nullable=True)
    acknowledged_at = Column(DateTime(timezone=True), nullable=True)
    acknowledged_by_user_id = Column(Integer, ForeignKey("users.id"), nullable=True)
    acknowledgement_note = Column(Text, nullable=True)
    cancelled_at = Column(DateTime(timezone=True), nullable=True)
    cancellation_reason = Column(Text, nullable=True)
