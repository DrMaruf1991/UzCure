"""DPB-11: a teach-back misunderstanding reaches the care team.

(Its first half, the medication teach-back check provisioned at delivery, is gone: F-05 removed the
generic "new painkiller" quiz, a fixed clinical item no plan stated. See
tests/features/plan_generation/test_no_hardcoded_clinical_knowledge_guard.py.)

_signal_care_team emitted `patient_teach_back_misunderstood`, which ROUTING_RULES did not name:
   the "general" rule (target patient) sent the care-team signal to the PATIENT, and the template
   `teach_back_misunderstood` did not exist, so the title was the raw key. It still stamped
   `care_team_signalled_at`. The event now routes to the treating doctor in four languages, and the
   stamp is written only when a row for a doctor was staged.
"""
from __future__ import annotations

from datetime import datetime

import pytest

from app.services import teach_back as tb
from app.services.notification_router import ROUTING_RULES
from app.services.notification_templates import TEMPLATES, render


def test_the_misunderstanding_signal_is_routed_to_the_doctor():
    rule = ROUTING_RULES.get("patient_teach_back_misunderstood")
    assert rule is not None and rule["target"] == "doctor"


@pytest.mark.parametrize("lang", ["en", "ru", "uz", "uz-cyrl"])
def test_the_signal_reads_in_every_language(lang):
    assert "teach_back_misunderstood" in TEMPLATES
    title, body = render("teach_back_misunderstood", lang, {"attempts": 2, "patient_id": 5})
    assert title and title != "teach_back_misunderstood"
    assert "{" not in title + body and "2" in body
    if lang == "uz-cyrl":
        assert TEMPLATES["teach_back_misunderstood"]["title"].get("uz-Cyrl"), "authored Cyrillic"
        assert not any("a" <= ch.lower() <= "z" for ch in title + body)


def test_the_stamp_is_written_only_when_a_doctor_row_was_staged(monkeypatch):
    import app.services.notification_router as router

    check = type("Check", (), {"care_team_signalled_at": None, "patient_id": 5, "topic": "medication_change",
                                "reference_type": "rehab_plan", "reference_id": 41, "attempts": 2})()
    monkeypatch.setattr(router, "notify", lambda db, *a, **k: {"errors": [], "channels_succeeded": []})
    tb._signal_care_team(object(), check)
    assert check.care_team_signalled_at is None, "stamped although nobody was told"
    monkeypatch.setattr(router, "notify", lambda db, *a, **k: {"errors": [], "channels_succeeded": ["db_notification"]})
    tb._signal_care_team(object(), check)
    assert isinstance(check.care_team_signalled_at, datetime)
