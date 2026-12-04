"""Admin-curated CME / events registry CRUD.

No public CME API exists (Eventbrite event-search is deprecated, no Confex public
API, scraping can't guarantee correctness), so the registry is operator-curated:
an admin enters verified, trilingual events. The doctor read endpoints
(`/api/doctor/education/cme/*`) and the dashboard panel already consume this
table. Platform-global registry (no clinic scope).
"""

from __future__ import annotations

from datetime import date
from typing import List, Optional

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy.orm import Session

from app.api.deps import require_role
from app.db.database import get_db
from app.models.cme_event import CMEEvent
from app.models.user import User
from app.services.myhub_scope import normalise_specialty_tags

router = APIRouter()

_EVENT_TYPES = {"conference", "webinar", "workshop", "course", "fellowship", "grant"}


class CMEEventWriteRequest(BaseModel):
    name: str = Field(min_length=2, max_length=300)
    name_uz: Optional[str] = Field(default=None, max_length=300)
    name_ru: Optional[str] = Field(default=None, max_length=300)
    organizer: Optional[str] = Field(default=None, max_length=200)
    event_type: str = Field(description="conference|webinar|workshop|course|fellowship|grant")
    start_date: Optional[date] = None
    end_date: Optional[date] = None
    location_city: Optional[str] = Field(default=None, max_length=100)
    location_country: Optional[str] = Field(default=None, max_length=100)
    is_virtual: bool = False
    cpd_credits: Optional[float] = Field(default=None, ge=0)
    registration_url: Optional[str] = Field(default=None, max_length=500)
    abstract_deadline: Optional[date] = None
    registration_deadline: Optional[date] = None
    funding_amount: Optional[str] = Field(default=None, max_length=100)
    eligibility_notes: Optional[str] = None
    description: Optional[str] = None
    description_uz: Optional[str] = None
    description_ru: Optional[str] = None
    specialties: Optional[list[str]] = None
    status: str = "upcoming"
    is_active: bool = True


class CMEEventAdminResponse(BaseModel):
    id: int
    name: str
    name_uz: Optional[str] = None
    name_ru: Optional[str] = None
    organizer: Optional[str] = None
    event_type: str
    start_date: Optional[date] = None
    end_date: Optional[date] = None
    location_city: Optional[str] = None
    location_country: Optional[str] = None
    is_virtual: Optional[bool] = False
    cpd_credits: Optional[float] = None
    registration_url: Optional[str] = None
    abstract_deadline: Optional[date] = None
    registration_deadline: Optional[date] = None
    funding_amount: Optional[str] = None
    eligibility_notes: Optional[str] = None
    description: Optional[str] = None
    description_uz: Optional[str] = None
    description_ru: Optional[str] = None
    specialties: Optional[list] = None
    status: Optional[str] = "upcoming"
    is_active: bool = True
    model_config = ConfigDict(from_attributes=True)


def _validate_type(event_type: str) -> str:
    et = (event_type or "").strip().lower()
    if et not in _EVENT_TYPES:
        raise HTTPException(
            status_code=422,
            detail=f"event_type must be one of: {', '.join(sorted(_EVENT_TYPES))}",
        )
    return et


@router.get(
    "/events", response_model=List[CMEEventAdminResponse], summary="List CME events (admin)"
)
def admin_list_cme_events(
    include_inactive: bool = Query(True),
    db: Session = Depends(get_db),
    current_user: User = Depends(require_role("admin")),
):
    q = db.query(CMEEvent)
    if not include_inactive:
        q = q.filter(CMEEvent.is_active == True)
    return q.order_by(CMEEvent.start_date.asc().nulls_last()).all()


@router.post(
    "/events",
    response_model=CMEEventAdminResponse,
    status_code=201,
    summary="Create a CME event (admin)",
)
def admin_create_cme_event(
    payload: CMEEventWriteRequest,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_role("admin")),
):
    data = payload.model_dump()
    data["event_type"] = _validate_type(data["event_type"])
    # "Cardiology" stored verbatim never matched a cardiologist's scope.
    data["specialties"] = normalise_specialty_tags(data.get("specialties"))
    event = CMEEvent(**data)
    db.add(event)
    db.commit()
    db.refresh(event)
    return event


@router.put(
    "/events/{event_id}",
    response_model=CMEEventAdminResponse,
    summary="Update a CME event (admin)",
)
def admin_update_cme_event(
    event_id: int,
    payload: CMEEventWriteRequest,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_role("admin")),
):
    event = db.query(CMEEvent).filter(CMEEvent.id == event_id).first()
    if event is None:
        raise HTTPException(status_code=404, detail="CME event not found")
    data = payload.model_dump()
    data["event_type"] = _validate_type(data["event_type"])
    # "Cardiology" stored verbatim never matched a cardiologist's scope.
    data["specialties"] = normalise_specialty_tags(data.get("specialties"))
    for key, value in data.items():
        setattr(event, key, value)
    db.commit()
    db.refresh(event)
    return event


@router.delete(
    "/events/{event_id}",
    status_code=204,
    summary="Delete a CME event (admin)",
)
def admin_delete_cme_event(
    event_id: int,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_role("admin")),
):
    event = db.query(CMEEvent).filter(CMEEvent.id == event_id).first()
    if event is None:
        raise HTTPException(status_code=404, detail="CME event not found")
    db.delete(event)
    db.commit()
    return None
