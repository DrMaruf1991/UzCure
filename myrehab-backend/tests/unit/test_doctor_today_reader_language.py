"""Doctor Today speaks the reader's language (workstream N, LIVE preview 2026-10-09).

THE DEFECT (reproduced LIVE on preview, engine e6fb709 + host d46ba5a1, web
7224aeee): a doctor reading ru, uz or uz-Cyrl saw "A plan is ready for review: 2
possible acute conditions awaiting your activation decision. Approve before
delivery." and "You have 22 important alerts: 22 plan approval." on Today.
`_item_from_notification` returned the row's stored `title` and `reason or body`,
which the router renders ONCE, in English, at emission (notification_router.py).
Every one of those rows carries `template_key` + `template_params` (preview 44 of
44 doctor rows, staging 4 of 4), and `render()` holds all four languages; the
bell and the notifications page already render at read time - Today did not.

The invariant: a templated notification is shown in the reader's language,
rendered when it is read; only an untemplated row (legacy literal) is shown as
stored. The reader's language is the request's Accept-Language when it names a
supported language, otherwise the user's stored preference.
"""

from datetime import timedelta
from types import SimpleNamespace

import pytest

from app.services.doctor_today import _item_from_notification
from app.services.notification_reading import reader_language
from app.services.notification_templates import render
from app.services.notification_surfaces import ACTION_REQUIRED


def _cyrillic(text: str) -> bool:
    return any("Ѐ" <= ch <= "ӿ" for ch in text)


def _row(now, **kw):
    base = dict(
        id=7, patient_id=5, notification_type="plan_requires_review",
        template_key="plan_requires_review",
        template_params={"escalation_codes": [{"code": "acute_activation_review", "count": 2},
                                              {"code": "plan_self_check_failed", "count": 1}]},
        title="Plan needs your review",
        body="A plan is ready for review: 2 possible acute conditions awaiting your activation "
             "decision; 1 plan self-check findings. Approve before delivery.",
        reason=None, priority="high", actionability=ACTION_REQUIRED, category="needs_action",
        created_at=now - timedelta(hours=1), acknowledged_at=None, escalation_level=0,
        deep_link=None, reference_type="plan_job", reference_id=1, is_resolved=False, read_at=None,
    )
    base.update(kw)
    return SimpleNamespace(**base)


@pytest.mark.parametrize("lang", ["ru", "uz", "uz-cyrl"])
def test_a_templated_notification_is_shown_in_the_readers_language(now_utc, lang):
    row = _row(now_utc)
    item = _item_from_notification(row, lang)
    title, body = render(row.template_key, lang, row.template_params,
                         fallback_title=row.title, fallback_body=row.body)
    assert (item["title"], item["reason"]) == (title, body)
    assert item["title"] != row.title and item["reason"] != row.body, "the stored English reached the reader"
    if lang == "uz-cyrl":
        assert _cyrillic(item["title"]) and _cyrillic(item["reason"])


@pytest.mark.parametrize("key,params", [
    ("tier2_digest_summary", {"count": 22, "events": {"plan_pending_approval": 22}}),
    ("plan_pending_ai_approval", {}),
])
def test_every_templated_today_row_follows_the_reader(now_utc, key, params):
    row = _row(now_utc, notification_type=key, template_key=key, template_params=params,
               title="English stored title", body="English stored body")
    for lang in ("en", "ru", "uz", "uz-cyrl"):
        expected = render(key, lang, params, fallback_title=row.title, fallback_body=row.body)
        item = _item_from_notification(row, lang)
        assert (item["title"], item["reason"]) == expected, lang


def test_an_untemplated_row_is_shown_as_stored(now_utc):
    row = _row(now_utc, template_key=None, template_params=None, title="Written by a person",
               body="As written", reason=None)
    item = _item_from_notification(row, "ru")
    assert (item["title"], item["reason"]) == ("Written by a person", "As written")


@pytest.mark.parametrize("header,stored,expected", [
    ("uz-Cyrl", "en", "uz-cyrl"),
    ("ru-RU,ru;q=0.9", "uz", "ru"),
    ("uz", "ru", "uz"),
    (None, "ru", "ru"),
    ("", "uz", "uz"),
    ("de-DE", "ru", "ru"),
])
def test_the_reader_language_is_the_header_else_the_stored_preference(header, stored, expected):
    db = SimpleNamespace(query=lambda *a, **k: SimpleNamespace(
        filter=lambda *a, **k: SimpleNamespace(scalar=lambda: stored)))
    assert reader_language(db, 3, header) == expected


# --- the same rule, every reader of a stored notification ----------------------

def _templated(**kw):
    base = dict(id=11, user_id=3, patient_id=41, notification_type="plan_requires_review",
                template_key="plan_requires_review",
                template_params={"escalation_codes": [{"code": "acute_activation_review", "count": 1}],
                                 "patient_id": 41, "alert_group": "g", "alert_severity": "high"},
                title="Plan needs your review",
                body="A plan is ready for review: 1 possible acute conditions awaiting your "
                     "activation decision. Approve before delivery.",
                priority="high", reference_type="plan_job", reference_id=1, read_at=None,
                acknowledged_at=None, is_resolved=False, created_at=None)
    base.update(kw)
    return SimpleNamespace(**base)


@pytest.mark.parametrize("lang", ["ru", "uz", "uz-cyrl"])
def test_the_generic_notification_list_renders_for_the_reader(monkeypatch, lang):
    """GET /notifications/ (the nurse's alerts page and bell) returned the stored English."""
    from app.api.endpoints import notifications as endpoint
    from app.services import patient_education_authority as authority

    monkeypatch.setattr(authority, "reviewed_notification_text", lambda *a, **k: None)
    row = _templated()
    item = endpoint._serialize(row, object(), lang)
    assert (item.title, item.body) == render(row.template_key, lang, row.template_params,
                                             fallback_title=row.title, fallback_body=row.body)
    assert item.body != row.body


@pytest.mark.parametrize("lang", ["ru", "uz", "uz-cyrl"])
def test_the_territorial_alert_queue_renders_for_the_reader(lang):
    from app.api.endpoints.territory import _alert_response_items

    row = _templated(notification_type="patient_reported_concern")
    items = _alert_response_items([{"patient_id": 41, "patient_name": "P", "access_basis": "x"}], [row], lang)
    assert items[0]["message"] == render(row.template_key, lang, row.template_params,
                                         fallback_title=row.title, fallback_body=row.body)[1]
    assert items[0]["message"] != row.body
