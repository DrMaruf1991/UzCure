from io import BytesIO
from urllib.error import HTTPError

from app.scripts.check_canonical_registry_integrity import inspect_media_delivery


class Response(BytesIO):
    status = 200
    headers = {"Content-Type": "video/mp4", "Content-Length": "128"}


def test_delivery_gate_checks_head_once_and_does_not_log_signed_url():
    calls = []

    def opener(request, timeout):
        calls.append((request.get_method(), timeout))
        if "missing" in request.full_url:
            raise HTTPError(request.full_url, 404, "missing", {}, None)
        return Response()

    result = inspect_media_delivery([
        ("found", "https://example.com/approved.mp4?sig=secret"),
        ("missing", "https://example.com/missing.mp4?sig=secret"),
    ], opener)
    assert calls == [("HEAD", 20), ("HEAD", 20)]
    assert result["tested"] == 2
    assert result["failures"] == [{"id": "missing", "kind": "unreachable_internal_video", "error": "HTTPError"}]
    assert "secret" not in str(result)


def test_html_success_is_not_a_playable_video():
    response = Response()
    response.headers = {"Content-Type": "text/html", "Content-Length": "128"}
    result = inspect_media_delivery([("wrong", "https://example.com/asset")], lambda request, timeout: response)
    assert result["failures"] == [{"id": "wrong", "kind": "unplayable_internal_video", "status": 200}]


def test_no_video_expected_does_not_create_a_failure():
    assert inspect_media_delivery([])["failures"] == []
