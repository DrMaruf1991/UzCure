from app.main import app


def _resolve_schema(openapi: dict, schema: dict) -> dict:
    if "$ref" not in schema:
        return schema
    ref = schema["$ref"]
    prefix = "#/components/schemas/"
    assert ref.startswith(prefix), f"Unexpected schema ref: {ref}"
    return openapi["components"]["schemas"][ref[len(prefix) :]]


def test_auth_endpoints_from_screenshot_exist_with_expected_methods():
    openapi = app.openapi()
    paths = openapi.get("paths", {})

    expected = {
        "/api/auth/otp/resend": {"post"},
        "/api/auth/login": {"post"},
        "/api/auth/register": {"post"},
        "/api/auth/register/verify": {"post"},
        "/api/auth/password/forgot": {"post"},
        "/api/auth/password/verify": {"post"},
        "/api/auth/password/reset": {"post"},
        "/api/auth/refresh": {"post"},
        "/api/auth/session-context": {"get"},
        "/api/auth/me": {"get"},
        # /api/auth/telegram/link removed — Telegram auth channel intentionally dropped
        "/api/auth/sessions": {"get"},
        "/api/auth/logout": {"post"},
    }

    missing = [path for path in expected if path not in paths]
    assert not missing, f"Missing auth paths in OpenAPI: {missing}"

    for path, methods in expected.items():
        declared = set(paths[path].keys())
        assert methods.issubset(declared), f"Path {path} missing methods {methods - declared}"


def test_register_init_response_contract_exposes_registration_id_only():
    openapi = app.openapi()
    register_op = openapi["paths"]["/api/auth/register"]["post"]
    schema = register_op["responses"]["200"]["content"]["application/json"]["schema"]
    resolved = _resolve_schema(openapi, schema)

    props = resolved.get("properties", {})
    assert "status" in props
    assert "registration_id" in props
    assert "expires_in" in props
    assert "message" in props
    assert "otp_code" in props


def test_register_request_contract_requires_phone():
    """AUTH-2: Register requires phone (email removed — phone-only auth)."""
    openapi = app.openapi()
    register_op = openapi["paths"]["/api/auth/register"]["post"]
    req_schema = register_op["requestBody"]["content"]["application/json"]["schema"]
    resolved = _resolve_schema(openapi, req_schema)

    props = resolved.get("properties", {})
    required = set(resolved.get("required", []))

    assert "phone" in props, "phone field must exist in RegisterRequest"
    assert "email" not in props, "email field must not exist in RegisterRequest"
    assert "phone" in required, "phone must be required"
    assert "password" in required, "password must be required"
    assert "full_name" in required, "full_name must be required"


def test_register_verify_response_contract_returns_tokens():
    openapi = app.openapi()
    verify_op = openapi["paths"]["/api/auth/register/verify"]["post"]
    schema = verify_op["responses"]["200"]["content"]["application/json"]["schema"]
    resolved = _resolve_schema(openapi, schema)

    props = resolved.get("properties", {})
    assert "access_token" in props
    assert "refresh_token" in props
    assert "token_type" in props
    assert "expires_in" in props
    assert "user_id" in props
    assert "role" in props
    assert "current_clinic_id" in props
    assert "phone_verified" in props


def test_otp_contract_is_exactly_six_digits():
    """The OTP generator emits 6 digits; every client-facing contract must say so.

    The web form previously capped the input at 5 characters, so the 6th digit of
    a real SMS code could not be entered and verification always failed. Pinning
    minLength == maxLength == 6 in the published contract keeps the generator and
    every client (web + mobile) on the same length.
    """
    openapi = app.openapi()

    for path in ("/api/auth/register/verify", "/api/auth/password/verify"):
        req_schema = openapi["paths"][path]["post"]["requestBody"]["content"]["application/json"][
            "schema"
        ]
        otp = _resolve_schema(openapi, req_schema)["properties"]["otp"]
        assert otp["minLength"] == 6, f"{path}: otp minLength is {otp['minLength']}, want 6"
        assert otp["maxLength"] == 6, f"{path}: otp maxLength is {otp['maxLength']}, want 6"


def test_login_response_contract_returns_tokens():
    openapi = app.openapi()
    login_op = openapi["paths"]["/api/auth/login"]["post"]
    schema = login_op["responses"]["200"]["content"]["application/json"]["schema"]
    resolved = _resolve_schema(openapi, schema)

    props = resolved.get("properties", {})
    assert "access_token" in props
    assert "refresh_token" in props
    assert "token_type" in props
    assert "expires_in" in props
    assert "user_id" in props
    assert "role" in props


def test_login_request_contract_uses_phone_not_identifier():
    openapi = app.openapi()
    login_op = openapi["paths"]["/api/auth/login"]["post"]
    req_schema = login_op["requestBody"]["content"]["application/json"]["schema"]
    resolved = _resolve_schema(openapi, req_schema)

    props = resolved.get("properties", {})
    assert "phone" in props
    assert "identifier" not in props
    assert "init_data" not in props
    assert "method" not in props

    required = set(resolved.get("required", []))
    assert "phone" in required


def test_forgot_password_request_contract_uses_only_phone():
    openapi = app.openapi()
    forgot_op = openapi["paths"]["/api/auth/password/forgot"]["post"]
    req_schema = forgot_op["requestBody"]["content"]["application/json"]["schema"]
    resolved = _resolve_schema(openapi, req_schema)

    props = resolved.get("properties", {})
    required = set(resolved.get("required", []))
    assert "phone" in props
    assert "method" not in props
    assert "phone" in required


def test_password_reset_contract_separates_otp_verification_from_password_change():
    openapi = app.openapi()
    paths = openapi["paths"]
    assert "/api/auth/password/verify" in paths

    verify_schema = paths["/api/auth/password/verify"]["post"]["requestBody"]["content"][
        "application/json"
    ]["schema"]
    verify_request = _resolve_schema(openapi, verify_schema)
    assert set(verify_request["required"]) == {"phone", "otp"}
    assert set(verify_request["properties"]) == {"phone", "otp"}

    verify_response_schema = paths["/api/auth/password/verify"]["post"]["responses"]["200"][
        "content"
    ]["application/json"]["schema"]
    verify_response = _resolve_schema(openapi, verify_response_schema)
    assert {"status", "reset_token", "expires_in"}.issubset(verify_response["properties"])

    reset_schema = paths["/api/auth/password/reset"]["post"]["requestBody"]["content"][
        "application/json"
    ]["schema"]
    reset_request = _resolve_schema(openapi, reset_schema)
    assert set(reset_request["required"]) == {
        "reset_token",
        "new_password",
        "confirm_new_password",
    }
    assert "phone" not in reset_request["properties"]
    assert "otp" not in reset_request["properties"]
