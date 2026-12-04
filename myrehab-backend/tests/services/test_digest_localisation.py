"""Doctors were pushed Uzbek digests regardless of the language they read.

`_build_digest_summary` hardcoded "Ertalabki digest" / "{n} ta eslatma" and
sent it to every doctor twice a day, while the app around it was correctly
translated. `users.preferred_language` already existed for exactly this — its
own model comment says "Chrome + notification language ... so push
notifications match in-app language" — and the digest never read it.

Also covered: the third daily slot (midday), which the requirement asks for and
which needs its own per-doctor time or the cron firing delivers to everyone at
once.
"""

from datetime import time

import pytest

from app.services.notification_jobs import (
    _DIGEST_STRINGS,
    _build_digest_summary,
    _digest_lang,
)

SLOTS = ("morning", "midday", "evening")
LANGS = ("en", "ru", "uz")


class _Row:
    def __init__(self, tier, title="Something happened"):
        self.tier = tier
        self.title = title


ROWS = [_Row(3, "Patient missed 3 sessions"), _Row(4, "New ESC guideline")]


class TestLanguageResolution:
    @pytest.mark.parametrize(
        "raw,expected",
        [
            ("en", "en"),
            ("ru", "ru"),
            ("uz", "uz"),
            # region- and script-tagged forms the frontend actually stores
            ("ru-RU", "ru"),
            ("en-GB", "en"),
            ("uz-Cyrl", "uz"),
            ("ru_RU", "ru"),
            ("EN", "en"),
            ("  ru  ", "ru"),
        ],
    )
    def test_tagged_locales_resolve_to_their_base(self, raw, expected):
        assert _digest_lang(raw) == expected

    @pytest.mark.parametrize("raw", [None, "", "   ", "de", "fr-FR", "klingon"])
    def test_unknown_or_missing_falls_back_to_uzbek(self, raw):
        """Uzbek is what every doctor got before this change.

        Defaulting anywhere else would silently switch the language of live
        notifications for doctors who never set a preference.
        """
        assert _digest_lang(raw) == "uz"


class TestSummaryIsInTheDoctorsLanguage:
    @pytest.mark.parametrize("slot", SLOTS)
    @pytest.mark.parametrize("lang", LANGS)
    def test_every_slot_and_language_produces_a_title(self, slot, lang):
        title, body = _build_digest_summary(ROWS, slot, lang)
        assert title and title.strip()
        assert body and body.strip()

    def test_english_doctor_gets_english(self):
        title, body = _build_digest_summary(ROWS, "morning", "en")
        assert title == "Morning digest"
        assert "1 reminders" in body and "1 new materials" in body
        assert "eslatma" not in body and "ta " not in body

    def test_russian_doctor_gets_russian(self):
        title, body = _build_digest_summary(ROWS, "evening", "ru-RU")
        assert title == "Вечерняя сводка"
        assert "напоминаний" in body
        assert "digest" not in title.lower()

    def test_uzbek_doctor_still_gets_uzbek(self):
        title, body = _build_digest_summary(ROWS, "morning", "uz")
        assert title == "Ertalabki digest"
        assert "ta eslatma" in body

    def test_the_three_languages_are_genuinely_different(self):
        """Without this, a fallback to one language passes every test above."""
        for slot in SLOTS:
            titles = {lang: _build_digest_summary(ROWS, slot, lang)[0] for lang in LANGS}
            assert len(set(titles.values())) == 3, (slot, titles)

    def test_midday_is_not_silently_the_morning_string(self):
        for lang in LANGS:
            morning = _build_digest_summary(ROWS, "morning", lang)[0]
            midday = _build_digest_summary(ROWS, "midday", lang)[0]
            assert morning != midday, lang

    def test_russian_title_is_cyrillic(self):
        for slot in SLOTS:
            assert any("Ѐ" <= ch <= "ӿ" for ch in _build_digest_summary(ROWS, slot, "ru")[0]), slot

    def test_item_preview_is_included_and_capped(self):
        rows = [_Row(3, "x" * 200), _Row(3, "y" * 200), _Row(3, "z" * 200)]
        _title, body = _build_digest_summary(rows, "midday", "en")
        assert body.count("•") == 2  # only the first two are previewed
        assert "x" * 65 not in body  # each title truncated to 64

    def test_no_rows_still_returns_a_usable_title(self):
        title, body = _build_digest_summary([], "midday", "ru")
        assert title
        assert body == ""


class TestCatalogueShape:
    def test_every_language_defines_every_slot(self):
        for lang in LANGS:
            for slot in SLOTS:
                assert _DIGEST_STRINGS[lang][slot].strip(), (lang, slot)

    def test_every_language_defines_both_counters(self):
        for lang in LANGS:
            for key in ("reminders", "materials"):
                assert "{n}" in _DIGEST_STRINGS[lang][key], (lang, key)

    def test_no_language_shares_a_slot_label_with_another(self):
        for slot in SLOTS:
            labels = [_DIGEST_STRINGS[lang][slot] for lang in LANGS]
            assert len(set(labels)) == len(labels), slot


class TestMiddaySlotIsWired:
    def test_preference_model_carries_a_midday_time(self):
        from app.models.notification import NotificationPreference

        col = NotificationPreference.__table__.columns.get("digest_midday_time")
        assert col is not None, "v1055 column missing from the model"
        assert col.nullable is False, "a nullable midday time makes the dispatcher skip it"
        assert col.default.arg == time(13, 0)

    def test_all_three_dispatchers_exist(self):
        import app.services.notification_jobs as nj

        for slot in SLOTS:
            assert hasattr(nj, f"doctor_digest_{slot}_dispatcher_job"), slot

    def test_scheduler_registers_three_digest_jobs(self):
        import inspect

        import app.services.background_scheduler as bs

        src = inspect.getsource(bs)
        for slot in SLOTS:
            assert f'id="doctor_digest_{slot}_dispatcher"' in src, slot
