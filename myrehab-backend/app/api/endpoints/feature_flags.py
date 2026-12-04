"""
Feature Flags API — Admin CRUD for feature toggles.
"""

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.orm import Session
from pydantic import BaseModel, Field
from typing import Optional

from app.db.database import get_db
from app.api.deps import get_current_user, require_role
from app.models.feature_flag import FeatureFlag
from app.services.feature_flags import refresh_flag_cache, is_enabled

from app.schemas.responses import (
    FeatureFlagListResponse,
    FeatureFlagCheckResponse,
    AdminMutationResponse,
)

router = APIRouter()


class FeatureFlagUpdate(BaseModel):
    enabled: Optional[bool] = None
    rollout_percentage: Optional[float] = Field(None, ge=0, le=100)
    description: Optional[str] = None
    allowed_clinics: Optional[str] = None
    allowed_users: Optional[str] = None


class FeatureFlagCreate(BaseModel):
    name: str = Field(..., min_length=1, max_length=100)
    description: Optional[str] = None
    enabled: bool = False
    rollout_percentage: float = Field(default=0.0, ge=0, le=100)


@router.get("/", response_model=FeatureFlagListResponse)
def list_feature_flags(
    db: Session = Depends(get_db),
    current_user=Depends(require_role("admin")),
):
    """List all feature flags (admin only)."""
    flags = db.query(FeatureFlag).order_by(FeatureFlag.name).all()
    # FeatureFlagListResponse is an envelope {flags: [...]}; return the documented
    # shape rather than a bare list (which failed response validation).
    return {
        "flags": [
            {
                "id": f.id,
                "name": f.name,
                "description": f.description,
                "enabled": f.enabled,
                "rollout_percentage": f.rollout_percentage,
                "allowed_clinics": f.allowed_clinics,
                "allowed_users": f.allowed_users,
                "updated_at": f.updated_at.isoformat() if f.updated_at else None,
            }
            for f in flags
        ]
    }


@router.post("/", response_model=AdminMutationResponse)
def create_feature_flag(
    flag: FeatureFlagCreate,
    db: Session = Depends(get_db),
    current_user=Depends(require_role("admin")),
):
    """Create a new feature flag (admin only)."""
    existing = db.query(FeatureFlag).filter(FeatureFlag.name == flag.name).first()
    if existing:
        raise HTTPException(400, f"Flag '{flag.name}' already exists")

    new_flag = FeatureFlag(**flag.model_dump())
    db.add(new_flag)
    db.commit()
    refresh_flag_cache(db)
    return {
        "status": "created",
        "id": new_flag.id,
        "name": new_flag.name,
        "enabled": new_flag.enabled,
    }


@router.put("/{flag_name}", response_model=AdminMutationResponse)
def update_feature_flag(
    flag_name: str,
    update: FeatureFlagUpdate,
    db: Session = Depends(get_db),
    current_user=Depends(require_role("admin")),
):
    """Update a feature flag (admin only). Supports canary rollout."""
    flag = db.query(FeatureFlag).filter(FeatureFlag.name == flag_name).first()
    if not flag:
        raise HTTPException(404, f"Flag '{flag_name}' not found")

    for field, value in update.model_dump(exclude_unset=True).items():
        setattr(flag, field, value)

    db.commit()
    refresh_flag_cache(db)
    return {
        "status": "updated",
        "name": flag.name,
        "enabled": flag.enabled,
        "rollout_percentage": flag.rollout_percentage,
    }


@router.get("/check/{flag_name}", response_model=FeatureFlagCheckResponse)
def check_flag(
    flag_name: str,
    db: Session = Depends(get_db),
    current_user=Depends(get_current_user),
):
    """Check if a flag is enabled for the current user."""
    return {"flag": flag_name, "enabled": is_enabled(flag_name, user_id=current_user.id, db=db)}
