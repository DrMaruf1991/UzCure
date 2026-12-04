"""Platform guard — the hardcoded-clinical-knowledge class cannot recur.

UzCure mandate: the ONLY permitted hardcoded clinical *knowledge* source is the
internal exercise registry. Red-flag lists, emergency/stop dictionaries, drug /
drug-interaction tables, per-condition diet/supplement rules, disease-specific
plan templates, and fixed clinical pathways must be LLM- + evidence-derived per
patient — never hardcoded in application code.

This test freezes two invariants that were just established by deleting the dead
hardcoded-clinical modules (clinical_reasoning / data_sufficiency /
clinical_monitoring / guideline_registry and the orphaned v61 data maps):

  1. Those dead hardcoded-clinical modules/data STAY deleted (no re-creation).
  2. The plan-generation pipeline imports NONE of the known hardcoded-clinical
     modules, so the clean generation path cannot silently start consuming a
     hardcoded clinical-rule table.

It complements test_use_case_med_exercise_safety.py (which freezes the *runtime*
absence of a med-exercise flag) with a *structural* import/existence guard.

Scope note: this does NOT try to fuzzy-scan the whole app for every hardcoded
table (that would false-positive and give false confidence). It enforces the two
precise, high-value invariants above. The remaining known offenders in adjacent
live services are tracked in the audit and remediated separately; this guard
prevents them from leaking into the generation path or being re-added here.
"""
from __future__ import annotations

import pathlib

import pytest

# Repo backend root (…/backend), derived from this file's location.
_BACKEND_ROOT = pathlib.Path(__file__).resolve().parents[3]
_APP = _BACKEND_ROOT / "app"


# Modules/files that were hardcoded per-condition/per-drug clinical-knowledge
# tables, proven dead (no production importer) and deleted. They must not return.
_DELETED_HARDCODED_CLINICAL_PATHS = [
    "services/clinical_reasoning",          # _DRUG_EXERCISE_INTERACTIONS etc.
    "services/data_sufficiency",            # _MEDICATION_DATA_RULES
    "services/clinical_monitoring",         # hardcoded vital stop-thresholds
    "services/guideline_registry",          # _CANONICAL_GUIDELINES per-condition
    "data/condition_pubmed_queries.json",   # orphaned v61 condition->query map
    "data/category_tag_map.json",           # orphaned v61 category->exclusion map
    "services/rehab/runtime_stop.py",       # RUNTIME_STOP_TRIGGERS stop-criteria dict
    "services/rehab/adaptive_engine.py",    # generic/specialty dose-progression tables
    "services/smart_scheduler.py",          # MEDICATION_EXERCISE_GAPS + drug-alias + comorbidity recs
    "data/legacy_medical_reference.py",     # MEDICAL_GUIDELINES/EXERCISE_DATABASE/MEDICATION/COMORBIDITY dicts
    "api/endpoints/evidence_based.py",      # /evidence-based hardcoded-clinical-reference router
    "api/endpoints/decision_transparency_api.py",  # per-condition ConditionPhaseRule/safety-modifier API
    "api/endpoints/progression_rules.py",   # per-condition ProgressionRule API
    "models/condition_phase_rule.py",       # ConditionPhaseRule per-condition phase templates
    "models/progression_rule.py",           # ProgressionRule per-condition pathways
    "seeds/seed_condition_phase_rules.py",
    "seeds/seed_progression_rules.py",
    "models/clinical_guideline.py",         # ClinicalGuideline per-condition guideline table
    "models/clinical_safety_modifier.py",   # ClinicalSafetyModifier condition->restriction rules
    "seeds/seed_safety_modifiers.py",
    "seeds/seed_clinical_guidelines.py",
    "models/local_food.py",                 # LocalFood hardcoded diet + food-drug warnings
    "models/supplement_catalogue.py",       # SupplementCatalogue supplement-warning table
    "seeds/seed_local_foods.py",
    "seeds/seed_supplement_catalogue.py",
    "services/teach_back_catalogue.py",     # F-05: generic "new painkiller" quiz provisioned at delivery
]


def test_no_hardcoded_drug_tables_in_adjacent_services():
    """Drug knowledge (class->exercise precautions, drug-name lists, med-timing
    gaps, per-condition tips) must be LLM+evidence-derived, not hardcoded."""
    checks = {
        "services/notification_contextual.py": [
            "Beta-Blocker", "MEDICATION_EXERCISE_GAPS", "drug_class ==",
            '"insulin"', "'insulin'", "glucose before exercise",
        ],
    }
    offenders = []
    for rel, tokens in checks.items():
        path = _APP / rel
        if not path.exists():
            continue
        src = path.read_text(encoding="utf-8")
        offenders += [f"{rel}: {t}" for t in tokens if t in src]
    assert not offenders, (
        "hardcoded drug/pharmacology knowledge present: " + ", ".join(offenders)
    )


def test_the_exercise_registry_is_the_database_registry_not_python():
    """The exercise registry is the ONE allowed hardcoded source, and it is the
    database registry (exercise_library, provisioned from the reviewed catalogue).
    S9c (2026-10-11): the Python copy under services/registries, where per-disease
    safety dicts (CARDIAC_CONDITION_PRECAUTIONS) and diet "exercises" were once
    smuggled, is deleted; no Python source may return there."""
    reg = _APP / "services" / "registries"
    assert not list(reg.rglob("*.py")), "a Python exercise registry reappeared"


def test_safety_monitor_holds_no_hardcoded_clinical_thresholds_or_red_flags():
    """Runtime safety monitoring must act only on the patient's plan-derived
    threshold — never a hardcoded red-flag list or fixed pain/fatigue cut-off."""
    src = (_APP / "services" / "safety_monitor.py").read_text(encoding="utf-8")
    forbidden = [
        "RED_FLAGS",
        "PAIN_THRESHOLD_",
        "FATIGUE_THRESHOLD_",
        "CONSECUTIVE_HIGH_PAIN",
        "RUNTIME_STOP_TRIGGERS",
        '"chest_pain"',
        "'chest_pain'",
    ]
    hit = [tok for tok in forbidden if tok in src]
    assert not hit, (
        "safety_monitor.py reintroduced hardcoded clinical knowledge: "
        f"{hit}. Derive the threshold from the plan (stop_if_pain_exceeds)."
    )


@pytest.mark.parametrize("rel", _DELETED_HARDCODED_CLINICAL_PATHS)
def test_deleted_hardcoded_clinical_sources_stay_deleted(rel):
    target = _APP / rel
    assert not target.exists(), (
        f"Hardcoded clinical-knowledge source reappeared: app/{rel}. "
        "Per the UzCure mandate, per-condition/per-drug clinical rules must be "
        "LLM+evidence-derived, not hardcoded. Do not re-add this."
    )


# Names of hardcoded-clinical modules the generation path must never import.
_FORBIDDEN_IN_GENERATION = (
    "clinical_reasoning",
    "data_sufficiency",
    "clinical_monitoring",
    "guideline_registry",
    "legacy_medical_reference",
    "medication_exercise_safety",
    "smart_scheduler",
    "safety_monitor",
    "notification_contextual",
)


def _iter_py(root: pathlib.Path):
    for p in root.rglob("*.py"):
        if "__pycache__" in p.parts:
            continue
        yield p


def test_plan_generation_imports_no_hardcoded_clinical_module():
    gen_root = _APP / "features" / "plan_generation"
    offenders: list[str] = []
    for path in _iter_py(gen_root):
        text = path.read_text(encoding="utf-8")
        for name in _FORBIDDEN_IN_GENERATION:
            # Only flag actual import statements, not incidental substrings.
            if f"import {name}" in text or f"app.services.{name}" in text:
                offenders.append(f"{path.relative_to(_BACKEND_ROOT)} -> {name}")
    assert not offenders, (
        "plan_generation must not import a hardcoded-clinical-knowledge module "
        "(it derives clinical rules from the case + evidence). Offenders:\n  "
        + "\n  ".join(sorted(offenders))
    )


# ---------------------------------------------------------------------------------------------
# F-05 / F-06 (Fable red-team, b90074c): the import graph of the generation and delivery path.
#
# The checks above name modules; F-05 slipped past them because the clinical item lived in a module
# none of them names (app/services/teach_back_catalogue.MEDICATION_INTERACTION, a fixed "you were
# prescribed a new painkiller -- what do you do?" quiz), imported inside a function of
# api/routes._after_plan_delivery and provisioned on every delivery with a drug interaction. And
# F-06's retired tables (ai_exercise_constraint._SYSTEM_TO_FILTER/_PHASE_MAP_*,
# universal_scales.SCALE_INTERPRETATIONS) were kept, unused, one import away from use. This walks
# every import -- module level and inside functions -- from every module of
# app/features/plan_generation (which holds the delivery routes and the plan writer), transitively,
# and fails if any reachable module defines a known clinical table or a fixed patient quiz item.
# ---------------------------------------------------------------------------------------------
import ast  # noqa: E402

_CLINICAL_TABLE_NAMES = {
    "MEDICATION_INTERACTION",          # F-05 teach-back quiz
    "_SYSTEM_TO_FILTER",               # F-06 ai_exercise_constraint
    "_PHASE_MAP_ORTHO", "_PHASE_MAP_CARDIAC", "_PHASE_MAP_NEURO",
    "SCALE_INTERPRETATIONS",           # F-06 universal_scales
    "_EMERGENCY_CONTACTS", "_STOP_RULES", "_GENERAL_REMINDERS", "_REST_GUIDANCE",  # F-06 Today copy
    "RED_FLAGS", "RUNTIME_STOP_TRIGGERS", "MEDICATION_EXERCISE_GAPS",
    "MEDICATION_CONSTRAINTS", "COMORBIDITY_CONSTRAINTS",
}


def _module_file(name: str) -> pathlib.Path | None:
    rel = pathlib.Path(*name.split("."))
    for candidate in (_BACKEND_ROOT / rel.with_suffix(".py"), _BACKEND_ROOT / rel / "__init__.py"):
        if candidate.exists():
            return candidate
    return None


def _imports(path: pathlib.Path, module: str) -> set[str]:
    package = module if path.name == "__init__.py" else module.rsplit(".", 1)[0]
    found: set[str] = set()
    for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
        if isinstance(node, ast.Import):
            found |= {alias.name for alias in node.names}
        elif isinstance(node, ast.ImportFrom):
            base = node.module or ""
            if node.level:
                parts = package.split(".")[: len(package.split(".")) - (node.level - 1)]
                base = ".".join(parts + ([base] if base else []))
            found.add(base)
            found |= {f"{base}.{alias.name}" for alias in node.names}
    return {name for name in found if name.startswith("app.")}


def _generation_import_closure() -> dict[str, pathlib.Path]:
    roots = []
    for path in _iter_py(_APP / "features" / "plan_generation"):
        parts = list(path.relative_to(_BACKEND_ROOT).with_suffix("").parts)
        roots.append(".".join(parts[:-1] if parts[-1] == "__init__" else parts))
    seen: dict[str, pathlib.Path] = {}
    stack = roots
    while stack:
        name = stack.pop()
        if name in seen:
            continue
        path = _module_file(name)
        if path is None:
            continue
        seen[name] = path
        parts = name.split(".")
        stack.extend(".".join(parts[:i]) for i in range(2, len(parts)))
        stack.extend(_imports(path, name) - set(seen))
    return seen


def _clinical_tables(path: pathlib.Path) -> list[str]:
    hits = []
    for node in ast.parse(path.read_text(encoding="utf-8")).body:
        if isinstance(node, ast.Assign):
            names = [t.id for t in node.targets if isinstance(t, ast.Name)]
        elif isinstance(node, ast.AnnAssign) and isinstance(node.target, ast.Name):
            names = [node.target.id]
        else:
            continue
        hits += [n for n in names if n in _CLINICAL_TABLE_NAMES]
        if isinstance(node.value, ast.Dict):
            keys = {k.value for k in node.value.keys if isinstance(k, ast.Constant)}
            if {"question_key", "correct_option"} <= keys:
                hits += [f"{n} (a fixed patient quiz item)" for n in names]
    return hits


def test_the_import_walk_sees_function_level_imports_and_quiz_items(tmp_path):
    # The walk is not vacuous: it reaches a module imported only inside a function, as
    # _after_plan_delivery imported the teach-back catalogue, and it recognises a quiz item.
    source = "def f():\n    from app.services.some_module import provision\n"
    path = tmp_path / "m.py"
    path.write_text(source, encoding="utf-8")
    assert "app.services.some_module" in _imports(path, "app.features.plan_generation.api.m")
    item = tmp_path / "q.py"
    item.write_text('X = {"question_key": "tbQ", "correct_option": "a"}\nRED_FLAGS = []\n', encoding="utf-8")
    assert _clinical_tables(item) == ["X (a fixed patient quiz item)", "RED_FLAGS"]


def test_no_module_reachable_from_generation_or_delivery_holds_a_clinical_table():
    closure = _generation_import_closure()
    assert len(closure) > 100, "the walk reached too little of the application to mean anything"
    offenders = [
        f"{name}: {hit}" for name, path in sorted(closure.items()) for hit in _clinical_tables(path)
    ]
    assert offenders == [], (
        "hardcoded clinical knowledge reachable from plan generation/delivery (derive it from the "
        "case, the plan and evidence, or delete it):\n  " + "\n  ".join(offenders)
    )
