from datetime import datetime, timezone
from fastapi.testclient import TestClient
def test_teleconsult_routes_exist():
    from app.api.endpoints.teleconsult import router
    routes = {r.path for r in router.routes}
    assert "/my/sessions" in routes
    assert "/book" in routes
    assert "/my/sessions/{session_id}/feedback" in routes
    assert "/doctor/sessions" in routes
    assert "/doctor/sessions/{session_id}" in routes
    assert "/doctor/sessions/{session_id}/decision" in routes
    assert "/doctor/sessions/{session_id}/start" in routes
    assert "/doctor/sessions/{session_id}/complete" in routes
    assert "/doctor/sessions/{session_id}/recording" in routes
    assert "/patient/sessions/{session_id}/join" in routes
    assert "/patient/sessions/{session_id}/cancel" in routes
    assert "/doctor/availability" in routes
def _request_without_auth(method: str, path: str, json_payload: dict | None = None) -> int:
    from app.main import app
    client = TestClient(app)
    if method == "GET":
        return client.get(path).status_code
    if method == "POST":
        return client.post(path, json=json_payload).status_code
    if method == "PUT":
        return client.put(path, json=json_payload).status_code
    if method == "PATCH":
        return client.patch(path, json=json_payload).status_code
    if method == "DELETE":
        return client.delete(path).status_code
    raise AssertionError(f"Unsupported method: {method}")
def test_teleconsult_auth_required():
    assert _request_without_auth("GET", "/api/teleconsult/my/sessions") in [401, 404]
    assert _request_without_auth("POST", "/api/teleconsult/book", {"doctor_id": 1, "scheduled_at": datetime.now(timezone.utc).isoformat()}) in [401, 404, 422]
    assert _request_without_auth("POST", "/api/teleconsult/doctor/sessions/1/start") in [401, 404]
    assert _request_without_auth("POST", "/api/teleconsult/patient/sessions/1/join") in [401, 404]
    assert _request_without_auth("POST", "/api/teleconsult/doctor/sessions/1/recording", {"is_recorded": True}) in [401, 404, 422]


def test_teleconsult_sessions_pagination_validation() -> None:
    status = _request_without_auth("GET", "/api/teleconsult/my/sessions?limit=0")
    assert status in [401, 422]


