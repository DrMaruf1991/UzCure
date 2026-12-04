"""
Compatibility shim for doctor dashboard endpoints.

Doctor endpoints were split into modular files under app.api.endpoints.doctor.
Keep this module so existing imports continue to work.
"""

from app.api.endpoints.doctor import (
    _REVENUE_PER_ACTIVE_PATIENT_MONTH_UZS,
    _REVENUE_PER_APPROVED_PLAN_UZS,
    _REVENUE_PER_COMPLETED_TASK_UZS,
    create_doctor_plan_draft,
    get_doctor_approvals,
    get_doctor_dashboard_summary,
    get_doctor_patient_journey,
    get_doctor_plan_workspace,
    get_doctor_patients_registry,
    get_doctor_revenue_overview,
    get_doctor_rewards_audit,
    get_doctor_safety_results,
    router,
)

__all__ = [
    "router",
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
