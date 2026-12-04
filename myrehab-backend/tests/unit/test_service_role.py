import pytest


def test_missing_and_blank_service_role_default_to_full() -> None:
    from app.core.service_role import ServiceRole, get_service_role

    assert get_service_role() is ServiceRole.FULL
    assert get_service_role("") is ServiceRole.FULL
    assert get_service_role("   ") is ServiceRole.FULL


@pytest.mark.parametrize("raw", ["full", "mobile_api"])
def test_exact_service_roles_are_accepted(raw: str) -> None:
    from app.core.service_role import ServiceRole, get_service_role

    assert get_service_role(raw) is ServiceRole(raw)


@pytest.mark.parametrize("raw", ["FULL", "mobile", "worker", " full "])
def test_unknown_service_role_fails_closed_without_environment_dump(raw: str) -> None:
    from app.core.service_role import get_service_role

    with pytest.raises(RuntimeError, match=raw) as exc_info:
        get_service_role(raw)

    assert "SECRET_KEY" not in str(exc_info.value)
