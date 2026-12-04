"""Defensive helpers for case_bundle fields.

case_bundle values occasionally arrive as dicts, lists, or None instead of the
expected string. The helpers here normalize those shapes before text operations
so downstream code does not crash with ``AttributeError: 'dict' object has no
attribute 'lower'`` or similar (L-4 class of bugs).
"""

from __future__ import annotations

from typing import Any, Dict


def get_case_text(case_bundle: Dict[str, Any]) -> str:
    """Return the canonical raw case text from a case_bundle.

    Keys tried in priority order matching how the endpoint populates them:
      case_history_text → raw_text → _raw_text → case_text → ""
    """
    return (
        case_bundle.get("case_history_text")
        or case_bundle.get("raw_text")
        or case_bundle.get("_raw_text")
        or case_bundle.get("case_text")
        or ""
    )


def safe_lower(value: Any) -> str:
    """Return ``value`` coerced to a lower-cased string.

    - ``None``                -> ``""``
    - ``str``                 -> ``value.lower()``
    - ``dict``                -> lowercased ``name``/``condition``/``text`` field
    - ``list``/``tuple``      -> recurse and join with spaces
    - anything else           -> ``str(value).lower()``
    """
    if value is None:
        return ""
    if isinstance(value, str):
        return value.lower()
    if isinstance(value, dict):
        return str(value.get("name") or value.get("condition") or value.get("text") or "").lower()
    if isinstance(value, (list, tuple)):
        return " ".join(safe_lower(item) for item in value)
    return str(value).lower()
