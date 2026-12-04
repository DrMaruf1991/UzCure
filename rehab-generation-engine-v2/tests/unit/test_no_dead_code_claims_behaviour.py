"""C5-7 / C5-8 / C8-6 / E2-4 / DD-10 / OM-12 / OP-12 / C2-5 / F-15: dead code claiming behaviour.

Each name below described something the engine does, and nothing in app/ ever
did it:

- error classes no code constructs (`LateralityMismatch`, the missing-consent
  error, `SchemaValidationError`, `LanguageComplianceError`, `GenerationCooldownActive`),
  four of them mapped to HTTP statuses by the API's exception handler, so the
  handler table promised responses no request could produce;
- ports with no caller: the patient-consent port of `PatientRepo` (owner decision
  DA-9: no consent gate; the whole patient consent-for-AI feature is removed and held
  out by tests/unit/test_no_patient_consent_gate_remains.py), `ExerciseRepo.log_ai_suggested` / `log_ai_suggested_many` (a
  writer of AI-suggested exercises that nothing calls), the `CooldownGuard`
  protocol (decision RC-4: no cooldown) and the `PmidVerifier` protocol;
- `looks_compliant`, the word-list language gate, already removed (pinned in
  tests/unit/test_language_gate_reads_only_authored_prose_in_its_own_language.py).

The guards below hold the class: an error class in the domain module is
constructed somewhere in app/, and none of the removed names returns.
"""

from __future__ import annotations

import ast
import re
from pathlib import Path

from app.features.plan_generation.domain import errors

APP = Path(errors.__file__).resolve().parents[3]
_TEXT = "\n".join(path.read_text(encoding="utf-8") for path in APP.rglob("*.py"))

REMOVED = (
    "LateralityMismatch",
    "SchemaValidationError",
    "LanguageComplianceError",
    "GenerationCooldownActive",
    "log_ai_suggested",
    "log_ai_suggested_many",
    "CooldownGuard",
    "PmidVerifier",
    "looks_compliant",
)


def _error_classes():
    tree = ast.parse(Path(errors.__file__).read_text(encoding="utf-8"))
    return [node.name for node in tree.body if isinstance(node, ast.ClassDef)]


def test_every_domain_error_is_constructed_or_subclassed_in_app():
    never = [
        name
        for name in _error_classes()
        # constructed (`Name(`), other than its own `class Name(` line
        if not re.search(r"(?<!class )\b" + name + r"\(", _TEXT)
        # or the base of a class that is
        and not re.search(r"class \w+\((?:[\w.]+,\s*)*" + name + r"\s*[,)]", _TEXT)
    ]
    assert never == []


def test_no_removed_dead_name_returns():
    # Code, not history: a definition, an attribute, a call or an import of the
    # name (a comment recording why it was removed is allowed).
    found = [
        name
        for name in REMOVED
        if re.search(r"(?:def |class |\.)" + name + r"\b|\b" + name + r"\s*\(|^\s+" + name + r",\s*$",
                     _TEXT, flags=re.MULTILINE)
    ]
    assert found == []
