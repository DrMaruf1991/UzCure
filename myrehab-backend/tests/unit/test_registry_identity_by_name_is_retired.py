"""RC-031 host half: no API resolves a registry exercise by name, and a refused
registry write is a 409 that writes nothing.

Reproduced LIVE first (preview, read-only, 2026-10-09): the deployed
ExerciseLinker behind POST /api/constraints/auto-link-videos resolved
"Dead Bug Exercise" to SPINE_LBP_DEAD_BUG_001 (very_low) although
SPINE_DEAD_BUG_001 (low) carries the same name in the same specialty.
"""

from __future__ import annotations

import pytest


def test_the_name_based_video_linker_route_is_not_served():
    from app.main import app

    # The schema of every mounted API route (app.routes nests included routers).
    paths = set(app.openapi()["paths"])
    assert "/api/constraints/auto-link-videos" not in paths
    # The rest of the constraints API is still served.
    assert "/api/constraints/check-exercise" in paths


def test_a_refused_registry_write_is_a_409_and_is_rolled_back():
    from fastapi import HTTPException

    from app.api.endpoints.admin_registry import _commit_registry_write
    from app.core.registry_identity import ConflictGroup, RegistryIdentityConflictError

    group = ConflictGroup("pelvic tilt", "msk", (("A", "low"), ("B", "high")))

    class _Db:
        rolled_back = False

        def commit(self):
            raise RegistryIdentityConflictError([group])

        def rollback(self):
            self.rolled_back = True

    db = _Db()
    with pytest.raises(HTTPException) as caught:
        _commit_registry_write(db)
    assert caught.value.status_code == 409
    assert caught.value.detail["code"] == "REGISTRY_IDENTITY_CONFLICT"
    assert caught.value.detail["conflict_groups"][0]["members"] == [
        {"exercise_id": "A", "safety_level": "low"}, {"exercise_id": "B", "safety_level": "high"}]
    assert db.rolled_back
