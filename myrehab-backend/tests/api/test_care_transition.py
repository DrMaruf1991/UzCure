"""A handover must not look more complete, or more confirmed, than it is.

v7 section 27 (line 549) and section 76. The failure that matters here is not a
missing handover — somebody notices a missing handover. It is one that reads as
whole when it is not, or as acknowledged when nobody competent saw it:

  a section left undeclared          -> renders blank, and blank reads as
                                        "nothing to report" when the truth is
                                        "nobody checked"

  unknown indistinguishable from     -> opposite clinical facts collapsed into
  confirmed-none                        the same empty space

  a sent packet edited in place      -> no way to establish what the receiver
                                        actually acted on

  acknowledgement carried to an      -> an amendment appears confirmed by
  amendment                             someone who never saw it

  anyone able to acknowledge         -> the loop closes falsely and the sender
                                        stops chasing

  conflicts resolved on the way out  -> a real disagreement between hospitals
                                        arrives as settled fact

Each has a test below.
"""

from __future__ import annotations

import os
from datetime import datetime, timedelta, timezone
from tests.fixture_schema import create_tables, drop_tables

os.environ.setdefault("SECRET_KEY", "test-only-secret-key-not-for-production-use!!")
os.environ.setdefault("DATABASE_URL", "sqlite:///./test_care_transition.db")
os.environ.setdefault("ENVIRONMENT", "test")
# ENCRYPTION_KEY_V1, BLIND_INDEX_KEY_V1 and MYREHAB_SIGNING_KEY_V1 are set by
# tests/conftest.py, which pytest imports before any test module. Repeating
# the key material here duplicated secret-shaped strings across the tree for
# no behavioural gain -- and the secret scanner was right to object.

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.models.care_transition import (
    SAFETY_CRITICAL_SECTIONS,
    SECTION_KEYS,
    SECTION_NONE_CONFIRMED,
    SECTION_PRESENT,
    SECTION_UNKNOWN,
    STATUS_ACKNOWLEDGED,
    STATUS_DRAFT,
    STATUS_SENT,
    STATUS_SUPERSEDED,
    CareTransitionPacket,
)
from app.models.doctor_clinic_membership import DoctorClinicMembership
from app.models.territory import CareOrganizationMember
from app.services import care_transition as service

engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
TestingSessionLocal = sessionmaker(
    autocommit=False, autoflush=False, bind=engine, expire_on_commit=False
)

TEST_TABLES = [
    CareTransitionPacket.__table__,
    CareOrganizationMember.__table__,
    DoctorClinicMembership.__table__,
]

RECEIVER_ORG = 900
SENDER_CLINIC = 10
RECEIVER_CLINIC = 20
SENDER_DOCTOR = 1
RECEIVING_GP = 2
STRANGER = 3
FORMER_GP = 4
STOOD_DOWN_GP = 5


def setup_function():
    drop_tables(engine, TEST_TABLES)
    create_tables(engine, TEST_TABLES)


@pytest.fixture
def db():
    session = TestingSessionLocal()
    try:
        _seed_members(session)
        session.flush()
        yield session
    finally:
        session.close()


def _seed_members(db):
    now = datetime.now(timezone.utc)
    db.add(
        CareOrganizationMember(
            organization_id=RECEIVER_ORG,
            user_id=RECEIVING_GP,
            member_role="gp",
            is_active=True,
            effective_from=now - timedelta(days=30),
        )
    )
    # Left the practice last week. Their acknowledgement would be meaningless.
    db.add(
        CareOrganizationMember(
            organization_id=RECEIVER_ORG,
            user_id=FORMER_GP,
            member_role="gp",
            is_active=True,
            effective_from=now - timedelta(days=300),
            effective_to=now - timedelta(days=7),
        )
    )
    # Still on the books, but stood down.
    db.add(
        CareOrganizationMember(
            organization_id=RECEIVER_ORG,
            user_id=STOOD_DOWN_GP,
            member_role="gp",
            is_active=False,
            effective_from=now - timedelta(days=100),
        )
    )


def _states(**overrides) -> dict[str, str]:
    """A fully declared packet: everything confirmed-none unless overridden."""
    states = {k: SECTION_NONE_CONFIRMED for k in SECTION_KEYS}
    states.update(overrides)
    return states


def _draft(db, *, states=None, content=None, conflicts=None, **kw):
    params = dict(
        patient_id=55,
        sender_clinic_id=SENDER_CLINIC,
        sender_user_id=SENDER_DOCTOR,
        transition_type="specialist_to_gp",
        receiver_org_id=RECEIVER_ORG,
        section_states=states if states is not None else _states(),
        content=content,
        unresolved_conflicts=conflicts,
    )
    params.update(kw)
    return service.create_draft(db, **params)


# --------------------------------------------------------------------------
# Completeness: a gap must be visible as a gap
# --------------------------------------------------------------------------


def test_a_section_left_undeclared_is_refused(db):
    """The load-bearing check.

    A section that can be omitted will be omitted, and its blankness will be
    read by the receiving clinician as "nothing to report".
    """
    partial = _states()
    del partial["red_flags"]

    with pytest.raises(service.CareTransitionError) as exc:
        _draft(db, states=partial)
    assert "red_flags" in str(exc.value)


def test_a_typo_in_a_section_key_is_refused(db):
    """`red_flag` would leave the real `red_flags` silently undeclared."""
    typo = _states()
    typo["red_flag"] = SECTION_NONE_CONFIRMED

    with pytest.raises(service.CareTransitionError):
        _draft(db, states=typo)


def test_unknown_and_confirmed_none_are_not_the_same_fact(db):
    """Both render as empty. They are opposite clinical statements.

    "the patient has no restrictions" and "we do not know this patient's
    restrictions" must never collapse into the same blank space.
    """
    confirmed = _draft(db, states=_states(restrictions=SECTION_NONE_CONFIRMED))
    unknown = _draft(db, states=_states(restrictions=SECTION_UNKNOWN))

    assert service.completeness(confirmed)["is_complete"] is True
    assert service.completeness(confirmed)["unknown_sections"] == []

    gaps = service.completeness(unknown)
    assert gaps["is_complete"] is False
    assert gaps["unknown_sections"] == ["restrictions"]


def test_incompleteness_is_not_softened_by_how_much_is_known(db):
    """13 of 14 sections known is still an incomplete handover."""
    packet = _draft(db, states=_states(red_flags=SECTION_UNKNOWN))
    gaps = service.completeness(packet)

    assert gaps["is_complete"] is False
    assert gaps["declared_sections"] == len(SECTION_KEYS) - 1
    assert gaps["total_sections"] == len(SECTION_KEYS)


@pytest.mark.parametrize("section", sorted(SAFETY_CRITICAL_SECTIONS))
def test_a_safety_critical_gap_is_called_out_separately(db, section):
    """A receiver who does not know these can cause harm by acting normally."""
    packet = _draft(db, states=_states(**{section: SECTION_UNKNOWN}))
    gaps = service.completeness(packet)

    assert gaps["has_safety_critical_gap"] is True
    assert gaps["safety_critical_unknown"] == [section]


def test_a_non_critical_gap_is_incomplete_but_not_a_safety_gap(db):
    packet = _draft(db, states=_states(appointments=SECTION_UNKNOWN))
    gaps = service.completeness(packet)

    assert gaps["is_complete"] is False
    assert gaps["has_safety_critical_gap"] is False


def test_completeness_always_travels_with_the_packet(db):
    """A caller that forgets to ask must not be able to render it as whole."""
    packet = _draft(db, states=_states(monitoring=SECTION_UNKNOWN))
    assert service.to_dict(packet)["completeness"]["is_complete"] is False


def test_an_incomplete_packet_can_still_be_sent(db):
    """Withholding a handover would be worse than sending one with named gaps.

    A patient transfers when they transfer. What must never happen is a packet
    that hides the gaps, not one that has them.
    """
    packet = _draft(db, states=_states(red_flags=SECTION_UNKNOWN))
    service.send(db, packet=packet)

    assert packet.status == STATUS_SENT
    assert service.completeness(packet)["has_safety_critical_gap"] is True


# --------------------------------------------------------------------------
# Declaration and body must agree
# --------------------------------------------------------------------------


def test_a_section_declared_present_with_no_content_is_refused(db):
    """Claiming data is there while sending nothing is the ambiguity itself."""
    with pytest.raises(service.CareTransitionError) as exc:
        _draft(db, states=_states(problems=SECTION_PRESENT), content={"problems": ""})
    assert "problems" in str(exc.value)


def test_content_under_a_section_declared_absent_is_refused(db):
    """The declaration and the body disagreeing means one of them is a lie."""
    with pytest.raises(service.CareTransitionError):
        _draft(
            db,
            states=_states(red_flags=SECTION_UNKNOWN),
            content={"red_flags": ["chest pain on exertion"]},
        )


def test_present_sections_round_trip(db):
    packet = _draft(
        db,
        states=_states(problems=SECTION_PRESENT, red_flags=SECTION_PRESENT),
        content={
            "problems": ["post-MI rehabilitation"],
            "red_flags": ["chest pain at rest"],
        },
    )
    body = service.read_content(packet)
    assert body == {
        "problems": ["post-MI rehabilitation"],
        "red_flags": ["chest pain at rest"],
    }


# --------------------------------------------------------------------------
# Versioning: what the receiver saw stays on record
# --------------------------------------------------------------------------


def test_amending_leaves_the_original_exactly_as_it_was_sent(db):
    original = _draft(
        db,
        states=_states(problems=SECTION_PRESENT),
        content={"problems": ["original problem list"]},
    )
    service.send(db, packet=original)
    service.acknowledge(db, packet=original, user_id=RECEIVING_GP)
    db.refresh(original)
    sent_at, ack_at = original.sent_at, original.acknowledged_at

    successor = service.amend(
        db,
        packet=original,
        sender_user_id=SENDER_DOCTOR,
        section_states=_states(problems=SECTION_PRESENT),
        content={"problems": ["corrected problem list"]},
    )

    db.refresh(original)
    assert service.read_content(original) == {"problems": ["original problem list"]}
    assert original.acknowledged_by_user_id == RECEIVING_GP
    assert (original.sent_at, original.acknowledged_at) == (sent_at, ack_at)
    assert original.status == STATUS_SUPERSEDED

    assert successor.version == 2
    assert successor.supersedes_id == original.id
    assert successor.root_id == original.id


def test_an_amendment_does_not_inherit_the_acknowledgement(db):
    """Confirming version 1 confirmed what version 1 said.

    Otherwise an amended handover the GP has never seen would appear confirmed
    by them, and the sender would stop chasing it.
    """
    original = _draft(db)
    service.send(db, packet=original)
    service.acknowledge(db, packet=original, user_id=RECEIVING_GP)

    successor = service.amend(
        db,
        packet=original,
        sender_user_id=SENDER_DOCTOR,
        section_states=_states(),
    )

    assert successor.status == STATUS_DRAFT
    assert successor.acknowledged_at is None
    assert successor.acknowledged_by_user_id is None


def test_a_sent_packet_cannot_be_sent_again(db):
    packet = _draft(db)
    service.send(db, packet=packet)
    with pytest.raises(service.CareTransitionError):
        service.send(db, packet=packet)


def test_version_one_roots_its_own_chain(db):
    """A packet has a chain identity even if it is never amended."""
    packet = _draft(db)
    assert packet.root_id == packet.id
    assert packet.version == 1


# --------------------------------------------------------------------------
# Acknowledgement: by the correct team, or not at all
# --------------------------------------------------------------------------


def test_the_receiving_gp_can_acknowledge(db):
    packet = _draft(db)
    service.send(db, packet=packet)
    service.acknowledge(db, packet=packet, user_id=RECEIVING_GP, note="received")

    assert packet.status == STATUS_ACKNOWLEDGED
    assert packet.acknowledged_by_user_id == RECEIVING_GP
    assert packet.acknowledged_at is not None


@pytest.mark.parametrize(
    "user_id,who",
    [
        (STRANGER, "someone with no membership at all"),
        (FORMER_GP, "someone who has left the practice"),
        (STOOD_DOWN_GP, "someone stood down from the practice"),
        (SENDER_DOCTOR, "the sender acknowledging their own handover"),
    ],
)
def test_only_a_current_member_of_the_receiver_may_acknowledge(db, user_id, who):
    """A false acknowledgement is worse than none: the sender stops chasing."""
    packet = _draft(db)
    service.send(db, packet=packet)

    with pytest.raises(service.CareTransitionError):
        service.acknowledge(db, packet=packet, user_id=user_id)

    assert packet.status == STATUS_SENT, who
    assert packet.acknowledged_by_user_id is None


def test_a_draft_cannot_be_acknowledged(db):
    """Nobody can confirm receipt of something that was never sent."""
    packet = _draft(db)
    with pytest.raises(service.CareTransitionError):
        service.acknowledge(db, packet=packet, user_id=RECEIVING_GP)


def test_acknowledging_twice_is_refused(db):
    packet = _draft(db)
    service.send(db, packet=packet)
    service.acknowledge(db, packet=packet, user_id=RECEIVING_GP)
    with pytest.raises(service.CareTransitionError):
        service.acknowledge(db, packet=packet, user_id=RECEIVING_GP)


def test_a_clinic_receiver_is_acknowledged_by_that_clinics_member(db):
    """Hospital-to-hospital transfers address a clinic, not a care organisation."""
    db.add(
        DoctorClinicMembership(
            clinic_id=RECEIVER_CLINIC, doctor_user_id=RECEIVING_GP, status="active"
        )
    )
    db.flush()

    packet = _draft(db, receiver_org_id=None, receiver_clinic_id=RECEIVER_CLINIC)
    service.send(db, packet=packet)
    service.acknowledge(db, packet=packet, user_id=RECEIVING_GP)
    assert packet.status == STATUS_ACKNOWLEDGED


@pytest.mark.parametrize(
    "status,left,who",
    [
        ("left", True, "a doctor who has left the clinic"),
        ("suspended", False, "a suspended doctor"),
        ("invited", False, "a doctor invited but not yet joined"),
    ],
)
def test_a_doctor_who_is_not_currently_at_the_receiving_clinic_cannot_acknowledge(
    db, status, left, who
):
    """The clinic branch must apply the same currency test as the org branch.

    Found by test: the first version of may_acknowledge matched any membership
    row at all, so a doctor who had left the receiving hospital could still
    close the loop on a handover addressed to it.
    """
    db.add(
        DoctorClinicMembership(
            clinic_id=RECEIVER_CLINIC,
            doctor_user_id=STRANGER,
            status=status,
            left_at=datetime.now(timezone.utc) if left else None,
        )
    )
    db.flush()

    packet = _draft(db, receiver_org_id=None, receiver_clinic_id=RECEIVER_CLINIC)
    service.send(db, packet=packet)

    with pytest.raises(service.CareTransitionError):
        service.acknowledge(db, packet=packet, user_id=STRANGER)
    assert packet.status == STATUS_SENT, who


# --------------------------------------------------------------------------
# Conflicts travel rather than being resolved on the way out
# --------------------------------------------------------------------------


def test_unresolved_conflicts_travel_with_the_packet(db):
    conflicts = [
        {
            "field": "medication",
            "detail": "sending hospital records 5mg daily; patient reports 10mg",
        }
    ]
    packet = _draft(db, conflicts=conflicts)
    service.send(db, packet=packet)

    assert service.to_dict(packet)["unresolved_conflicts"] == conflicts


def test_conflicts_carry_forward_to_an_amendment_unless_replaced(db):
    """An amendment about something else must not quietly drop the conflict."""
    conflicts = [{"field": "allergy", "detail": "penicillin allergy disputed between sites"}]
    original = _draft(db, conflicts=conflicts)
    service.send(db, packet=original)

    successor = service.amend(
        db,
        packet=original,
        sender_user_id=SENDER_DOCTOR,
        section_states=_states(appointments=SECTION_UNKNOWN),
    )
    assert successor.unresolved_conflicts == conflicts


# --------------------------------------------------------------------------
# Cancellation
# --------------------------------------------------------------------------


def test_an_acknowledged_handover_cannot_be_cancelled(db):
    """The receiver has already acted on it; erasing it rewrites their history."""
    packet = _draft(db)
    service.send(db, packet=packet)
    service.acknowledge(db, packet=packet, user_id=RECEIVING_GP)

    with pytest.raises(service.CareTransitionError):
        service.cancel(db, packet=packet, reason="sent to the wrong practice")
    assert packet.status == STATUS_ACKNOWLEDGED


def test_cancelling_requires_a_reason(db):
    packet = _draft(db)
    service.send(db, packet=packet)
    with pytest.raises(service.CareTransitionError):
        service.cancel(db, packet=packet, reason="   ")


def test_an_unacknowledged_handover_can_be_withdrawn(db):
    packet = _draft(db)
    service.send(db, packet=packet)
    service.cancel(db, packet=packet, reason="patient transferred elsewhere")
    assert packet.cancellation_reason == "patient transferred elsewhere"


# --------------------------------------------------------------------------
# Routing
# --------------------------------------------------------------------------


def test_a_handover_with_no_receiver_is_refused(db):
    """No destination means it reaches nobody."""
    with pytest.raises(service.CareTransitionError):
        _draft(db, receiver_org_id=None, receiver_clinic_id=None)


def test_an_unknown_transition_type_is_refused(db):
    with pytest.raises(service.CareTransitionError):
        _draft(db, transition_type="carrier_pigeon")


def test_the_inbox_shows_only_this_organisations_sent_handovers(db):
    mine = _draft(db)
    service.send(db, packet=mine)
    theirs = _draft(db, receiver_org_id=RECEIVER_ORG + 1)
    service.send(db, packet=theirs)
    unsent = _draft(db)

    ids = [p["id"] for p in service.inbox(db, org_id=RECEIVER_ORG)]
    assert mine.id in ids
    assert theirs.id not in ids, "another practice's handover must not appear"
    assert unsent.id not in ids, "a draft has not been handed over yet"


def test_the_inbox_does_not_leak_clinical_content(db):
    """The list view is a queue. Opening a packet is a separate, audited read."""
    packet = _draft(
        db,
        states=_states(problems=SECTION_PRESENT),
        content={"problems": ["post-MI rehabilitation"]},
    )
    service.send(db, packet=packet)

    row = service.inbox(db, org_id=RECEIVER_ORG)[0]
    assert "content" not in row
    # But the gaps still show, because that is what decides urgency.
    assert "completeness" in row


def test_org_membership_currency_is_three_conditions_not_one(db):
    """is_current_org_member backs both the inbox and acknowledgement.

    A membership row exists for people who have left and for people stood
    down. Either one treated as current would hand a practice inbox, and the
    handovers in it, to someone with no present responsibility for the patient.
    """
    assert service.is_current_org_member(db, org_id=RECEIVER_ORG, user_id=RECEIVING_GP) is True
    assert service.is_current_org_member(db, org_id=RECEIVER_ORG, user_id=FORMER_GP) is False
    assert service.is_current_org_member(db, org_id=RECEIVER_ORG, user_id=STOOD_DOWN_GP) is False
    assert service.is_current_org_member(db, org_id=RECEIVER_ORG, user_id=STRANGER) is False
    # Right person, wrong practice.
    assert service.is_current_org_member(db, org_id=RECEIVER_ORG + 1, user_id=RECEIVING_GP) is False
