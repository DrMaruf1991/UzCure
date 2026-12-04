import unittest.mock as mock

import jwt

from app.services.zoom_video_sdk import generate_video_sdk_token


@mock.patch("app.services.zoom_video_sdk.SDK_KEY", "fake_sdk_key_32_chars_long_12345678")
@mock.patch("app.services.zoom_video_sdk.SDK_SECRET", "fake_sdk_secret_32_chars_long_12345678")
@mock.patch("app.services.zoom_video_sdk.settings.ZOOM_VIDEO_SDK_TOKEN_TTL_SECONDS", 3600)
def test_generate_video_sdk_token_contains_required_zoom_claims():
    token = generate_video_sdk_token(
        session_name="teleconsult_123",
        role=1,
        user_identity="user_123",
        session_key="clinic_456",
    )

    assert isinstance(token, str)
    assert len(token) > 20

    payload = jwt.decode(token, "fake_sdk_secret_32_chars_long_12345678", algorithms=["HS256"])
    assert payload["app_key"] == "fake_sdk_key_32_chars_long_12345678"
    assert payload["tpc"] == "teleconsult_123"
    assert payload["role_type"] == 1
    assert payload["version"] == 1
    assert payload["user_key"] == "user_123"
    assert payload["session_key"] == "clinic_456"
    assert payload["exp"] - payload["iat"] == 3600


@mock.patch("app.services.zoom_video_sdk.SDK_KEY", "fake_sdk_key_32_chars_long_12345678")
@mock.patch("app.services.zoom_video_sdk.SDK_SECRET", "fake_sdk_secret_32_chars_long_12345678")
def test_generate_video_sdk_token_omits_optional_claims_when_not_set():
    token = generate_video_sdk_token(session_name="mdt_1", role=0)
    payload = jwt.decode(token, "fake_sdk_secret_32_chars_long_12345678", algorithms=["HS256"])

    assert payload["role_type"] == 0
    assert "user_key" not in payload
    assert "session_key" not in payload


@mock.patch("app.services.zoom_video_sdk.SDK_KEY", "")
@mock.patch("app.services.zoom_video_sdk.SDK_SECRET", "")
def test_generate_video_sdk_token_returns_empty_when_credentials_missing():
    assert generate_video_sdk_token(session_name="teleconsult_1", role=0) == ""


@mock.patch("app.services.zoom_video_sdk.SDK_KEY", "fake_sdk_key_32_chars_long_12345678")
@mock.patch("app.services.zoom_video_sdk.SDK_SECRET", "fake_sdk_secret_32_chars_long_12345678")
def test_generate_video_sdk_token_rejects_invalid_role():
    assert generate_video_sdk_token(session_name="teleconsult_1", role=2) == ""



@mock.patch("app.services.zoom_video_sdk.SDK_KEY", "fake_sdk_key_32_chars_long_12345678")
@mock.patch("app.services.zoom_video_sdk.SDK_SECRET", "fake_sdk_secret_32_chars_long_12345678")
def test_a_webrtc_token_asks_for_webrtc_video_and_audio_and_others_do_not():
    secret = "fake_sdk_secret_32_chars_long_12345678"
    webrtc = jwt.decode(generate_video_sdk_token(session_name="mdt_1", role=0, webrtc=True), secret, algorithms=["HS256"])
    plain = jwt.decode(generate_video_sdk_token(session_name="teleconsult_1", role=0), secret, algorithms=["HS256"])

    assert (webrtc["video_webrtc_mode"], webrtc["audio_webrtc_mode"]) == (1, 1)
    assert "video_webrtc_mode" not in plain and "audio_webrtc_mode" not in plain
