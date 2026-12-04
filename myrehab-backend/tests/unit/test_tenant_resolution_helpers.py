from app.api.deps.tenant import _normalize_host


def test_normalize_host_strips_port_and_lowercases():
    assert _normalize_host("ClinicA.EXAMPLE.com:8000") == "clinica.example.com"


def test_normalize_host_handles_none_or_empty():
    assert _normalize_host(None) is None
    assert _normalize_host("") is None

