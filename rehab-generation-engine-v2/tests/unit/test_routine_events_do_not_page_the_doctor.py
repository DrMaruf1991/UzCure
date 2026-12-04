"""EVENT EXISTS != NOTIFICATION REQUIRED.

Two endpoints notified the doctor on EVERY patient submission:

  patient_vitals.py    notify("vitals_submitted")   gated only on role=="patient"
  patient_symptoms.py  notify("symptom_submitted")  gated on nothing at all

Both rules are target=doctor, tier=2, surface=review — so a perfectly normal
blood pressure and a mild, expected symptom each became an entry in the doctor's
REVIEW QUEUE. Sixty routine readings a day is sixty entries to dismiss, which is
the exact mechanism of alarm fatigue the rest of the notification design exists
to prevent.

Since 2026-10-01 (owner decision) a vitals reading notifies nobody at all: a
plan no longer prescribes home-monitoring bounds, so there is nothing to judge a
reading against and no breach path; the doctor reads the vitals history.

Nothing about persistence changed: every reading and every symptom is still
stored, still syncs to the daily log, still trends, and still creates an adverse
event where one is warranted.
"""

from __future__ import annotations

import pathlib
import re

_EP = pathlib.Path(__file__).resolve().parents[2] / "app" / "api" / "endpoints"


def test_a_vitals_reading_pages_nobody():
    """Owner decision 1 (2026-10-01): a plan prescribes no home-monitoring
    bounds any more, so a reading is stored and judged against nothing. No
    breach alert, no `vitals_submitted` review-queue entry for a routine
    reading; the doctor reads the vitals history instead."""
    src = (_EP / "patient_vitals.py").read_text(encoding="utf-8")
    assert "vitals_submitted" not in src
    assert "notify_breaches" not in src
    assert "notify(" not in src


def test_a_symptom_report_is_still_gated_not_fired_on_every_log():
    """The ping must remain conditional -- only the threshold moved.

    It is now MODERATE and above (or a high self-reported pain score),
    rather than severe-only. A mild fatigue log still pages nobody. The
    point of this test is that the notification stays behind a predicate at
    all, so a future edit cannot quietly make it unconditional again.
    """
    src = (_EP / "patient_symptoms.py").read_text(encoding="utf-8")
    block = re.search(
        # The notice goes through care_team_notice (the patient is told its outcome).
        r'if _notify_doctor:\s*\n\s*care_team = notify_care_team\(\s*\n\s*db,\s*\n\s*"symptom_submitted"',
        src,
    )
    assert block, (
        "the doctor-facing symptom notification must stay behind a "
        "predicate, not fire on every log"
    )


def test_the_notification_band_is_wider_than_the_adverse_event_band():
    """These are two different clinical questions and must not share a line.

    The gate originally reused `should_create_event` -- the ADVERSE EVENT
    threshold. Because `_normalize_symptom_type` maps anything unrecognised to
    "other", that silenced exactly the three types it recognises (pain, fatigue,
    swelling) at mild AND MODERATE. Moderate swelling is how a post-operative
    DVT presents, and a moderate report with a self-scored pain of 10 was silent
    because the score played no part at all.

    The adverse-event predicate is still reused as one input; it is no longer
    the whole test.
    """
    src = (_EP / "patient_symptoms.py").read_text(encoding="utf-8")
    gate = src[src.index("_notify_doctor = ") : src.index("if _notify_doctor:")]
    assert "should_create_event" in gate
    assert '"moderate"' in gate
    assert "pain_score" in gate


def test_volume_is_handled_by_bundling_not_by_silence():
    """The bundler groups a doctor's stream by template_params["patient_id"].

    The high-volume stream omitted it, so every report arrived as its own
    ungroupable row -- and the response to that volume was to suppress the
    notification, which is how a real deterioration gets lost. The key is now
    supplied, so volume is managed where it should be.
    """
    src = (_EP / "patient_symptoms.py").read_text(encoding="utf-8")
    assert '"patient_id": patient.id' in src, "patient_symptoms.py cannot be bundled"


def test_persistence_is_untouched_by_the_gate():
    """A silenced notification must never mean a dropped record."""
    vitals = (_EP / "patient_vitals.py").read_text(encoding="utf-8")
    symptoms = (_EP / "patient_symptoms.py").read_text(encoding="utf-8")
    assert "db.add(vital)" in vitals and "db.commit()" in vitals
    assert "db.commit()" in symptoms and "db.refresh(log)" in symptoms
