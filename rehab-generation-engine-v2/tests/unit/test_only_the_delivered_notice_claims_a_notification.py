"""No notice template claims that someone was notified, except the delivered outcome.

A template is rendered for rows written long ago as well as new ones, so its text
may state only what every emitter knew when it wrote the row. The one exception
is ``care_team_notice_delivered``, chosen by the host's care_team_notice only
when the router reported a delivery (host tests/unit/
test_patient_notice_claims_are_derived.py guards the choice). 2026-10-08:
``adverse_event_acknowledged`` still said "Your doctor was notified" after the
rule-guard rewrite of the other three patient notices.
"""
import re

from app.services.notification_templates import TEMPLATES

CLAIM = re.compile(
    r"\bnotified\b|уведомл[её]н[аы]?\b|получил[аи]? информацию|xabardor(?: qilin|\.)|хабардор(?: қилин|\.)", re.IGNORECASE
)
ALLOWED = {"care_team_notice_delivered"}


def test_only_the_delivered_outcome_claims_a_notification():
    claims = sorted(
        f"{key}.{part}[{lang}]: {text}"
        for key, block in TEMPLATES.items() if key not in ALLOWED
        for part, texts in block.items() if isinstance(texts, dict)
        for lang, text in texts.items() if CLAIM.search(text or "")
    )
    assert claims == []
