"""C8-7: PMIDs and interaction sources are served, and the code said they were stripped.

`GeneratedPlan.to_api_dict` keeps every recommendation's PMIDs and each drug
interaction's `source` on purpose: the doctor reviews the evidence behind each
item and the trusted tier of each interaction. Comments and docstrings in
domain/entities.py (module docstring, MedicationScheduleEntry, DrugInteraction,
Supplement, exercise_provenance) and jobs/worker._outcome_to_result said those
fields were "stripped from the public API". A reader auditing what the API
serves was told the opposite of what it serves.

The withheld set now has one source, `entities.API_WITHHELD_EXERCISE_FIELDS`.
These tests hold the behaviour, and hold that no comment says a served field is
stripped.
"""

from __future__ import annotations

import io
import re
import tokenize
from pathlib import Path
from types import SimpleNamespace

from app.features.plan_generation.domain import entities

ROOT = Path(entities.__file__).resolve().parents[1]
_KEPT = re.compile(r"evidence_pmids|PMIDs?\b|DrugInteraction\.source|`source`")
_CLAIM = re.compile(r"strip", re.IGNORECASE)
_SAYS_KEPT = re.compile(r"\bkept\b|\bKEPT\b|\bkeeps\b|\bserved\b")


def _texts(path: Path):
    """Each docstring and each run of consecutive comment lines, as one text."""
    source = path.read_text(encoding="utf-8")
    block: list[str] = []
    first = last = -2
    for token in tokenize.generate_tokens(io.StringIO(source).readline):
        if token.type == tokenize.COMMENT:
            if token.start[0] != last + 1 and block:
                yield first, " ".join(block)
                block = []
            if not block:
                first = token.start[0]
            block.append(token.string)
            last = token.start[0]
        elif token.type == tokenize.STRING and token.string.lstrip("rbuRBU").startswith(('"""', "'''")):
            yield token.start[0], token.string
    if block:
        yield first, " ".join(block)


def test_no_comment_says_a_served_field_is_stripped():
    offenders = []
    for path in (ROOT / "domain" / "entities.py", ROOT / "jobs" / "worker.py"):
        for line, text in _texts(path):
            if _CLAIM.search(text) and _KEPT.search(text) and not _SAYS_KEPT.search(text):
                offenders.append(f"{path.name}:{line}")
    assert offenders == []


def test_the_api_plan_withholds_exactly_the_declared_fields_and_keeps_evidence():
    exercise = entities.Exercise.model_validate(
        {
            "name": "Sit to stand",
            "sets": 2,
            "reps": "8",
            "frequency": "daily",
            "instructions": "Stand up from a chair and sit down slowly, with control.",
            "exercise_id": "R1",
            "ai_suggested": False,
            "need_id": "n1",
            "evidence_pmids": ["12345678"],
        }
    ).model_dump(mode="json")
    assert set(entities.API_WITHHELD_EXERCISE_FIELDS) <= set(exercise)
    interaction = entities.DrugInteraction(
        title="t", description="d", severity="OK",
        patient_fact_ids=["fact-02", "fact-03"], evidence_ids=["fdalabel:set:v1:drug_interactions"],
    ).model_dump(mode="json")
    raw = {"phases": [{"exercises": [exercise]}], "drug_interactions": [interaction]}

    api = entities.GeneratedPlan.to_api_dict(SimpleNamespace(model_dump=lambda **_: raw))

    served = api["phases"][0]["exercises"][0]
    assert set(served) == set(exercise) - set(entities.API_WITHHELD_EXERCISE_FIELDS)
    assert served["evidence_pmids"] == ["12345678"]
    # REWRITTEN (SAF-C, staging 2026-10-10 probe staging-probes/SAF-C): this asserted the
    # interaction's `source == "deterministic"` reached the doctor as the "trusted tier". No code
    # had produced that tier since alembic v1010 dropped the oracle tables (0 in 4/4 staging jobs),
    # and the product principle forbids an interaction table. What reaches the doctor now is what
    # the interaction rests on: the patient's medication facts and the retrieved evidence.
    assert "source" not in api["drug_interactions"][0]
    assert api["drug_interactions"][0]["patient_fact_ids"] == ["fact-02", "fact-03"]
    assert api["drug_interactions"][0]["evidence_ids"] == ["fdalabel:set:v1:drug_interactions"]
