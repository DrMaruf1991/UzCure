"""HTTP resource registration cannot silently discard clinical ownership."""

import pytest
from sqlalchemy import text

from tests.unit.test_source_permission_admin_api import boundary as boundary_fixture
from tests.unit.test_source_permission_repository import draft

boundary = boundary_fixture


@pytest.mark.parametrize("clinical", [
    {"patient_id":10}, {"job_id":"job-1"}, {"plan_revision":0},
    {"exercise_fingerprint":"f"*64},
])
def test_http_resource_owner_cannot_be_discarded(boundary, clinical):
    client, db, _ = boundary
    scope = draft().scope.model_dump(mode="json")
    scope["context"] = {"clinic_id":1,**clinical}
    response = client.post("/source-permissions/resources",json={"scope":scope,"public":False})
    assert response.status_code == 403
    assert db.execute(text("SELECT count(*) FROM source_permission_resources")).scalar_one() == 0


def test_http_clinic_catalogue_identity_still_registers(boundary):
    client, db, _ = boundary
    scope = draft().scope.model_dump(mode="json")
    scope["context"] = {"clinic_id":1}
    response = client.post("/source-permissions/resources",json={"scope":scope,"public":False})
    assert response.status_code == 201,response.text
    row = db.execute(text("SELECT clinic_id,scope_key FROM source_permission_resources")).one()
    assert row == (1,"clinic:1")
