"""The persisted plan language must survive the write, for EVERY PlanLanguage.

`rehab_plans.output_language` is the value every later reader keys off — the
composer's structural labels, the patient app, and the localized safety/review
tables in domain/entities.py and application/safety_check.py, all of which are
keyed by the exact code ("en"/"ru"/"uz"/"uz-cyrl").

`_resolve_output_language` truncated its return to 5 characters, a leftover from
when the column was VARCHAR(5). Migration v614 widened it to VARCHAR(10), but the
truncation stayed. "uz-cyrl" is the ONLY supported code longer than 5 characters,
so it is the only one that was corrupted -- silently, into "uz-cy", which is not a
member of PlanLanguage and misses every localization table by exact-key lookup.

This test is written over the whole enum rather than the one broken case, so a
future language code longer than five characters cannot regress the same way.
"""

from __future__ import annotations

import pytest

from app.features.plan_generation.domain import PlanLanguage
from app.features.plan_generation.infrastructure.plan_writer import SqlPlanWriter


class _FakeQuery:
    def __init__(self, row):
        self._row = row

    def filter(self, *a, **k):
        return self

    def first(self):
        return self._row


class _FakeDB:
    """Returns a one-tuple row holding the job's decrypted request_payload."""

    def __init__(self, payload):
        self._payload = payload

    def query(self, *a, **k):
        return _FakeQuery((self._payload,) if self._payload is not None else None)


def _resolve(payload):
    return SqlPlanWriter(_FakeDB(payload))._resolve_output_language(job_id="job-1")


@pytest.mark.parametrize("lang", list(PlanLanguage))
def test_every_plan_language_round_trips_unmangled(lang):
    """The stored code must be exactly what the job requested."""
    assert _resolve({"output_language": lang.value}) == lang.value


def test_uzbek_cyrillic_is_not_truncated():
    """The specific regression: 'uz-cyrl' must not be stored as 'uz-cy'."""
    stored = _resolve({"output_language": "uz-cyrl"})
    assert stored == "uz-cyrl"
    assert stored != "uz-cy"


def test_stored_value_is_always_a_valid_plan_language():
    """Whatever is persisted must map back to the SAME enum member.

    A truncated code still *parses* -- PlanLanguage.from_str falls back to UZ for
    anything unrecognised -- so round-tripping through from_str is what actually
    catches the corruption: 'uz-cy' comes back as UZ (Latin), silently changing
    the patient's script.
    """
    for lang in PlanLanguage:
        stored = _resolve({"output_language": lang.value})
        assert PlanLanguage.from_str(stored) is lang


def test_missing_or_empty_language_falls_back_to_uz():
    assert _resolve({}) == "uz"
    assert _resolve({"output_language": ""}) == "uz"
    assert _resolve(None) == "uz"


def test_fallback_is_itself_a_valid_plan_language():
    assert _resolve({}) in {lang.value for lang in PlanLanguage}
