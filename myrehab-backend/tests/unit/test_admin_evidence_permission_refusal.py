"""The admin HTTP contract must preserve source-authority refusal."""
from types import SimpleNamespace
from fastapi import FastAPI
from fastapi.testclient import TestClient
import pytest
from app.api.endpoints import admin_evidence_cache as api


@pytest.mark.parametrize('path,body', [('/ingest', {'condition':'synthetic'}), ('/bulk-ingest', None)])
def test_real_unsupported_service_authority_is_an_explicit_http_refusal(path, body):
    app = FastAPI()
    app.include_router(api.router)
    app.dependency_overrides[api.get_db] = lambda: object()
    for route in api.router.routes:
        if route.endpoint in (api.ingest_single, api.bulk_ingest):
            auth = next(d.call for d in route.dependant.dependencies if d.name == 'current_user')
            app.dependency_overrides[auth] = lambda: SimpleNamespace(id=7, role='admin')
    with TestClient(app) as client:
        response = client.post(path, json=body)
    assert response.status_code == 403, response.text
    assert response.json() == {'detail': {'code':'SOURCE_PERMISSION_REQUIRED', 'message':'Source ingestion requires reviewed service authority.'}}
