"""Guard: no code may reference an SDK attribute that does not exist.

WHY THIS EXISTS (MYREHAB_DEFECT_LEDGER D-02). `anthropic.OverloadedError` was
referenced in an ``except (...)`` tuple in the LLM provider and in a test
parametrize list. The class has never existed in the Anthropic SDK — a 529
overload surfaces as a >=500 status error carrying ``.type ==
"overloaded_error"``.

That defect class is nasty for two reasons, and neither is caught by ordinary
review or by a green test run:

1. In an ``except`` tuple the name is resolved only when an exception actually
   reaches that handler — so the code imports fine, passes every happy-path
   test, and detonates only on the error path it was written to handle. Worse,
   the AttributeError is raised *while evaluating the except clause*, so it
   escapes the whole try statement: a trailing ``except Exception`` does not
   catch it.
2. In a module-level parametrize list it raises at IMPORT time and aborts
   collection of the entire suite, which reads as unrelated breakage.

So: assert statically that every `<sdk>.<Name>` reference in app/ and tests/
resolves against the installed SDK. Cheap, and it fails loudly the moment
someone reaches for a plausible-sounding class that isn't real.

Deliberately limited to capitalised attributes (classes/exceptions) — that is
where the phantom-name risk lives; lowercase functions/modules are exercised by
normal call paths.
"""

from __future__ import annotations

import ast
import importlib
import pathlib

import pytest

# SDKs whose attribute surface we pin. Add a module here when new code starts
# catching or constructing its exception types.
_SDK_NAMES = ("anthropic", "openai", "httpx")

_BACKEND = pathlib.Path(__file__).resolve().parents[2]
_ROOTS = (_BACKEND / "app", _BACKEND / "tests")


def _load_sdks() -> dict:
    mods = {}
    for name in _SDK_NAMES:
        try:
            mods[name] = importlib.import_module(name)
        except ImportError:  # optional SDK not installed in this env
            continue
    return mods


def _iter_attribute_refs(tree: ast.AST):
    """Yield (module_name, attr_name, lineno) for `<mod>.<Capitalised>` nodes.

    Uses the AST rather than a regex so docstrings, comments and string literals
    are structurally excluded — the prose in a ledger or a docstring naming the
    bad attribute must not trip the guard.
    """
    for node in ast.walk(tree):
        if not isinstance(node, ast.Attribute):
            continue
        value = node.value
        if not isinstance(value, ast.Name):
            continue
        if value.id in _SDK_NAMES and node.attr[:1].isupper():
            yield value.id, node.attr, node.lineno


def test_no_reference_to_nonexistent_sdk_attributes():
    sdks = _load_sdks()
    if not sdks:
        pytest.skip("no target SDKs installed")

    offenders: list[str] = []
    checked = 0

    for root in _ROOTS:
        if not root.exists():
            continue
        for path in root.rglob("*.py"):
            try:
                tree = ast.parse(path.read_text(encoding="utf-8", errors="replace"))
            except SyntaxError:  # not our problem here
                continue
            for mod_name, attr, lineno in _iter_attribute_refs(tree):
                mod = sdks.get(mod_name)
                if mod is None:
                    continue
                checked += 1
                if not hasattr(mod, attr):
                    rel = path.relative_to(_BACKEND)
                    offenders.append(f"{rel}:{lineno} -> {mod_name}.{attr}")

    assert checked > 0, "guard found no SDK references to check — is it still wired up?"
    assert not offenders, (
        "Reference(s) to SDK attributes that do not exist. In an `except` tuple this "
        "raises AttributeError only on the error path and escapes the enclosing "
        "try; at module level it aborts test collection. Offenders:\n  "
        + "\n  ".join(offenders)
    )
