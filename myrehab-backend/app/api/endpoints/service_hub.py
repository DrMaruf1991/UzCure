"""
Service Hub -- Wires 6 previously-dead backend services.
=========================================================
These services totaling 1,151 lines were fully built but never exposed
to any API endpoint. Now they have proper endpoints.

NOTE: analytics_service returns PLACEHOLDER data (hardcoded mock stats).
      Real DB queries should replace placeholders in a future iteration.
      All other services use real data/logic.
"""

import logging
from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy.orm import Session

from app.db.database import get_db
from app.api.deps import get_current_user, require_admin, require_patient_access
from app.api.deps.patient_access import assert_patient_access
from app.api.deps.tenant import get_current_clinic_id
from app.models.rehab_plan import RehabPlan
from app.models.user import User

logger = logging.getLogger(__name__)
from app.schemas.responses import (
    DoctorAnalyticsResponse,
    PatientProgressAnalyticsResponse,
    PopulationStatsResponse,
    RiskPatientsResponse,
    PubmedSearchResponse,
    EvidenceLevelResponse,
    PlanValidationResponse,
    PainTrendResponse,
    RedFlagsResponse,
    AgeAdjustmentsResponse,
    EnvironmentExercisesResponse,
)

router = APIRouter()


# ============================================================================
# 1. ANALYTICS SERVICE (returns real data)
# ============================================================================


@router.get("/analytics/doctor/{doctor_id}", response_model=DoctorAnalyticsResponse)
def get_doctor_analytics(
    doctor_id: int,
    db: Session = Depends(get_db),
    current_user=Depends(require_admin()),
):
    """Doctor dashboard statistics. NOTE:"""
    from app.services.analytics_service import get_doctor_dashboard_stats

    stats = get_doctor_dashboard_stats(db, doctor_id)
    return stats


@router.get(
    "/analytics/patient/{patient_id}/progress", response_model=PatientProgressAnalyticsResponse
)
def get_patient_progress(
    patient_id: int,
    _: int = Depends(require_patient_access),
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """Patient progress summary. NOTE:"""
    from app.services.analytics_service import get_patient_progress_summary

    stats = get_patient_progress_summary(db, patient_id)
    return stats


@router.get("/analytics/population", response_model=PopulationStatsResponse)
def get_population_stats(
    db: Session = Depends(get_db),
    current_user=Depends(require_admin()),
):
    """Population health statistics. NOTE:"""
    from app.services.analytics_service import get_population_health_stats

    stats = get_population_health_stats(db)
    return stats


@router.get("/analytics/risk-patients", response_model=RiskPatientsResponse)
def get_risk_patients(
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """Patients at risk. NOTE:"""
    from app.services.analytics_service import get_risk_patients

    patients = get_risk_patients(db, current_user.id)
    return {"patients": patients}


# ============================================================================
# 2. EVIDENCE SEARCH (PubMed API -- needs network access)
# ============================================================================


@router.get("/evidence-search/pubmed", response_model=PubmedSearchResponse)
async def search_pubmed(
    condition: str = Query(..., min_length=2),
    intervention: str = Query(default="rehabilitation"),
    current_user: User = Depends(get_current_user),
):
    """Search PubMed for systematic reviews and RCTs."""
    # NEW-07 FIX: Migrated from deprecated evidence_search to pubmed_service
    from app.services.rehab.pubmed_service import PubMedService

    svc = PubMedService()
    try:
        articles, _audit = await svc.search(condition, intervention)
        results = [a.to_dict() for a in articles]
        return {
            "condition": condition,
            "intervention": intervention,
            "result_count": len(results),
            "results": results,
        }
    except Exception as e:
        logger.error(f"PubMed search failed: {e}")
        raise HTTPException(503, "PubMed search temporarily unavailable")  # P2-10


@router.get("/evidence-search/level", response_model=EvidenceLevelResponse)
async def get_evidence_level(
    exercise: str = Query(...),
    condition: str = Query(...),
    current_user: User = Depends(get_current_user),
):
    """Get evidence level for a specific exercise-condition pair."""
    # NEW-07 FIX: Migrated from deprecated evidence_search to pubmed_service
    from app.services.rehab.pubmed_service import PubMedService

    svc = PubMedService()
    try:
        articles, _audit = await svc.search(condition, exercise)
        results = [a.to_dict() for a in articles]
        sr_count = sum(1 for r in results if "systematic review" in r.get("title", "").lower())
        rct_count = len(results) - sr_count
        if sr_count >= 2:
            level, confidence = "A", "Strong"
        elif sr_count >= 1 or rct_count >= 3:
            level, confidence = "B", "Moderate"
        else:
            level, confidence = "C", "Limited"
        return {
            "level": level,
            "confidence": confidence,
            "sr_count": sr_count,
            "rct_count": rct_count,
            "total_results": len(results),
        }
    except Exception as e:
        logger.error(f"Evidence level lookup failed: {e}")
        raise HTTPException(503, "Evidence lookup temporarily unavailable")  # P2-10


# ============================================================================
# 3. PLAN VALIDATOR (real DB queries)
# ============================================================================


@router.post("/validate/plan/{plan_id}", response_model=PlanValidationResponse)
def validate_plan(
    plan_id: int,
    strict: bool = Query(default=False),
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
    clinic_id: int = Depends(get_current_clinic_id),
):
    """Validate a plan before approval (checks fields, safety, evidence, dosing).

    This route carried NO tenant scoping: its dependencies were `db` and
    `get_current_user` alone, and `plan_validator.py:232` fetches
    `RehabPlan.id == plan_id` with nothing else. Any authenticated user of any
    role could therefore read another clinic's plan validation — its safety
    findings, evidence gaps and dosing issues — by guessing an integer. Its two
    sibling handlers in this file both use `require_patient_access`; this one
    was skipped.

    The plan cannot be scoped directly (clinic_id is nullable on legacy rows),
    so it is scoped through its patient, which is the same guard the siblings
    use and is authoritative.
    """
    from app.services.plan_validator import validate_plan_before_approval

    owner = db.query(RehabPlan.patient_id).filter(RehabPlan.id == plan_id).first()
    if owner is None:
        raise HTTPException(404, "Plan not found")
    assert_patient_access(db, current_user, owner[0], clinic_id)

    try:
        result = validate_plan_before_approval(db, plan_id, strict=strict)
        return result
    except Exception as e:
        logger.error(f"Plan validation failed for plan {plan_id}: {e}")
        raise HTTPException(500, "Validation error")  # P2-10: sanitized


# ============================================================================
# 4. SAFETY MONITOR (real DB queries -- DailyLog, Alert)
# ============================================================================


@router.get("/safety/patient/{patient_id}/pain-trend", response_model=PainTrendResponse)
def get_pain_trend(
    patient_id: int,
    _: int = Depends(require_patient_access),
    days: int = Query(default=7, ge=1, le=90),
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """Analyze patient pain trend over time."""
    from app.services.safety_monitor import SafetyMonitor

    monitor = SafetyMonitor(db)
    return monitor.analyze_pain_trend(patient_id, days)


@router.get("/safety/red-flags/{patient_id}", response_model=RedFlagsResponse)
def check_red_flags(
    patient_id: int,
    _: int = Depends(require_patient_access),
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
    clinic_id: int = Depends(get_current_clinic_id),
):
    """Recorded patient-specific alerts, never a fresh diagnosis or all-clear.

    Patient-plan visibility and caregiver disclosure keep their existing
    authoritative predicates. An empty record does not establish clinical safety.
    """
    if current_user.role == "caregiver":
        from app.models.caregiver import CaregiverAlert, caregiver_alert_filter

        rows = db.query(CaregiverAlert).filter(
            caregiver_alert_filter(db, int(current_user.id), require_alerts_flag=True),
            CaregiverAlert.patient_id == patient_id,
            CaregiverAlert.alert_type == "red_flag",
        ).order_by(CaregiverAlert.created_at.desc(), CaregiverAlert.id.desc()).all()
        alerts = [{"alert": row.title, "detail": row.message, "record_id": row.id}
                  for row in rows]
        return RedFlagsResponse(
            patient_id=patient_id, red_flags=alerts,
            has_red_flags=True if alerts else None,
            status="recorded_alerts" if alerts else "unavailable",
            code=None if alerts else "NO_RECORDED_SAFETY_ASSESSMENT",
            source="caregiver_alert_feed",
        )

    from app.services.patient_plan_access import patient_readable_plans, current_of

    # One snapshot, using the same published-plan/current-version resolver as
    # patient reads. A newer unpublished draft cannot disclose its content.
    plans = patient_readable_plans(db, patient_id=patient_id, clinic_id=clinic_id).all()
    current_id = current_of(plans)
    current = next((row for row in plans if row.id == current_id), None)
    alerts = []
    if current is not None:
        raw = current.ai_raw_response
        if isinstance(raw, dict) and "safety_alerts" in raw:
            # Explicit empty or malformed current content stays authoritative;
            # it must not resurrect an older legacy value.
            supplied = raw["safety_alerts"]
            if isinstance(supplied, list):
                alerts = [{key: row[key] for key in ("alert", "detail")
                           if isinstance(row.get(key), str)}
                          for row in supplied if isinstance(row, dict)
                          and isinstance(row.get("alert"), str) and row["alert"].strip()]
        elif isinstance(current.red_flags, list):
            alerts = [{"alert": text} for text in current.red_flags
                      if isinstance(text, str) and text.strip()]
    return RedFlagsResponse(
        patient_id=patient_id, red_flags=alerts,
        has_red_flags=True if alerts else None,
        status="recorded_alerts" if alerts else "unavailable",
        code=None if alerts else "NO_RECORDED_SAFETY_ASSESSMENT",
        source="published_plan" if current is not None else None,
        plan_id=current.id if current is not None else None,
        plan_version=current.version_number if current is not None else None,
    )


# ============================================================================
# 6. PERSONALIZATION (pure logic -- age/environment adjustments)
# ============================================================================


@router.get("/personalization/age-adjustments", response_model=AgeAdjustmentsResponse)
def get_age_adjustments(
    age: int = Query(..., ge=1, le=120),
    current_user: User = Depends(get_current_user),
):
    """Report the missing patient-specific authority for an age-only request."""
    from app.services.personalization import get_age_adjustments, PatientSpecificRecommendationRequired

    try:
        adjustments = get_age_adjustments(age)
    except PatientSpecificRecommendationRequired as error:
        return {"age": age, "adjustments": None, "status": "unavailable", "code": error.code}
    return {"age": age, "adjustments": adjustments, "status": "available"}


@router.get("/personalization/environment", response_model=EnvironmentExercisesResponse)
def get_environment_exercises(
    environment: str = Query(
        ..., description="home, clinic, gym, outdoor"
    ),
    current_user: User = Depends(get_current_user),
):
    """Keep the environment input without inferring clinical suitability."""
    from app.services.personalization import (
        get_environment_exercises, EnvironmentType, PatientSpecificRecommendationRequired,
    )

    try:
        env = EnvironmentType(environment)
    except ValueError:
        raise HTTPException(400, f"Invalid environment. Use: {[e.value for e in EnvironmentType]}")
    try:
        return get_environment_exercises(env)
    except PatientSpecificRecommendationRequired as error:
        return {"environment": env.value, "status": "unavailable", "code": error.code}
