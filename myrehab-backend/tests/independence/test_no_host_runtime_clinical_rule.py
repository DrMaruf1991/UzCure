"""No host runtime file carries a hardcoded clinical rule; plus the silent-failure ratchet.

ROOT (2026-10-08). tests/independence/test_no_hardcoded_clinical_data.py scans ENGINE files only
(tests/_engine_scope.py), so host runtime files were never scanned: patient_labs.CRITICAL_THRESHOLDS
(a unit-blind numeric table that flagged normal SI labs critical on preview), "call 103" texts and
3x10 dose defaults lived in the host unseen.

S9 (2026-10-11). The host twin added that day compared the hits with an inventory that "may only
shrink", which was an allow-list: 32 classified hits (thresholds, dose templates, disease-keyed
routers, a red-team harness) stayed live because they were listed. Product principle P2 permits no
hardcoded clinical content outside the exercise registry, so every one was removed and this guard
fails on ANY hit, with no exemption list.

This file runs in the assembled backend (host-integration/assemble.sh writes ENGINE_FILES.txt). It:

1. scans every host runtime file -- app/ .py, .json and .txt not in ENGINE_FILES.txt, outside the exercise
   registry prefixes -- with the engine detector's rule classes (numeric-threshold, disease-keyword-router,
   emergency-text, dose-default) and fails on any hit;
2. refuses any broad exception handler in host app/api/endpoints that swallows (no raise, no
   logger.exception/error/critical) on a notification/alerting path, and refuses any new swallowing handler
   anywhere in host endpoints beyond the inventoried ones (host_silent_failure_inventory.json).

The detector vocabulary lives in the engine test module; it is imported, never copied.
"""
from __future__ import annotations

import ast
import json
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
MANIFEST = ROOT / "ENGINE_FILES.txt"
INVENTORY = Path(__file__).with_name("host_silent_failure_inventory.json")

if not MANIFEST.exists():
    pytest.skip("host runtime scope is defined only in the assembled backend (ENGINE_FILES.txt absent)",
                allow_module_level=True)

from tests.independence import test_no_hardcoded_clinical_data as detector  # noqa: E402  (assembled tree)

RUNTIME_SUFFIXES = (".py", ".json", ".txt")


def host_runtime_files() -> list[tuple[str, Path]]:
    engine = set(MANIFEST.read_text(encoding="utf-8").splitlines())
    files = []
    for path in sorted((ROOT / "app").rglob("*")):
        rel = path.relative_to(ROOT).as_posix()
        if (path.is_file() and path.suffix in RUNTIME_SUFFIXES and "__pycache__" not in rel and rel not in engine
                and not rel.startswith(detector.ALLOWED_PATH_PREFIXES)):
            files.append((rel, path))
    return files


def host_rule_groups() -> dict:
    return detector.grouped(detector.classified_findings(host_runtime_files()))


def _inventory() -> dict:
    return json.loads(INVENTORY.read_text(encoding="utf-8"))


def test_no_host_runtime_file_carries_a_clinical_rule():
    hits = detector.ratchet_violations(host_rule_groups(), [])
    assert hits == [], "hardcoded clinical rules in host runtime files (P2: none is allowed):\n" + "\n".join(hits)


def test_a_synthetic_new_host_hit_of_every_class_is_refused():
    current = host_rule_groups()
    for klass, samples in detector.SYNTHETIC_NEW_HITS.items():
        for sample in samples:
            injected = dict(current)
            for key, group in detector.grouped(detector.python_findings("app/api/endpoints/synthetic.py", sample)).items():
                injected[key] = group
            problems = detector.ratchet_violations(injected, [])
            assert any(p.startswith(f"NEW {klass} at app/api/endpoints/synthetic.py") for p in problems), (klass, sample)


def test_the_removed_lab_table_would_be_refused():
    """The exact shape removed from patient_labs.py (274f8927) is a numeric-threshold hit."""
    removed = ('CRITICAL_THRESHOLDS = {\n    "creatinine": {"high": 4.0, "unit": "mg/dL"},\n'
               '    "glucose": {"low": 54, "high": 400, "unit": "mg/dL"},\n}\n')
    found = detector.python_findings("app/api/endpoints/patient_labs.py", removed)
    assert {(f.symbol, f.klass) for f in found} == {("CRITICAL_THRESHOLDS", "numeric-threshold")}


# ── silent-failure ratchet ──────────────────────────────────────────────────────────────────────────────
_BROAD = {"Exception", "BaseException"}
_VISIBLE = {"exception", "error", "critical"}
_ALERTING = ("notif", "alert", "push", "sms", "email", "escalat")


def _broad(handler: ast.ExceptHandler) -> bool:
    if handler.type is None:
        return True
    names = handler.type.elts if isinstance(handler.type, ast.Tuple) else [handler.type]
    return any(isinstance(n, ast.Name) and n.id in _BROAD for n in names)


def _swallows(handler: ast.ExceptHandler) -> bool:
    for node in ast.walk(ast.Module(body=handler.body, type_ignores=[])):
        if isinstance(node, ast.Raise):
            return False
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute) and node.func.attr in _VISIBLE:
            return False
    return True


def _alerting(body) -> bool:
    for node in body:
        for call in ast.walk(node):
            if isinstance(call, ast.Call):
                name = call.func.attr if isinstance(call.func, ast.Attribute) else getattr(call.func, "id", "")
                if any(k in name.lower() for k in _ALERTING):
                    return True
    return False


def swallowing_handlers(rel: str, source: str) -> list[tuple[str, int, bool]]:
    """(symbol, line, on_alerting_path) for every broad handler that hides its exception."""
    tree = ast.parse(source)
    spans = detector._symbols(tree)
    out = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Try):
            for handler in node.handlers:
                if _broad(handler) and _swallows(handler):
                    out.append((detector._symbol_at(spans, handler.lineno), handler.lineno, _alerting(node.body)))
    return out


def host_endpoint_swallows() -> list[tuple[str, str, int, bool]]:
    engine = set(MANIFEST.read_text(encoding="utf-8").splitlines())
    found = []
    for path in sorted((ROOT / "app/api/endpoints").rglob("*.py")):
        rel = path.relative_to(ROOT).as_posix()
        if rel in engine:
            continue
        found.extend((rel, s, line, alert) for s, line, alert in swallowing_handlers(rel, path.read_text(encoding="utf-8")))
    return found


def swallow_violations(found, inventory) -> list[str]:
    problems = [f"ALERTING PATH swallows its failure at {rel}:{line} ({symbol}): log it with logger.exception"
                for rel, symbol, line, alert in found if alert]
    counts: dict = {}
    for rel, symbol, line, _ in found:
        counts.setdefault((rel, symbol), []).append(line)
    keyed = {(e["file"], e["symbol"]): e for e in inventory}
    for key, lines in sorted(counts.items()):
        entry = keyed.get(key)
        if entry is None:
            problems.append(f"NEW swallowing handler at {key[0]}:{min(lines)} ({key[1]})")
        elif len(lines) != entry["count"]:
            problems.append(f"COUNT {key[0]} ({key[1]}): {len(lines)} != inventoried {entry['count']} (only shrink, recorded)")
    for key in sorted(set(keyed) - set(counts)):
        problems.append(f"GONE {key[0]} ({key[1]}): remove it from swallow_entries")
    return problems


def test_no_endpoint_swallows_a_notification_failure_and_no_new_swallow_appears():
    problems = swallow_violations(host_endpoint_swallows(), _inventory()["swallow_entries"])
    assert problems == [], "silent broad exception handlers in host endpoints:\n" + "\n".join(problems)


def test_the_silent_failure_ratchet_refuses_what_it_must():
    alerting = ("def f(db):\n    try:\n        notify(db, 'patient_alert')\n    except Exception as e:\n"
                "        logger.warning('failed: %s', e)\n")
    quiet = "def g():\n    try:\n        compute()\n    except Exception:\n        pass\n"
    visible = "def h(db):\n    try:\n        notify(db, 'x')\n    except Exception:\n        logger.exception('x')\n"
    assert swallowing_handlers("x.py", alerting) == [("f", 4, True)]
    assert swallowing_handlers("x.py", quiet) == [("g", 4, False)]
    assert swallowing_handlers("x.py", visible) == []
    found = [("app/api/endpoints/x.py", "f", 4, True), ("app/api/endpoints/x.py", "g", 4, False)]
    problems = swallow_violations(found, [])
    assert problems[0].startswith("ALERTING PATH") and any(p.startswith("NEW swallowing handler") for p in problems)
