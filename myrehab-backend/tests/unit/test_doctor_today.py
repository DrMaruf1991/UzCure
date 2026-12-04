"""§2 / §19 Doctor Today — the six named blocks, prioritised server-side.

The audit's finding: §2 defines Today as six named blocks and no backend
concept of them existed, so "the frontend would have to assemble it from
several unrelated endpoints and invent the prioritisation, which §1 forbids."

These tests pin the block contract and the two structural rules that keep the
page from becoming an inbox: MyHub collapses to a brief, and every item
carries the full §2 row (patient -> reason -> severity -> time -> context ->
required action -> deep link).
"""

from datetime import timedelta
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest

from app.services.doctor_today import (
    LOOKBACK_HOURS,
    TODAY_BLOCKS,
    _BLOCK_SURFACES,
    _item_from_notification,
    _required_action,
    build_doctor_today,
)
from app.services.notification_surfaces import (
    ACTION_REQUIRED,
    DOCTOR_SURFACES,
    INFORMATIONAL,
    REVIEW,
)


# Every age below is measured from the test's own instant, the `now_utc` fixture (tests/conftest.py),
# read once when the test starts and passed to the factories. A module-level datetime.now() was read
# when pytest imported this module, minutes to hours before the test ran in the complete suite.


def _notif(now, **kw):
    base = dict(
        id=1,
        patient_id=5,
        notification_type="patient_alert",
        title="Patient alert",
        body="BP 190/110",
        reason=None,
        priority="critical",
        actionability=ACTION_REQUIRED,
        category="critical",
        created_at=now - timedelta(hours=1),
        acknowledged_at=None,
        escalation_level=0,
        deep_link=None,
        reference_type="patient",
        reference_id=5,
        is_resolved=False,
        read_at=None,
    )
    base.update(kw)
    return SimpleNamespace(**base)


class TestBlockContract:
    def test_the_six_blocks_are_exactly_the_spec_names(self):
        assert TODAY_BLOCKS == (
            "needs_action",
            "review_soon",
            "plan_reviews",
            "follow_ups",
            "messages",
            "myhub_brief",
        )

    def test_every_mapped_surface_is_a_declared_doctor_surface(self):
        """A block fed by a surface that does not exist would render empty
        forever, and silently."""
        for surfaces in _BLOCK_SURFACES.values():
            for surface in surfaces:
                assert surface in DOCTOR_SURFACES, surface

    def test_needs_action_spans_critical_and_needs_action(self):
        """§2's "Needs Action" is defined as spanning both. Splitting them
        would put a red flag and an urgent task on two different parts of the
        one page whose job is to say what to do first."""
        assert set(_BLOCK_SURFACES["needs_action"]) == {"critical", "needs_action"}

    def test_financial_never_feeds_a_clinical_block(self):
        """§16 clinical independence, checked at the composition layer as well
        as at the taxonomy layer."""
        for surfaces in _BLOCK_SURFACES.values():
            assert "financial" not in surfaces

    def test_lookback_crosses_the_date_boundary(self):
        """An alert raised at 23:50 that nobody actioned is still today's
        problem at 08:00. A midnight cutoff would drop exactly the item most
        likely to have been missed."""
        assert LOOKBACK_HOURS >= 24


class TestItemShape:
    def test_item_carries_the_full_spec_row(self, now_utc):
        item = _item_from_notification(_notif(now_utc))
        for field in (
            "patient_id",
            "reason",
            "severity",
            "actionability",
            "occurred_at",
            "required_action",
            "deep_link",
        ):
            assert field in item, field

    def test_reason_falls_back_to_the_body(self, now_utc):
        """The body is what the doctor would have read on the lock screen —
        an honest fallback, unlike an empty reason line."""
        assert _item_from_notification(_notif(now_utc, reason=None, body="BP 190/110"))["reason"] == (
            "BP 190/110"
        )
        assert _item_from_notification(_notif(now_utc, reason="Hypertensive"))["reason"] == "Hypertensive"

    def test_deep_link_is_built_when_not_stored(self, now_utc):
        """Pre-v1096 rows have no stored link; they must still land somewhere
        correct rather than dead-ending (§12)."""
        assert _item_from_notification(_notif(now_utc, deep_link=None))["deep_link"] == "/patients/5"

    def test_escalated_items_are_flagged(self, now_utc):
        """Without this a second clinician cannot tell they are a hand-off,
        and may duplicate a call the first doctor already made.

        Rewritten for S3b (2026-10-11): this test pinned the defect. It asserted
        `escalation_level=1` -> escalated, but the sweeper writes that level on
        the ORIGINAL recipient's row when it pages someone else, and staging
        showed "Escalated to you" on the demo doctor's own six notices. The
        hand-off is the `escalation_unacknowledged` row the second clinician
        receives; the original row is `escalated_onward`."""
        handed = _item_from_notification(_notif(now_utc, notification_type="escalation_unacknowledged"))
        assert handed["escalated"] is True
        onward = _item_from_notification(_notif(now_utc, escalation_level=1))
        assert onward["escalated"] is False and onward["escalated_onward"] is True
        assert _item_from_notification(_notif(now_utc, escalation_level=0))["escalated"] is False

    @pytest.mark.parametrize(
        "actionability,expected",
        [
            (ACTION_REQUIRED, "review_and_act"),
            (REVIEW, "review"),
            (INFORMATIONAL, "read"),
            (None, "read"),
        ],
    )
    def test_required_action_derives_from_actionability(self, actionability, expected):
        """Derived, not looked up per event — a lookup table would be a third
        place event semantics live and would drift from the taxonomy."""
        assert _required_action("anything", actionability) == expected


class TestComposition:
    def _db(self, rows):
        db = MagicMock()
        chain = db.query.return_value.filter.return_value
        chain.filter.return_value = chain
        chain.order_by.return_value.limit.return_value.all.return_value = rows
        return db

    def test_myhub_collapses_to_a_brief(self, now_utc):
        """§2: MyHub "never competes with patient safety". A count cannot
        compete; ten expanded content cards beside two alerts can."""
        out = build_doctor_today(
            self._db([_notif(now_utc, category="myhub", notification_type="doctor_news")]),
            doctor_user_id=1,
            clinic_id=1,
            patient_ids=[],
        )
        brief = out["blocks"]["myhub_brief"]
        assert isinstance(brief, dict)
        assert "count" in brief and "latest_title" in brief

    def test_plan_reviews_is_empty_without_assigned_patients(self):
        """Tenancy: Today must never show a plan for a patient this doctor
        does not actively treat."""
        out = build_doctor_today(self._db([]), doctor_user_id=1, clinic_id=1, patient_ids=[])
        assert out["blocks"]["plan_reviews"] == []

    def test_all_six_blocks_always_present(self):
        """The page must never branch on a missing block."""
        out = build_doctor_today(self._db([]), doctor_user_id=1, clinic_id=1, patient_ids=[])
        assert set(out["blocks"]) == set(TODAY_BLOCKS)
        assert set(out["counts"]) == set(TODAY_BLOCKS)

    def test_unacknowledged_critical_counts_only_unacknowledged_criticals(self, now_utc):
        db = self._db(
            [
                _notif(now_utc, id=1, priority="critical", acknowledged_at=None),
                _notif(now_utc, id=2, priority="critical", acknowledged_at=now_utc),
                _notif(now_utc, id=3, priority="normal", acknowledged_at=None),
            ]
        )
        out = build_doctor_today(db, doctor_user_id=1, clinic_id=1, patient_ids=[])
        # Every block reads the same stubbed rows, so assert on the block the
        # headline is derived from rather than on the stub's fan-out.
        assert out["unacknowledged_critical"] == 1
