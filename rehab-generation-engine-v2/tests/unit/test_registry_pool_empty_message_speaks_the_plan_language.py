"""Ledger C2-3: the "no matching exercise" message reaches the doctor in the
plan's own language and script.

`SourcesMixin._registry_pool_empty` folds the language to its two-letter family
(`.split("-")[0]`, application/pipeline/sources.py:403) and
`_REGISTRY_POOL_EMPTY_MESSAGES` (application/pipeline/registry_binding.py:61)
has no uz-Cyrl entry, so an Uzbek-Cyrillic doctor reads Uzbek Latin.

Fixed on fix/ledger-prompts-verifier: the table is keyed by the language code
and carries uz-Cyrl; the strict xfail is now a passing test.
"""

from __future__ import annotations

import re

import pytest

from app.features.plan_generation.application.pipeline.sources import SourcesMixin

_CYRILLIC = re.compile(r"[Ѐ-ӿ]")


@pytest.mark.parametrize("language", ["en", "ru", "uz"])
def test_each_delivered_language_has_its_message(language):
    message = SourcesMixin._registry_pool_empty(language)["message"]
    assert message.strip()


def test_an_uzbek_cyrillic_doctor_reads_cyrillic():
    message = SourcesMixin._registry_pool_empty("uz-cyrl")["message"]
    assert _CYRILLIC.search(message)
    # And it is Uzbek, not Russian: ы/щ are not in the Uzbek Cyrillic alphabet.
    assert not re.search(r"[ыщ]", message)
