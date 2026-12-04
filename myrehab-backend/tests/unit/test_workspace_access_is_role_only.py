"""Owner, 2026-10-09: the per-language doctor workspace option is removed end to end.

The web sends only `{role}` (apps/web/src/components/uzcure/login/workspace-role-access.tsx).
`doctor_language`, `doctor_workspace_phone` and WORKSPACE_ACCESS_DOCTOR_{EN,RU,UZ,UZ_CYRL}_PHONE
must not come back: the field is refused (not ignored), and no code or setting names it.
"""

from __future__ import annotations

import importlib.util
from pathlib import Path

import pytest
from pydantic import ValidationError

from app.core.config import Settings
from app.schemas.auth import WorkspaceAccessRequest

ROOT = Path(__file__).resolve().parents[2]
REMOVED = ("doctor_language", "doctor_workspace_phone", "WORKSPACE_ACCESS_DOCTOR_EN_PHONE",
           "WORKSPACE_ACCESS_DOCTOR_RU_PHONE", "WORKSPACE_ACCESS_DOCTOR_UZ_PHONE",
           "WORKSPACE_ACCESS_DOCTOR_UZ_CYRL_PHONE")


def test_role_only_request_is_accepted():
    assert WorkspaceAccessRequest(role="doctor").role == "doctor"


@pytest.mark.parametrize("language", ["en", "ru", "uz", "uz-Cyrl"])
def test_doctor_language_is_refused_not_ignored(language):
    with pytest.raises(ValidationError):
        WorkspaceAccessRequest(role="doctor", doctor_language=language)


def test_no_setting_or_module_names_the_per_language_doctor():
    assert not set(REMOVED) & set(Settings.model_fields)
    assert importlib.util.find_spec("app.core.workspace_doctors") is None


def test_no_application_code_names_the_removed_option():
    hits = [
        f"{p.relative_to(ROOT).as_posix()}:{name}"
        for p in (ROOT / "app").rglob("*.py")
        for name in REMOVED
        if name in p.read_text(encoding="utf-8", errors="replace")
    ]
    assert hits == []
