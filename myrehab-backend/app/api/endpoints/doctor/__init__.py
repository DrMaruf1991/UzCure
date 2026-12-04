from fastapi import APIRouter

from .activity import (
    get_doctor_activity_feed,
    router as activity_router,
)
from .approvals import get_doctor_approvals, router as approvals_router
from .dashboard import get_doctor_dashboard_summary, router as dashboard_router
from .monitoring import router as monitoring_router
from .patient_journey import get_doctor_patient_journey, router as patient_journey_router
from .plan_workspace import (
    create_doctor_plan_draft,
    get_doctor_plan_workspace,
    router as plan_workspace_router,
)
from .patients import get_doctor_patients_registry, router as patients_router
from .revenue import get_doctor_revenue_overview, router as revenue_router
from .rewards import get_doctor_rewards_audit, router as rewards_router
from .audit import router as audit_router
from .today import (
    get_doctor_today,
    get_notification_effectiveness,
    router as today_router,
)
from .safety import (
    get_doctor_safety_results,
    router as safety_router,
)
from .common import (
    _REVENUE_PER_ACTIVE_PATIENT_MONTH_UZS,
    _REVENUE_PER_APPROVED_PLAN_UZS,
    _REVENUE_PER_COMPLETED_TASK_UZS,
)

router = APIRouter()
router.include_router(dashboard_router)
router.include_router(patients_router)
router.include_router(safety_router)
router.include_router(approvals_router)
router.include_router(patient_journey_router)
router.include_router(monitoring_router)
router.include_router(plan_workspace_router)
router.include_router(revenue_router)
router.include_router(rewards_router)
router.include_router(audit_router)
router.include_router(activity_router)
router.include_router(today_router)

__all__ = [
    "router",
    "get_doctor_activity_feed",
    "get_doctor_today",
    "get_notification_effectiveness",
    "get_doctor_dashboard_summary",
    "get_doctor_patients_registry",
    "get_doctor_safety_results",
    "get_doctor_approvals",
    "get_doctor_patient_journey",
    "get_doctor_plan_workspace",
    "create_doctor_plan_draft",
    "get_doctor_revenue_overview",
    "get_doctor_rewards_audit",
    "_REVENUE_PER_ACTIVE_PATIENT_MONTH_UZS",
    "_REVENUE_PER_COMPLETED_TASK_UZS",
    "_REVENUE_PER_APPROVED_PLAN_UZS",
]
