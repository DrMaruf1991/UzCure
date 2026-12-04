"""A patient plan route never authorizes a plan id on its own (FLOW-012, C1).

Round 2 gave the patient READS one projection. The WRITES kept ownership alone,
so `set-start-date`, `delay`, `readiness-check`, `pause`, `resume` and the
delivery confirmations all accepted a plan the reads refuse to serve — and a
version the clinician had already replaced. That is not a bug in six endpoints,
it is one rule that six endpoints each re-invented.

Two halves, both executed:

* **Structure.** Every route in the patient plan modules that takes a
  `{plan_id}` and depends on `require_patient` must reach the shared gate in
  `app/services/patient_plan_access.py` — directly, or through a local helper
  that does. A new endpoint added next year cannot quietly hand-roll the
  predicate again.
* **Behaviour.** The gate itself: 404 for a plan outside the projection, 409
  naming the replacement for a readable plan that was superseded, and
  `require_readable_plan` allowing history through for the writes that record a
  fact rather than change a plan.
"""

from __future__ import annotations

import ast
from pathlib import Path

import pytest

from app.core.exception_handler import AppException
from app.services import patient_plan_access as access

APP = Path(__file__).resolve().parents[2] / "app"

# The modules that expose `/api/plans/{plan_id}/...` to a patient.
PATIENT_PLAN_MODULES = [
    APP / "api" / "endpoints" / "plans.py",
    APP / "api" / "endpoints" / "plan_delivery.py",
]

# The shared gate, and the read projection it is built from. A route may reach
# any of these; nothing else counts as authorizing a plan id.
GATE_NAMES = {
    "require_actionable_plan",
    "require_readable_plan",
    "patient_readable_plans",
    "_patient_readable_plans",
}

PATIENT_DEPENDENCY = "require_patient"


def _called_names(node: ast.AST) -> set[str]:
    names: set[str] = set()
    for child in ast.walk(node):
        if isinstance(child, ast.Call):
            func = child.func
            if isinstance(func, ast.Attribute):
                names.add(func.attr)
            elif isinstance(func, ast.Name):
                names.add(func.id)
    return names


def _gate_closure(tree: ast.AST) -> set[str]:
    """`GATE_NAMES`, plus every local function that itself reaches one.

    So `_patient_and_own_plan` counts as a gate precisely because its own body
    calls one — and stops counting the moment somebody removes that call.
    """
    gates = set(GATE_NAMES)
    functions = {
        node.name: node
        for node in ast.walk(tree)
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))
    }
    changed = True
    while changed:
        changed = False
        for name, node in functions.items():
            if name in gates:
                continue
            if _called_names(node) & gates:
                gates.add(name)
                changed = True
    return gates


def _routes_taking_a_plan_id(tree: ast.AST):
    """Handlers decorated with a `{plan_id}` route path."""
    for node in ast.walk(tree):
        if not isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            continue
        for decorator in node.decorator_list:
            if not isinstance(decorator, ast.Call):
                continue
            func = decorator.func
            if not (isinstance(func, ast.Attribute) and isinstance(func.value, ast.Name)):
                continue
            if func.value.id != "router":
                continue
            path = decorator.args[0] if decorator.args else None
            if isinstance(path, ast.Constant) and "{plan_id}" in str(path.value):
                yield node, str(path.value), func.attr


def _is_patient_route(node: ast.AST) -> bool:
    return PATIENT_DEPENDENCY in _called_names(node.args)


@pytest.mark.parametrize("module", PATIENT_PLAN_MODULES, ids=lambda p: p.name)
def test_every_patient_plan_route_reaches_the_shared_gate(module: Path):
    tree = ast.parse(module.read_text(encoding="utf-8"))
    gates = _gate_closure(tree)

    checked = []
    offenders = []
    for node, path, method in _routes_taking_a_plan_id(tree):
        if not _is_patient_route(node):
            continue  # doctor routes authorize through their own dependencies
        checked.append(f"{method.upper()} {path}")
        if not (_called_names(node) & gates):
            offenders.append(f"{method.upper()} {path} -> {node.name} (line {node.lineno})")

    assert checked, f"no patient plan routes found in {module.name} — has the guard gone stale?"
    assert not offenders, (
        "these patient routes authorize a plan id without the shared projection, so they "
        f"can act on a plan no read will serve: {offenders}"
    )


def test_the_guard_sees_all_six_patient_writes():
    # The readiness-check write was removed on 2026-10-01 with the readiness review.
    """Named explicitly, so deleting a route cannot silently satisfy the scan."""
    found = set()
    for module in PATIENT_PLAN_MODULES:
        tree = ast.parse(module.read_text(encoding="utf-8"))
        for node, path, method in _routes_taking_a_plan_id(tree):
            if _is_patient_route(node) and method == "post":
                found.add(path.rsplit("}", 1)[-1].lstrip("/"))
    expected = {
        "set-start-date",
        "delay",
        "pause",
        "resume",
        "delivery/opened",
        "delivery/acknowledge",
    }
    assert expected <= found, f"missing patient write routes: {sorted(expected - found)}"


# ---------------------------------------------------------------------------
# The gate's behaviour, without a database.
# ---------------------------------------------------------------------------


class _Plan:
    def __init__(self, plan_id: int, is_current_version: bool | None = None):
        self.id = plan_id
        self.is_current_version = is_current_version


def _patch(monkeypatch, *, readable, current):
    monkeypatch.setattr(
        access,
        "require_readable_plan",
        lambda db, **kw: (
            readable
            if readable is not None
            else (_ for _ in ()).throw(AppException.not_found(access.MessageKey.PLAN_NOT_FOUND))
        ),
    )
    monkeypatch.setattr(access, "current_version_plan_id", lambda db, **kw: current)


def test_a_readable_current_plan_is_actionable(monkeypatch):
    _patch(monkeypatch, readable=_Plan(5), current=5)
    assert access.require_actionable_plan(None, patient_id=1, clinic_id=1, plan_id=5).id == 5


def test_a_superseded_plan_is_refused_with_the_current_id(monkeypatch):
    _patch(monkeypatch, readable=_Plan(4), current=5)
    with pytest.raises(AppException) as raised:
        access.require_actionable_plan(None, patient_id=1, clinic_id=1, plan_id=4)
    assert raised.value.status_code == 409
    assert raised.value.code == "PLAN_SUPERSEDED"
    assert raised.value.details == [{"current_plan_id": 5}], raised.value.details


def test_a_plan_outside_the_projection_is_a_plain_404(monkeypatch):
    """404, not 409 — a refusal that named the replacement would confirm the
    existence of a plan this patient may not read."""
    _patch(monkeypatch, readable=None, current=5)
    with pytest.raises(AppException) as raised:
        access.require_actionable_plan(None, patient_id=1, clinic_id=1, plan_id=99)
    assert raised.value.status_code == 404
    assert raised.value.code == "PLAN_NOT_FOUND"


def test_with_no_current_plan_nothing_is_treated_as_superseded(monkeypatch):
    _patch(monkeypatch, readable=_Plan(4), current=None)
    assert access.require_actionable_plan(None, patient_id=1, clinic_id=1, plan_id=4).id == 4


def test_version_truth_never_names_a_plan_the_patient_cannot_open():
    # No resolvable current plan: the row's own flag decides, and there is
    # never a replacement id to hand out.
    assert access.version_truth(_Plan(4, False), None) == {
        "is_current_version": False,
        "superseded_by_plan_id": None,
    }
    assert access.version_truth(_Plan(4, None), None) == {
        "is_current_version": False,
        "superseded_by_plan_id": None,
    }
    assert access.version_truth(_Plan(5), 5) == {
        "is_current_version": True,
        "superseded_by_plan_id": None,
    }
    assert access.version_truth(_Plan(4), 5) == {
        "is_current_version": False,
        "superseded_by_plan_id": 5,
    }
