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


def test_exercise_registry_holds_no_smuggled_clinical_rules():
    """The exercise registry is the ONE allowed hardcoded source — but it must
    hold EXERCISES only, not per-disease safety dicts or diet 'exercises'."""
    reg = _APP / "services" / "registries"
    offenders = []
    cardiac = (reg / "cardiac_registry.py").read_text(encoding="utf-8")
    if "CARDIAC_CONDITION_PRECAUTIONS" in cardiac:
        offenders.append("cardiac_registry.py: CARDIAC_CONDITION_PRECAUTIONS (per-disease red-flag dict)")
    for f, ids in [
        ("geriatric_registry.py", ["GER_SARC_PROTEIN_EDU_001"]),
        ("cardiac_registry.py", ["CR_EXT_MED_DIET_001"]),
    ]:
        src = (reg / f).read_text(encoding="utf-8")
        offenders += [f"{f}: {i} (diet content smuggled as an exercise)" for i in ids if i in src]
    assert not offenders, "\n  ".join(["registry smuggling:"] + offenders)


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
