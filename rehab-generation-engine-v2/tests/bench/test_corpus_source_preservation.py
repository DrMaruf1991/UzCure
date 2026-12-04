"""SOURCE-PRESERVATION ACCEPTANCE on the original clinical corpus.

Every one of the 16 corpus files (four cases, four languages) opens with a
patient-label line, e.g. "Patient: female, 78 years old. Right-handed. Widowed,
lives alone in a ground-floor apartment; daughter visits daily." Until 3 Oct
2026 everything after the demographics reached every model call as "[NAME]".
Here the doctor confirms the exact line holds no identifier, and the line must
reach all three calls verbatim, with no withholding notice.

The corpus files are read as written and never edited. The legacy-withholding
path (the doctor generates without the line) is the one the committed baselines
measure: test_candidate_corpus_baseline.py and test_four_language_corpus.py.
This file pins the contrast between the two on the same input.
"""
from __future__ import annotations

import asyncio
import json  # request bodies are captured as JSON text

import pytest

from app.core.phi_deid import ambiguous_patient_label_line_texts
from tests.bench import candidate_hooks
from tests.bench.candidate import run_case
from tests.bench.candidate_corpus import corpus_cases

CASES = corpus_cases()


def _capture():
    seen: list[str] = []

    def wrap(hook):
        def recorded(request, value):
            seen.append(json.dumps([request.system, request.user_message], ensure_ascii=False))
            return hook(request, value)
        return recorded

    return seen, {stage: wrap(hook) for stage, hook in candidate_hooks.HOOKS.items()}


def test_the_corpus_is_the_original_sixteen_files():
    assert len(CASES) == 16
    for case_id, _language, text in CASES:
        assert len(ambiguous_patient_label_line_texts(text)) == 1, case_id


@pytest.mark.parametrize("case_id,language,text", CASES, ids=[case[0] for case in CASES])
def test_a_confirmed_label_line_reaches_every_call_verbatim(case_id, language, text):
    ((_, line),) = ambiguous_patient_label_line_texts(text)
    seen, hooks = _capture()
    run = asyncio.run(run_case(case_id=case_id, case_text=text, language=language, hooks=hooks, label_lines="release"))
    assert run.failure is None, run.failure
    assert len(seen) >= 3
    assert '"' not in line and "\\" not in line  # so a substring check is exact
    for body in seen[:3]:
        assert line in body
        assert "source_preparation_redactions" not in body


@pytest.mark.parametrize("case_id,language,text", CASES[:4], ids=[case[0] for case in CASES[:4]])
def test_the_legacy_path_still_withholds_the_same_line(case_id, language, text):
    ((_, line),) = ambiguous_patient_label_line_texts(text)
    seen, hooks = _capture()
    run = asyncio.run(run_case(case_id=case_id, case_text=text, language=language, hooks=hooks, label_lines="withhold"))
    assert run.failure is None, run.failure
    for body in seen[:3]:
        assert line not in body
        assert "source_preparation_redactions" in body
