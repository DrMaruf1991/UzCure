"""EV-4 / EV-5 / C1-1: every disclosed evidence gap reaches the doctor in the
plan's language, as a decision with its own identity."""
import re

import pytest

from app.features.plan_generation.application.candidate_pipeline import EVIDENCE_GAP_FINDINGS
from app.features.plan_generation.application.candidate_runner import c4_findings

CYRILLIC = re.compile(r"[Ѐ-ӿ]")


@pytest.mark.parametrize("kind", sorted(EVIDENCE_GAP_FINDINGS))
def test_each_gap_finding_is_localized_in_four_languages(kind):
    finding = {"kind": kind, "outcome": "DOCTOR_ATTENTION", "detail": "English forensic detail",
               "paths": ["q-1"], "subjects": {"q-1": {"text": "gait training — stroke", "source": "evidence"}}}
    details = {}
    for language in ("en", "ru", "uz", "uz-Cyrl"):
        rows = c4_findings([finding], language)
        assert len(rows) == 1
        row = rows[0]
        assert row.code == kind.upper()
        assert row.subject == "gait training — stroke"
        details[language] = row.detail
    assert len(set(details.values())) == 4
    assert not CYRILLIC.search(details["en"]) and not CYRILLIC.search(details["uz"])
    assert CYRILLIC.search(details["ru"]) and CYRILLIC.search(details["uz-Cyrl"])
    assert "English forensic detail" not in details.values()
