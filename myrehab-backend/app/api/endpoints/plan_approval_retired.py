"""The legacy RehabPlan approval lifecycle, retired on the web API (S4).

`app/api/endpoints/plan_approval.py` (validate, approve, reject, create-version,
versions, activate, pending) is a second plan lifecycle beside the v2 generation
job: `/{plan_id}/approve` moved a RehabPlan to APPROVED through its own
`validate_plan_safety` and `_apply_fortress_gating`, not through the v2 approval
use case (approval readiness, findings decisions, the four-language gate, the
signed artifact). Staging 2026-10-11 (staging-probes/S4b/before.txt): all of its
routes were mounted on the web API. The web never calls them (apps/web approves
through /api/plans/jobs/{job_id}/approve, the one approval authority).

The web API mounts this router at /api/plan-approval instead: every method and
path answers 410 to a signed-in caller, and the handler holds no database
session, so it cannot write. The legacy module stays only for the mobile service
manifest (app/bootstrap/mobile_routes.py), which is outside the web scope.
"""

from fastapi import APIRouter, Depends, HTTPException

from app.api.deps import get_current_user

router = APIRouter()

LEGACY_PLAN_APPROVAL_RETIRED = {
    "code": "LEGACY_PLAN_APPROVAL_RETIRED",
    "message": "Plans are generated, reviewed and approved through /api/plans/jobs.",
}


@router.api_route(
    "/{legacy_path:path}",
    methods=["GET", "POST", "PUT", "PATCH", "DELETE"],
    status_code=410,
    include_in_schema=False,
)
def legacy_plan_approval_retired(legacy_path: str, current_user=Depends(get_current_user)):
    raise HTTPException(status_code=410, detail=LEGACY_PLAN_APPROVAL_RETIRED)
