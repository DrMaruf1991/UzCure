"""Registry safety metadata the registry never recorded is unknown, never "none".

Audit 2026-10-06 (P6 / D-1, measured on staging): `exercise_repo._row_to_registry`
mapped a NULL `contraindications` / `precautions` column to `[]`, and
`_candidate_row` (through `_stated_values`) drops an empty list. A row nobody ever
filled in (986 staging rows with all four clinical arrays empty) therefore reached
the author and the verifier exactly like a row whose registry entry lists no
contraindication, and 100 rows that store the placeholder `["None"]` reached them
as the stated fact "None".

The fix carries an explicit per-field recording state from the row to the model
and to the result:

  recorded       the row lists values (sent as before);
  recorded_none  the approved row stores an explicit empty list;
  not_recorded   NULL, or a list holding only null / blank / the placeholder
                 "None" (Python's spelling of null): unknown.

and names every delivered registry exercise whose safety metadata is not recorded
in a doctor-visible finding (REGISTRY_SAFETY_METADATA_NOT_RECORDED, four languages).
A data contract, not a clinical rule: no clinical word or threshold decides it.
"""

from __future__ import annotations

import json

import pytest

from app.features.plan_generation.application.candidate_runner import c4_findings
from app.features.plan_generation.application.review_localization import finding_detail
from app.features.plan_generation.infrastructure.exercise_repo import _row_to_registry
from app.models.exercise_library import ExerciseLibrary
from tests.bench import candidate_hooks, fixtures
from tests.unit.test_candidate_final_plan_contract import run
from tests.unit.test_registry_functional_coverage_boundaries import registry_db as registry_db, select

LANGUAGES = ("en", "ru", "uz", "uz-cyrl")
# The finding kind names which safety fields are not recorded (a persisted
# PlanFinding keeps only its code, so the code itself must say it).
FINDINGS = {
    ("contraindications", "precautions"): "registry_safety_metadata_not_recorded",
    ("contraindications",): "registry_contraindications_not_recorded",
    ("precautions",): "registry_precautions_not_recorded",
}
FINDING = FINDINGS[("contraindications", "precautions")]

# exercise_id -> (stored contraindications, stored precautions, expected states)
ROWS = {
    "BENCH-EX-0000": (None, None, {"contraindications": "not_recorded", "precautions": "not_recorded"}),
    "BENCH-EX-0001": ([], ["Synthetic recorded precaution"], {"contraindications": "recorded_none", "precautions": "recorded"}),
    "BENCH-EX-0002": (["None"], [], {"contraindications": "not_recorded", "precautions": "recorded_none"}),
    "BENCH-EX-0003": (["None (adapt to ability)"], ["Synthetic recorded precaution"], {"contraindications": "not_recorded", "precautions": "recorded"}),
}


def _library_row(exercise_id: str, contraindications, precautions, name: str | None = None) -> ExerciseLibrary:
    index = int(exercise_id[-4:])
    name = name or f"Bench exercise {index}"
    return ExerciseLibrary(
        exercise_id=exercise_id,
        canonical_name=name,
        display_name={
            "en": name,
            "ru": f"Стендовое упражнение {index}",
            "uz": f"Sinov mashqi {index}",
            "uz-Latn": f"Sinov mashqi {index}",
            "uz-Cyrl": f"Синов машқи {index}",
        },
        instructions={
            "en": f"Perform bench exercise {index} slowly and with control.",
            "ru": f"Выполняйте стендовое упражнение {index} медленно и контролируемо.",
            "uz-Latn": f"Sinov mashqi {index}ni sekin va nazorat bilan bajaring.",
            "uz-Cyrl": f"Синов машқи {index}ни секин ва назорат билан бажаринг.",
        },
        specialty="generic",
        body_region="knee",
        category="strength",
        default_sets="3",
        default_reps="10",
        contraindications=contraindications,
        precautions=precautions,
        evidence_source="bench standard",
        evidence_level="B",
        video_status="unavailable",
        is_active=True,
        approval_status="approved",
        quality_score=100,
    )


def _state(row: dict, field: str) -> str:
    """The recording state a model-facing candidate row states for one field."""
    return str((row.get("recording_state") or {}).get(field) or ("recorded" if row.get(field) else ""))


# ── 1. The origin: the database row as the engine reads it ─────────────────────


def test_the_repository_keeps_unrecorded_apart_from_recorded_none(registry_db):
    """Read through SqlExerciseRepo from a real database (SQLite, and PostgreSQL
    when TEST_DATABASE_URL names a disposable one)."""
    for exercise_id, (contraindications, precautions, _) in ROWS.items():
        registry_db.add(_library_row(exercise_id, contraindications, precautions, name=f"Recording task {exercise_id[-1]}"))
    registry_db.commit()
    found = {row.exercise_id: row for row in select(registry_db, [f"Recording task {i}" for i in "0123"])}
    assert set(found) == set(ROWS)
    assert found["BENCH-EX-0000"].contraindications is None, "NULL is not recorded, not an empty list"
    assert found["BENCH-EX-0000"].precautions is None
    assert found["BENCH-EX-0001"].contraindications == []
    assert found["BENCH-EX-0001"].precautions == ["Synthetic recorded precaution"]
    assert found["BENCH-EX-0002"].contraindications is None, 'the placeholder "None" is not a recorded value'
    assert found["BENCH-EX-0002"].precautions == []
    assert found["BENCH-EX-0003"].contraindications is None, "the qualified placeholder is not a recorded value"


@pytest.mark.parametrize(
    ("stored", "expected"),
    [
        (None, None),
        ([], []),
        (["None"], None),
        ([None], None),
        ([" "], None),
        (["Recorded item", "None"], ["Recorded item"]),
        (["Recorded item"], ["Recorded item"]),
        # The placeholder with one parenthetical (21 staging rows, 2026-10-06).
        (["None (adapt to ability)"], None),
        (["None(adapt intensity)"], None),
        (["Recorded item", "None (adapt to severity)"], ["Recorded item"]),
        # Not the placeholder shape: recorded text stays recorded, unread.
        (["None if a condition holds"], ["None if a condition holds"]),
        (["Nonessential item"], ["Nonessential item"]),
    ],
)
def test_a_null_element_is_never_stringified_into_a_value(stored, expected):
    """`str(None)` turned a JSON null element into the text "None"."""
    mapped = _row_to_registry(_library_row("BENCH-EX-0009", stored, stored))
    assert mapped.contraindications == expected
    assert mapped.precautions == expected


# ── 2. The surface: what the author and the verifier receive, and the result ───


def _pool_with(selected: str):
    original = fixtures.bench_pool

    def pool(size):
        rows = original(size)
        mapped = {
            exercise_id: _row_to_registry(_library_row(exercise_id, c, p))
            for exercise_id, (c, p, _) in ROWS.items()
        }
        ordered = [mapped[selected], *(mapped[i] for i in ROWS if i != selected)]
        rest = [row for row in rows if row.exercise_id not in mapped]
        return [*ordered, *rest][:size]

    return pool


@pytest.fixture(autouse=True)
def small_fixture(monkeypatch):
    monkeypatch.setattr(candidate_hooks, "AUTHORED_STATEMENT_COUNT", 12)


@pytest.mark.parametrize("selected", list(ROWS))
def test_author_and_verifier_receive_the_recording_state_and_the_doctor_is_told(monkeypatch, selected):
    monkeypatch.setattr(fixtures, "bench_pool", _pool_with(selected))
    seen: dict[str, list[dict]] = {"author": [], "verifier": []}

    def author(req, value):
        seen["author"] = list(json.loads(req.user_message).get("registry_candidates") or [])
        return candidate_hooks.author(req, value)

    def verify(req, value):
        shared = json.loads(req.user_message).get("shared_context") or {}
        seen["verifier"].extend(shared.get("registry_candidates") or [])
        return candidate_hooks.verify(req, value)

    outcome, _ = run({**candidate_hooks.HOOKS, "author_grounded_rehabilitation_plan": author, "verify_complete_artifact": verify})
    assert outcome.failure is None, outcome.failure
    assert outcome.artifact is not None

    # The author sees all three rows, each with its own state.
    offered = {str(row["registry_id"]): row for row in seen["author"] if str(row.get("registry_id")) in ROWS}
    assert set(offered) == set(ROWS)
    for exercise_id, (_, _, states) in ROWS.items():
        for field, state in states.items():
            assert _state(offered[exercise_id], field) == state, (exercise_id, field, offered[exercise_id])
        # "None" is never sent as a contraindication or precaution.
        sent = [*(offered[exercise_id].get("contraindications") or []), *(offered[exercise_id].get("precautions") or [])]
        assert not [item for item in sent if str(item).startswith("None")], sent
    # (a) NULL, (b) [] and (c) ["None"] are distinguishable to the model.
    safety = {
        exercise_id: {field: _state(row, field) for field in ("contraindications", "precautions")}
        for exercise_id, row in offered.items()
    }
    assert safety["BENCH-EX-0000"] != safety["BENCH-EX-0001"]
    assert safety["BENCH-EX-0002"]["contraindications"] != safety["BENCH-EX-0001"]["contraindications"]

    # The plan uses the selected row; the verifier judges it with the same state.
    plan = outcome.artifact["plan"]
    assert plan["phases"][0]["exercises"][0]["exercise_id"] == selected
    judged = [row for row in seen["verifier"] if str(row.get("registry_id")) == selected]
    assert judged, "the verifier received the canonical row the plan used"
    for field, state in ROWS[selected][2].items():
        assert all(_state(row, field) == state for row in judged), (field, judged)

    # The result: the binding ledger states it, and an unrecorded field is a finding.
    binding = next(b for b in outcome.media_bindings if b.get("registry_id") == selected)
    assert binding["safety_metadata_recording"] == ROWS[selected][2]
    unrecorded = tuple(f for f, s in ROWS[selected][2].items() if s == "not_recorded")
    found = [f for f in outcome.findings if f.get("kind") in FINDINGS.values()]
    if not unrecorded:
        assert found == []
        return
    assert len(found) == 1
    assert found[0]["kind"] == FINDINGS[unrecorded]
    assert found[0]["paths"] == ["phases.0.exercises.0"]
    assert found[0]["fields"] == list(unrecorded)
    assert found[0]["registry_id"] == selected
    code = FINDINGS[unrecorded].upper()
    rows = [row for row in c4_findings(outcome.findings, "en") if row.code == code]
    assert len(rows) == 1 and rows[0].claim_path == "phases.0.exercises.0"
    assert rows[0].message_key == f"finding.{code}"
    assert rows[0].subject, "the finding names the exercise"
    texts = [finding_detail(found[0], language) for language in LANGUAGES]
    assert all(texts) and len(set(texts)) == len(LANGUAGES)


def test_the_pipeline_appends_exactly_what_the_one_builder_returns(monkeypatch):
    """The finding's shape lives in registry_binding.unrecorded_safety_findings,
    which the published contract scenarios also call. An inline copy in the
    pipeline would ignore the substitute and fail here."""
    from app.features.plan_generation.application import candidate_pipeline

    monkeypatch.setattr(fixtures, "bench_pool", _pool_with("BENCH-EX-0000"))
    seen = []
    sentinel = {"kind": "registry_safety_metadata_not_recorded", "outcome": "PROCEED", "detail": "sentinel",
                "paths": ["phases.0.exercises.0"], "registry_id": "sentinel", "fields": [], "subjects": {}}

    def builder(plan, registry, *, assessment=None):
        # REG-3: the case's Call 1 assessment reaches the one builder.
        assert isinstance(assessment, dict) and "facts" in assessment
        seen.append(sorted(registry))
        return [sentinel]

    monkeypatch.setattr(candidate_pipeline, "unrecorded_safety_findings", builder)
    outcome, _ = run(candidate_hooks.HOOKS)
    assert outcome.failure is None, outcome.failure
    assert seen, "the pipeline called the builder"
    found = [f for f in outcome.findings if f.get("kind") in FINDINGS.values()]
    assert found == [sentinel]


def test_an_unrecorded_field_is_its_own_doctor_decision_not_folded_into_another_check():
    """c4_findings folds later checks of one item into the first; this one must survive."""
    path = "phases.0.exercises.0"
    for kind in FINDINGS.values():
        findings = [
            {"kind": "exercise_awaiting_doctor", "outcome": "PROCEED", "detail": "first", "paths": [path]},
            {"kind": kind, "outcome": "PROCEED", "detail": "second", "paths": [path]},
        ]
        assert kind.upper() in {row.code for row in c4_findings(findings, "ru")}


@pytest.mark.parametrize("language", LANGUAGES)
def test_the_message_names_the_unrecorded_fields_in_the_plan_language(language):
    """The persisted row keeps only its code; each code's sentence names its fields,
    and re-localizing a stored row (localized_review_result) gives the same text."""
    from app.features.plan_generation.application.review_localization import localized_review_result

    texts = {kind: finding_detail({"code": kind.upper()}, language) for kind in FINDINGS.values()}
    assert all(texts.values()) and len(set(texts.values())) == 3
    stored = {"output_language": language, "findings": [{"code": kind.upper()} for kind in FINDINGS.values()]}
    projected = localized_review_result(stored)["findings"]
    assert [row["detail"] for row in projected] == list(texts.values())


def test_every_prompt_that_reads_registry_rows_states_that_not_recorded_is_unknown_never_none():
    from app.features.plan_generation.application import llm_functions as contracts

    line = contracts.REGISTRY_RECORDING_STATE_CONTRACT
    assert "not_recorded" in line and "recorded_none" in line
    assert line in contracts.AUTHOR_GROUNDED_REHABILITATION_PLAN_PROMPT
    assert line in contracts.VERIFY_COMPLETE_ARTIFACT_PROMPT
    assert line in contracts.REPAIR_REJECTED_ARTIFACT_PATHS_PROMPT
