"""S10: MyHub content names the script it is served in; nothing is transliterated at runtime.

Staging 2026-10-11 (staging-probes/S10/before.txt): GET
/api/doctor/education/journal-feed with Accept-Language uz-Cyrl - what the web
sends for a Cyrillic reader - answered `title_uz` in Latin and named no locale,
so the web presented Latin as the reader's Cyrillic.

92be393d converted the text to Cyrillic at request time; the owner ruled runtime
transliteration a defect (F-06, engine test_fixed_copy_is_written_in_uzbek_cyrillic):
Cyrillic is written, never derived. The journal stores no written Cyrillic, so the
server states the truth: `served_locale` is the script served ("uz" Latin for a
uz-Cyrl reader) and `requested_locale` what was asked; the texts are returned as
written, byte for byte.
"""

from __future__ import annotations

from datetime import datetime, timezone
from types import SimpleNamespace

import pytest
from starlette.requests import Request

from app.api.endpoints import doctor_education

STORED = dict(
    id=32,
    doctor_id=11,
    created_at=datetime(2026, 10, 10, tzinfo=timezone.utc),
    title="Physical therapy in axillary web syndrome after breast cancer",
    title_uz="Ko'krak bezi saratonidan keyingi aksillyar tortma sindromida jismoniy terapiya",
    title_ru="Физическая терапия при синдроме аксиллярной сети",
    summary_html_uz='<p>Tadqiqot <b>MRI</b> bilan, PMID 41234567, <a href="https://doi.org/10.1000/x1">manba</a> &amp; xulosa.</p>',
    clinical_bottom_line_uz="Mashqlar og'riqni kamaytiradi.",
)


def _request(language: str | None) -> Request:
    headers = [(b"accept-language", language.encode())] if language else []
    return Request({"type": "http", "method": "GET", "path": "/", "headers": headers})


@pytest.fixture
def feed(monkeypatch):
    monkeypatch.setattr(
        doctor_education,
        "_require_scope",
        lambda db, current_user: SimpleNamespace(doctor=SimpleNamespace(id=11, country=None)),
    )
    monkeypatch.setattr(
        doctor_education,
        "get_doctor_journal_feed_with_pipeline",
        lambda *a, **k: [SimpleNamespace(**STORED)],
    )
    # No stored preference: the header decides.
    monkeypatch.setattr(
        doctor_education,
        "reader_language",
        lambda db, user_id, header: (header or "uz").split(",")[0],
        raising=False,
    )

    def call(language):
        return doctor_education.fetch_journal_feed(
            request=_request(language),
            specialty=None,
            limit=8,
            db=None,
            current_user=SimpleNamespace(id=7, role="doctor"),
            clinic_id=1,
        )

    return call


def test_a_cyrillic_reader_is_told_the_text_is_latin_and_nothing_is_converted(feed, monkeypatch):
    from app.core import uzbek_translit

    def converted(text):
        raise AssertionError(f"transliterated at runtime: {text!r}")

    monkeypatch.setattr(uzbek_translit, "latin_to_cyrillic", converted)
    (item,) = feed("uz-Cyrl")
    assert item["requested_locale"] == "uz-Cyrl"
    assert item["served_locale"] == "uz"
    assert item["title_uz"] == STORED["title_uz"]
    assert item["summary_html_uz"] == STORED["summary_html_uz"]
    assert item["clinical_bottom_line_uz"] == STORED["clinical_bottom_line_uz"]


@pytest.mark.parametrize("language, locale", [("uz", "uz"), ("ru", "ru"), ("en", "en")])
def test_other_readers_receive_the_stored_text(feed, language, locale):
    (item,) = feed(language)
    assert item["served_locale"] == locale and item["requested_locale"] == locale
    assert item["title_uz"] == STORED["title_uz"]
    assert item["summary_html_uz"] == STORED["summary_html_uz"]
    assert item["title_ru"] == STORED["title_ru"]
