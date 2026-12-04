"""F-06 (Fable red-team, b90074c): retired clinical/emergency copy is DELETED, not kept unused.

Owner: "static emergency/red-flag dictionaries must be removed, not retained." The Today screen
(app/api/endpoints/today_tasks.py) stopped serving its fixed stop rules, general reminders,
emergency contacts, rest guidance and intensity labels (the response carries the plan's own
precautions and serves `emergency_contacts` empty), but the dictionaries stayed in the module:
four languages of "call emergency services for chest pain...", "stop if you feel dizzy...",
"rest 30-60 seconds between sets". Retired by non-use, one import away from being served again.

This guard parses the module (AST) and fails if any of those names is defined again, or if any
string literal in it states the removed emergency / red-flag / generic dose advice. The Today
response itself keeps its contract: `emergency_contacts` is present and empty.
"""
from __future__ import annotations

import ast
import re
from pathlib import Path

APP = Path(__file__).resolve().parents[2] / "app"
TODAY = APP / "api" / "endpoints" / "today_tasks.py"

DELETED_NAMES = {
    "_STOP_RULES",
    "_GENERAL_REMINDERS",
    "_EMERGENCY_CONTACTS",
    "_REST_GUIDANCE",
    "_INTENSITY",
    "get_intensity_label",
}
# The removed advice, in each language it was written in (en, ru, uz, uz-Cyrl).
REMOVED_ADVICE = re.compile(
    r"emergency services|chest pain|dizzy|lightheaded|between sets|sharp pain"
    r"|скорую|боли в груди|головокруж|между подходами"
    r"|tez yordam|ko'krak og'ri|bosh aylan|setlar orasida"
    r"|тез ёрдам|кўкрак оғри|бош айлан|тўпламлар орасида",
    re.IGNORECASE,
)


def _module() -> ast.Module:
    return ast.parse(TODAY.read_text(encoding="utf-8"))


def test_the_matcher_sees_the_removed_advice():
    for sample in ("Call emergency services for chest pain", "Вызовите скорую",
                   "Ko'krak og'rig'i yoki nafas qisilishi", "Кўкрак оғриғи",
                   "Rest 30-60 seconds between sets", "You feel dizzy or lightheaded"):
        assert REMOVED_ADVICE.search(sample), sample
    for sample in ("Good morning! Here's your exercise plan for today.", "Leg tightening",
                   "Ваш план упражнений подготавливается", "Mashq rejangiz tayyorlanmoqda"):
        assert not REMOVED_ADVICE.search(sample), sample


def test_the_retired_today_dictionaries_are_deleted():
    defined = set()
    for node in ast.walk(_module()):
        if isinstance(node, ast.Assign):
            defined |= {t.id for t in node.targets if isinstance(t, ast.Name)}
        elif isinstance(node, ast.AnnAssign) and isinstance(node.target, ast.Name):
            defined.add(node.target.id)
        elif isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            defined.add(node.name)
    assert not DELETED_NAMES & defined, sorted(DELETED_NAMES & defined)


def test_no_string_in_the_today_module_states_the_removed_advice():
    tree = _module()
    docstrings = set()
    for node in ast.walk(tree):
        if isinstance(node, (ast.Module, ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            body = node.body
            if body and isinstance(body[0], ast.Expr) and isinstance(body[0].value, ast.Constant):
                docstrings.add(id(body[0].value))
    hits = [
        f"line {node.lineno}: {node.value!r}"
        for node in ast.walk(tree)
        if isinstance(node, ast.Constant) and isinstance(node.value, str)
        and id(node) not in docstrings and REMOVED_ADVICE.search(node.value)
    ]
    assert hits == [], "removed emergency/red-flag/dose advice is back in today_tasks.py:\n" + "\n".join(hits)


def test_the_today_contract_still_carries_an_empty_emergency_block():
    from app.api.endpoints.today_tasks import TodayPlanResponse

    assert "emergency_contacts" in TodayPlanResponse.model_fields
    source = TODAY.read_text(encoding="utf-8")
    assert source.count('emergency_contacts={"doctor": "", "emergency": ""}') == 2
