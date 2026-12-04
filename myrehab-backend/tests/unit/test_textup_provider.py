import httpx
import pytest

from app.services import sms_service as sms_mod
from app.services.sms_service import TextUpSMSProvider


def _resp(status: int, json_body: dict | None = None) -> httpx.Response:
    return httpx.Response(status_code=status, json=json_body if json_body is not None else {})


@pytest.fixture
def textup_settings(monkeypatch):
    monkeypatch.setattr(sms_mod.settings, "TEXTUP_EMAIL", "user@example.com")
    monkeypatch.setattr(sms_mod.settings, "TEXTUP_PASSWORD", "secret")
    monkeypatch.setattr(sms_mod.settings, "TEXTUP_USER_ID", "")
    monkeypatch.setattr(sms_mod.settings, "TEXTUP_NICKNAME_ID", "")
    monkeypatch.setattr(sms_mod.settings, "TEXTUP_AUTH_BASE_URL", "https://api-auth.textup.uz")
    monkeypatch.setattr(sms_mod.settings, "TEXTUP_SMS_BASE_URL", "https://sms-api.textup.uz")


def test_phone_normalization():
    f = TextUpSMSProvider._to_textup_phone
    assert f("901234567") == "+998901234567"
    assert f("+998901234567") == "+998901234567"
    assert f("998901234567") == "+998901234567"
    assert f("+998 90 123 45 67") == "+998901234567"
    assert f("") == ""


@pytest.mark.asyncio
async def test_login_then_send_success(textup_settings):
    provider = TextUpSMSProvider()
    calls = []

    async def fake_post(base_url, endpoint, *, json_body, token=None):
        calls.append((base_url, endpoint, json_body, token))
        if endpoint == provider.LOGIN_ENDPOINT:
            return _resp(200, {"accessToken": "jwt-abc", "user": {"id": "user-123"}})
        return _resp(200, {"smsId": "sms-999"})

    provider._post_json = fake_post
    ok = await provider.send("901234567", "code 123456")

    assert ok is True
    assert provider.last_request_id == "sms-999"
    send_call = [c for c in calls if c[1] == provider.SEND_ENDPOINT][0]
    body = send_call[2]
    assert body["userId"] == "user-123"
    assert body["recipients"] == ["+998901234567"]
    assert "nicknameId" not in body
    assert "templateId" not in body
    assert send_call[3] == "jwt-abc"  # login-issued token is used on the send call


@pytest.mark.asyncio
async def test_token_cached_across_sends(textup_settings):
    provider = TextUpSMSProvider()
    login_count = 0

    async def fake_post(base_url, endpoint, *, json_body, token=None):
        nonlocal login_count
        if endpoint == provider.LOGIN_ENDPOINT:
            login_count += 1
            return _resp(200, {"accessToken": "jwt", "user": {"id": "u"}})
        return _resp(200, {"smsId": "s"})

    provider._post_json = fake_post
    await provider.send("901234567", "a")
    await provider.send("901234567", "b")
    assert login_count == 1


@pytest.mark.asyncio
async def test_401_triggers_relogin_and_retry(textup_settings):
    provider = TextUpSMSProvider()
    provider.token = "stale"
    provider.user_id = "u"
    send_attempts = 0

    async def fake_post(base_url, endpoint, *, json_body, token=None):
        nonlocal send_attempts
        if endpoint == provider.LOGIN_ENDPOINT:
            return _resp(200, {"accessToken": "fresh", "user": {"id": "u"}})
        send_attempts += 1
        if token == "stale":
            return _resp(401, {"message": "Token invalid"})
        return _resp(200, {"smsId": "ok"})

    provider._post_json = fake_post
    ok = await provider.send("901234567", "x")

    assert ok is True
    assert send_attempts == 2
    assert provider.last_request_id == "ok"


@pytest.mark.asyncio
async def test_missing_credentials_returns_false(monkeypatch):
    monkeypatch.setattr(sms_mod.settings, "TEXTUP_EMAIL", "")
    monkeypatch.setattr(sms_mod.settings, "TEXTUP_PASSWORD", "")
    provider = TextUpSMSProvider()
    called = False

    async def fake_post(*a, **k):
        nonlocal called
        called = True
        return _resp(200, {})

    provider._post_json = fake_post
    ok = await provider.send("901234567", "x")

    assert ok is False
    assert provider.last_error == "TextUp credentials not configured"
    assert called is False


@pytest.mark.asyncio
async def test_user_id_override_wins(monkeypatch, textup_settings):
    monkeypatch.setattr(sms_mod.settings, "TEXTUP_USER_ID", "override-id")
    provider = TextUpSMSProvider()
    captured = {}

    async def fake_post(base_url, endpoint, *, json_body, token=None):
        if endpoint == provider.LOGIN_ENDPOINT:
            return _resp(200, {"accessToken": "jwt", "user": {"id": "login-id"}})
        captured.update(json_body)
        return _resp(200, {"smsId": "s"})

    provider._post_json = fake_post
    await provider.send("901234567", "x")
    assert captured["userId"] == "override-id"


@pytest.mark.asyncio
async def test_nickname_id_included_when_set(monkeypatch, textup_settings):
    monkeypatch.setattr(sms_mod.settings, "TEXTUP_NICKNAME_ID", "nick-uuid")
    provider = TextUpSMSProvider()
    captured = {}

    async def fake_post(base_url, endpoint, *, json_body, token=None):
        if endpoint == provider.LOGIN_ENDPOINT:
            return _resp(200, {"accessToken": "jwt", "user": {"id": "u"}})
        captured.update(json_body)
        return _resp(200, {"smsId": "s"})

    provider._post_json = fake_post
    await provider.send("901234567", "x")
    assert captured["nicknameId"] == "nick-uuid"


@pytest.mark.asyncio
async def test_template_id_included_when_the_message_matches_that_template(
    monkeypatch, textup_settings
):
    """The approved OTP message carries the id — the flow that works keeps working.

    This test previously sent the message "x" and asserted the id was attached
    anyway. That pinned the DEFECT as expected behaviour: `TEXTUP_TEMPLATE_ID`
    names ONE approved template, and stamping it onto arbitrary text makes the
    provider reject the send. Measured on production: 93 `account_setup_link`
    jobs dead-lettered with "message does not match template pattern", silent
    since 2026-07-27.
    """
    from app.services.sms_templates import SMS_TEMPLATES

    monkeypatch.setattr(sms_mod.settings, "TEXTUP_TEMPLATE_ID", "tmpl-uuid")
    provider = TextUpSMSProvider()
    captured = {}

    async def fake_post(base_url, endpoint, *, json_body, token=None):
        if endpoint == provider.LOGIN_ENDPOINT:
            return _resp(200, {"accessToken": "jwt", "user": {"id": "u"}})
        captured.update(json_body)
        return _resp(200, {"smsId": "s"})

    provider._post_json = fake_post
    otp_message = SMS_TEMPLATES["register_otp"]["uz"].replace("{otp}", "123456")
    await provider.send("901234567", otp_message)
    assert captured["templateId"] == "tmpl-uuid"


@pytest.mark.asyncio
async def test_template_id_omitted_when_the_message_is_not_that_template(
    monkeypatch, textup_settings
):
    """A non-matching message must NOT carry the id.

    Attaching it guarantees rejection, so omitting it is strictly better: the
    send may still be refused by a moderated account, but it fails visibly
    instead of being retried five times into a dead letter.
    """
    from app.services.sms_templates import SMS_TEMPLATES

    monkeypatch.setattr(sms_mod.settings, "TEXTUP_TEMPLATE_ID", "tmpl-uuid")
    provider = TextUpSMSProvider()
    captured = {}

    async def fake_post(base_url, endpoint, *, json_body, token=None):
        if endpoint == provider.LOGIN_ENDPOINT:
            return _resp(200, {"accessToken": "jwt", "user": {"id": "u"}})
        captured.update(json_body)
        return _resp(200, {"smsId": "s"})

    provider._post_json = fake_post
    setup_link = SMS_TEMPLATES["account_setup_link"]["uz"].replace(
        "{url}", "https://uzcure.com/s/a"
    )
    await provider.send("901234567", setup_link)
    assert "templateId" not in captured, (
        "this is the 93-job defect: the OTP templateId was stamped on an "
        "account-setup link and the provider rejected every one"
    )


@pytest.mark.asyncio
async def test_400_error_maps_to_last_error(textup_settings):
    provider = TextUpSMSProvider()

    async def fake_post(base_url, endpoint, *, json_body, token=None):
        if endpoint == provider.LOGIN_ENDPOINT:
            return _resp(200, {"accessToken": "jwt", "user": {"id": "u"}})
        return _resp(400, {"message": "Invalid parameters"})

    provider._post_json = fake_post
    ok = await provider.send("901234567", "x")

    assert ok is False
    assert provider.last_error == "Invalid parameters"


@pytest.mark.asyncio
async def test_login_failure_returns_false(textup_settings):
    provider = TextUpSMSProvider()

    async def fake_post(base_url, endpoint, *, json_body, token=None):
        return _resp(401, {"message": "Bad credentials"})

    provider._post_json = fake_post
    ok = await provider.send("901234567", "x")

    assert ok is False
    assert provider.last_error == "Bad credentials"


@pytest.mark.asyncio
async def test_2xx_without_sms_id_is_failure(textup_settings):
    provider = TextUpSMSProvider()

    async def fake_post(base_url, endpoint, *, json_body, token=None):
        if endpoint == provider.LOGIN_ENDPOINT:
            return _resp(200, {"accessToken": "jwt", "user": {"id": "u"}})
        return _resp(200, {})  # 2xx but no smsId

    provider._post_json = fake_post
    ok = await provider.send("901234567", "x")
    assert ok is False
    assert provider.last_request_id is None
    assert provider.last_error


@pytest.mark.asyncio
async def test_numeric_sms_id_coerced_to_str(textup_settings):
    provider = TextUpSMSProvider()

    async def fake_post(base_url, endpoint, *, json_body, token=None):
        if endpoint == provider.LOGIN_ENDPOINT:
            return _resp(200, {"accessToken": "jwt", "user": {"id": "u"}})
        return _resp(200, {"smsId": 123456})

    provider._post_json = fake_post
    ok = await provider.send("901234567", "x")
    assert ok is True
    assert provider.last_request_id == "123456"


@pytest.mark.asyncio
async def test_login_and_send_hit_correct_hosts(textup_settings):
    provider = TextUpSMSProvider()
    hosts = {}

    async def fake_post(base_url, endpoint, *, json_body, token=None):
        hosts[endpoint] = base_url
        if endpoint == provider.LOGIN_ENDPOINT:
            return _resp(200, {"accessToken": "jwt", "user": {"id": "u"}})
        return _resp(200, {"smsId": "s"})

    provider._post_json = fake_post
    await provider.send("901234567", "x")
    assert hosts[provider.LOGIN_ENDPOINT] == "https://api-auth.textup.uz"
    assert hosts[provider.SEND_ENDPOINT] == "https://sms-api.textup.uz"


@pytest.mark.asyncio
async def test_network_error_on_login_returns_false(textup_settings):
    provider = TextUpSMSProvider()

    async def fake_post(base_url, endpoint, *, json_body, token=None):
        return None  # transport returns None on a caught RequestError

    provider._post_json = fake_post
    ok = await provider.send("901234567", "x")
    assert ok is False


@pytest.mark.asyncio
async def test_missing_user_id_returns_false(textup_settings):
    provider = TextUpSMSProvider()

    async def fake_post(base_url, endpoint, *, json_body, token=None):
        if endpoint == provider.LOGIN_ENDPOINT:
            return _resp(200, {"accessToken": "jwt"})  # no user object -> no user.id
        return _resp(200, {"smsId": "s"})

    provider._post_json = fake_post
    ok = await provider.send("901234567", "x")
    assert ok is False
    assert "userId" in (provider.last_error or "")
