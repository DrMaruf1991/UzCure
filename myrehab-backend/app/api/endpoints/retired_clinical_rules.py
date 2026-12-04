"""Web API surfaces that decided clinical questions with hardcoded rules, retired (S9).

Product principle (UZCURE-PRODUCT-PRINCIPLE.md): the exercise registry, its instructions and
videos are the only hardcoded clinical content (P2); condition, risk and domain come from the
LLM reading the case, never from keyword or threshold rules, and a path with no LLM step fails
closed (P6). Each surface below had no LLM step and answered a clinical question from a table
in code. Staging 2026-10-11 (staging-probes/S9b/before.txt): all were mounted on the web API;
none has a web caller (apps/web) and none is mounted by the mobile service.

* /api/dpi                     DPI "deterioration risk" score and level from fixed weights
                               (DpiAssessment.calculate_dpi_score) plus threshold-triggered
                               recommendations (fall > 10, adherence > 5, mobility > 5).
* /api/pose                    pose sessions judged against EXERCISE_RULES angle/pain limits.
* /api/v1/exercise-monitoring  the same EXERCISE_RULES table served and applied.
* /api/v1/trajectory           "expected" recovery curves per condition and scale
                               (EXPECTED_TRAJECTORIES) and deviation alerts against them.
* /api/mpib                    a red-team test harness (disease-keyed attack prompts)
                               reachable in the runtime.

Every method and path under each prefix answers 410 to a signed-in caller; the handler holds
no database session, so nothing can be read or written through it.
"""

from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException

from app.api.deps import get_current_user


def retired_surface(code: str, message: str) -> APIRouter:
    router = APIRouter()

    @router.api_route(
        "/{legacy_path:path}",
        methods=["GET", "POST", "PUT", "PATCH", "DELETE"],
        status_code=410,
        include_in_schema=False,
    )
    def retired(legacy_path: str, current_user=Depends(get_current_user)):
        raise HTTPException(status_code=410, detail={"code": code, "message": message})

    return router


_NO_RULE = "UzCure derives clinical risk and expectations from the case and retrieved evidence, never from a fixed rule."

RETIRED_SURFACES: tuple[tuple[str, APIRouter], ...] = (
    ("/api/dpi", retired_surface("DPI_RISK_SCORE_RETIRED", _NO_RULE)),
    ("/api/pose", retired_surface("POSE_RULES_RETIRED", _NO_RULE)),
    ("/api/v1/exercise-monitoring", retired_surface("EXERCISE_MONITORING_RULES_RETIRED", _NO_RULE)),
    ("/api/v1/trajectory", retired_surface("EXPECTED_TRAJECTORY_RETIRED", _NO_RULE)),
    ("/api/mpib", retired_surface("TEST_HARNESS_NOT_IN_RUNTIME", "A red-team test harness is not part of the service.")),
)
