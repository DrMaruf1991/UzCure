"""Explicit staging-only capability for the administrator demo workspace."""

from app.core.config import settings


def staging_system_admin_access_enabled(hostname: str | None) -> bool:
    return bool(
        settings.WORKSPACE_ACCESS_ENABLED
        and settings.WORKSPACE_SYSTEM_ADMIN_ACCESS_ENABLED
        and hostname == "api-staging.uzcure.com"
    )
