from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.core.security import create_access_token
from app.middleware.workspace_read_only import WorkspaceReadOnlyMiddleware


def _client() -> TestClient:
    app = FastAPI()
    app.add_middleware(WorkspaceReadOnlyMiddleware)

    @app.get("/api/resource")
    def read_resource():
        return {"ok": True}

    @app.post("/api/resource")
    def mutate_resource():
        return {"ok": True}

    return TestClient(app)


def test_workspace_token_can_read_but_cannot_mutate():
    token = create_access_token(
        subject="7",
        role="admin",
        workspace_read_only=True,
    )
    client = _client()
    headers = {"Authorization": f"Bearer {token}"}

    assert client.get("/api/resource", headers=headers).status_code == 200
    blocked = client.post("/api/resource", headers=headers)
    assert blocked.status_code == 403
    assert blocked.json()["error"]["code"] == "WORKSPACE_READ_ONLY"


def test_normal_token_is_not_restricted():
    token = create_access_token(subject="7", role="admin")
    response = _client().post(
        "/api/resource",
        headers={"Authorization": f"Bearer {token}"},
    )
    assert response.status_code == 200
