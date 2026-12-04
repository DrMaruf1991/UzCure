"""Storing a patient as uz-cyrl must not silently mute their content.

Allowing "uz-cyrl" on `patients.primary_language` (so an Uzbek-Cyrillic patient
gets Cyrillic plans by default) opened a second-order risk: every consumer that
fed the RAW stored code into a table keyed by base locale would suddenly match
nothing.

The dangerous ones are the DB-backed evidence-base lookups in
`services/notification_jobs.py`, which do `if not messages: continue` — a miss is
not an error, it is SILENCE. The patient simply stops receiving education /
fear-reassurance notifications, with nothing in the logs.

Those call sites now normalize to the base UI locale first. This test locks the
invariant for the whole storable set rather than for uz-cyrl alone.
"""

from __future__ import annotations

import pytest

from app.core.language_utils import (
    SUPPORTED_LANGUAGES,
    STORABLE_LANGUAGE_CODES,
    normalize_language,
)
from app.core.messages import MessageKey, get_message


@pytest.mark.parametrize("code", STORABLE_LANGUAGE_CODES)
def test_every_storable_code_normalizes_into_a_real_content_locale(code):
    """A stored patient language must always land on a locale content is keyed by."""
    assert normalize_language(code) in SUPPORTED_LANGUAGES


def test_uz_cyrl_resolves_to_the_uzbek_content_locale():
    assert normalize_language("uz-cyrl") == "uz"


@pytest.mark.parametrize("code", STORABLE_LANGUAGE_CODES)
def test_static_message_table_returns_real_text_for_every_storable_code(code):
    """`get_message` slices to 2 chars, so it already tolerates 'uz-cyrl' — pin it.

    If that slice is ever replaced with an exact lookup, an uz-cyrl patient would
    silently receive the English fallback for every SMS/notification string.
    """
    msg = get_message(MessageKey.PATIENT_NOT_FOUND, lang=code)
    assert isinstance(msg, str) and msg
    assert msg != MessageKey.PATIENT_NOT_FOUND  # not the raw key echoed back


@pytest.mark.parametrize("slot", ["midday", "evening"])
@pytest.mark.parametrize("language", ["en", "ru", "uz"])
def test_authorized_card_delivery_uses_the_recorded_language(monkeypatch, slot, language):
    import asyncio
    from types import SimpleNamespace
    from unittest.mock import AsyncMock, MagicMock
    from app.services import notification_jobs as jobs

    db = MagicMock()
    patient = SimpleNamespace(id=42, primary_language=language)
    card = SimpleNamespace(id=7, title_en="English title", content_en="English body",
        title_ru="Russian title", content_ru="Russian body", title_uz="Uzbek title", content_uz="Uzbek body")
    monkeypatch.setattr(jobs, "SessionLocal", lambda: db)
    monkeypatch.setattr(jobs, "_active_current_plans", lambda db: [SimpleNamespace(patient_id=42)])
    # This fixture is already authorized. Authority, missing-script and patient
    # ownership are tested independently by test_patient_education_authority.
    monkeypatch.setattr(jobs, "_unread_card_for", lambda *args: (patient, card))
    async def run_read(db, fn): return fn()
    async def run_call(fn, *args, **kwargs): return fn(*args, **kwargs)
    monkeypatch.setattr(jobs, "db_in_thread_released", run_read)
    monkeypatch.setattr(jobs, "db_in_thread", run_call)
    notify = AsyncMock()
    monkeypatch.setattr(jobs, "notify_async", notify)
    asyncio.run(getattr(jobs, f"patient_education_{slot}_delivery_job")())
    notify.assert_awaited_once()
    args = notify.await_args.kwargs
    assert args["patient_id"] == 42 and args["reference_id"] == 7
    assert args["title"] == getattr(card, f"title_{language}")
    assert args["body"] == getattr(card, f"content_{language}")


@pytest.mark.parametrize("slot", ["midday", "evening"])
def test_unavailable_or_unauthorized_card_is_not_dispatched(monkeypatch, slot):
    import asyncio
    from types import SimpleNamespace
    from unittest.mock import AsyncMock, MagicMock
    from app.services import notification_jobs as jobs
    db = MagicMock()
    monkeypatch.setattr(jobs, "SessionLocal", lambda: db)
    monkeypatch.setattr(jobs, "_active_current_plans", lambda db: [SimpleNamespace(patient_id=42)])
    monkeypatch.setattr(jobs, "_unread_card_for", lambda *args: None)
    async def run_read(db, fn): return fn()
    async def run_call(fn, *args, **kwargs): return fn(*args, **kwargs)
    monkeypatch.setattr(jobs, "db_in_thread_released", run_read)
    monkeypatch.setattr(jobs, "db_in_thread", run_call)
    notify = AsyncMock()
    monkeypatch.setattr(jobs, "notify_async", notify)
    asyncio.run(getattr(jobs, f"patient_education_{slot}_delivery_job")())
    notify.assert_not_awaited()
