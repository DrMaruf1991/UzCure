from enum import StrEnum


class ServiceRole(StrEnum):
    FULL = "full"
    MOBILE_API = "mobile_api"


def get_service_role(raw: str | None = None) -> ServiceRole:
    value = raw if raw is not None else "full"
    if not value.strip():
        value = "full"
    try:
        return ServiceRole(value)
    except ValueError as exc:
        raise RuntimeError(f"Unsupported SERVICE_ROLE: {value!r}") from exc
