"""LLM model + token constants.

Extracted from `services/claude_rehab_engine.py` so callers that need only the
model name (plan persistence, audit log) do not have to import the legacy
6 000-line engine module.
"""

from __future__ import annotations

from app.core.config import get_settings


MODEL_NAME: str = get_settings().CLAUDE_MODEL
MAX_TOKENS: int = 12288


__all__ = ["MAX_TOKENS", "MODEL_NAME"]
