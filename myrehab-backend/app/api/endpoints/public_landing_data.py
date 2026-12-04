"""Public, non-clinical data used by the UzCure marketing landing page.

This endpoint is the server-authoritative source for subscription prices and the
small set of operational catalogue facts shown before authentication. It never
returns user, clinic, patient, deployment, infrastructure, or secret data.
"""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Literal, Optional

from fastapi import APIRouter, Request, Response
from pydantic import BaseModel, ConfigDict, Field

from app.core.rate_limit import limiter
from app.services.db_exercise_registry import get_stats

router = APIRouter()

SCHEMA_VERSION = 1
CACHE_TTL_SECONDS = 60


class PublicSubscriptionPlan(BaseModel):
    model_config = ConfigDict(extra="forbid")

    id: Literal["free", "starter", "pro", "family", "enterprise"]
    monthly_price_minor: Optional[int] = Field(default=None, ge=0)
    currency: Literal["USD"] = "USD"
    popular: bool = False
    custom_quote: bool = False
    feature_ids: list[str]


class PublicLandingPerformance(BaseModel):
    model_config = ConfigDict(extra="forbid")

    api_status: Literal["operational"]
    exercise_catalog_count: int = Field(ge=0)
    verified_video_count: int = Field(ge=0)
    supported_languages: int = Field(ge=1)
    governed_roles: int = Field(ge=1)


class PublicLandingData(BaseModel):
    model_config = ConfigDict(extra="forbid")

    schema_version: int = Field(ge=1)
    generated_at: str
    cache_ttl_seconds: int = Field(ge=1)
    performance: PublicLandingPerformance
    subscription_plans: list[PublicSubscriptionPlan]


# Product-approved catalogue. The browser never owns these prices; changing one
# value here changes every public client after the short cache TTL.
SUBSCRIPTION_CATALOG = (
    PublicSubscriptionPlan(
        id="free",
        monthly_price_minor=0,
        feature_ids=["exercise_library", "reminders", "basic_progress"],
    ),
    PublicSubscriptionPlan(
        id="starter",
        monthly_price_minor=1300,
        feature_ids=["free_included", "ai_rehab_plan", "adherence_tracking"],
    ),
    PublicSubscriptionPlan(
        id="pro",
        monthly_price_minor=2000,
        popular=True,
        feature_ids=[
            "starter_included",
            "monitoring_alerts",
            "teleconsultation",
            "clinical_reports",
        ],
    ),
    PublicSubscriptionPlan(
        id="family",
        monthly_price_minor=3000,
        feature_ids=["pro_included", "multiple_family_members", "family_dashboard"],
    ),
    PublicSubscriptionPlan(
        id="enterprise",
        custom_quote=True,
        feature_ids=[
            "multi_clinic_management",
            "analytics_kpis",
            "emr_queue",
            "doctor_rewards",
            "priority_support",
        ],
    ),
)


def build_landing_data() -> PublicLandingData:
    stats = get_stats()
    return PublicLandingData(
        schema_version=SCHEMA_VERSION,
        generated_at=datetime.now(timezone.utc).isoformat().replace("+00:00", "Z"),
        cache_ttl_seconds=CACHE_TTL_SECONDS,
        performance=PublicLandingPerformance(
            api_status="operational",
            exercise_catalog_count=max(0, int(stats.get("total", 0))),
            verified_video_count=max(0, int(stats.get("videos_verified", 0))),
            # FOUR: English, Russian, Uzbek Latin, Uzbek Cyrillic. Every one of
            # the 2,461 registry exercises carries all four authored names
            # (verified against production: 9844/9844), and the generation
            # pipeline treats all four as a release gate. Reporting three
            # understated the product on its own public page.
            supported_languages=4,
            governed_roles=7,
        ),
        subscription_plans=list(SUBSCRIPTION_CATALOG),
    )


@router.get("/landing-data", response_model=PublicLandingData)
@limiter.limit("60/minute")
def get_public_landing_data(request: Request, response: Response) -> PublicLandingData:
    response.headers["Cache-Control"] = f"private, max-age={CACHE_TTL_SECONDS}"
    return build_landing_data()
