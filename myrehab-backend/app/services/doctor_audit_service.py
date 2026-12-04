"""The doctor's own Audit: the work they did, and the money it attributed to them.

Spec: docs/superpowers/specs/2026-09-23-doctor-audit-page-design.md

Two read models over tables that already hold everything; nothing here writes.

* Activity is composed at read time from the rows where a doctor's work
  already lives. `ai_audit_logs` is NOT a source: on 2026-09-23 it held only
  failed generations, so reading it showed a doctor nothing but their failures.
* Finance reads `doctor_reward_ledger` with the SAME money-row rule as
  `/doctor/rewards/audit`, so the two screens cannot disagree. Figures the
  ledger cannot answer (payouts, pending payments, renewals) are not produced.

Every day boundary is the clinic calendar (Asia/Tashkent).
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime, time, timedelta, timezone
from decimal import Decimal
from typing import Any, Iterator

from sqlalchemy import and_, func, or_
from sqlalchemy.orm import Session, noload

from app.core.clinic_time import CLINIC_TZ, clinic_date_of, clinic_today
from app.models.billing_rule import RULE_DOCTOR_SUBSCRIPTION_REWARD
from app.models.doctor_action import DoctorAction
from app.models.doctor_patient import DoctorPatient, active_assignment_filter
from app.models.doctor_patient_assignment_event import DoctorPatientAssignmentEvent
from app.models.doctor_reward_ledger import DoctorRewardLedger
from app.models.plan_generation_job import PlanGenerationJob
from app.services.generation_outcome_view import COMPLETED, STOPPED, draft_outcome
from app.models.rehab_plan import RehabPlan
from app.models.teleconsultation import TeleconsultSession
from app.services import billing_rules
from app.services.doctor_activity_feed import patient_name_map
from app.services.doctor_rewards_service import _EARNING_ELIGIBILITY, _money_q2, ledger_row_payload

MAX_RANGE_DAYS = 366
DEFAULT_RANGE_DAYS = 30


class RangeError(ValueError):
    """An unusable date range; the route answers it with 422."""


@dataclass(frozen=True)
class DayRange:
    start: date
    end: date

    @property
    def lower(self) -> datetime:
        """The clinic midnight that opens `start` (inclusive)."""
        return datetime.combine(self.start, time.min, tzinfo=CLINIC_TZ)

    @property
    def upper(self) -> datetime:
        """The clinic midnight after `end` (exclusive)."""
        return datetime.combine(self.end + timedelta(days=1), time.min, tzinfo=CLINIC_TZ)

    def as_json(self) -> dict[str, str]:
        return {"from": self.start.isoformat(), "to": self.end.isoformat(), "timezone": "Asia/Tashkent"}


def resolve_range(start: date | None, end: date | None) -> DayRange:
    end = end or clinic_today()
    start = start or end - timedelta(days=DEFAULT_RANGE_DAYS - 1)
    if start > end:
        raise RangeError("'from' is after 'to'")
    if (end - start).days + 1 > MAX_RANGE_DAYS:
        raise RangeError(f"the range is longer than {MAX_RANGE_DAYS} days")
    return DayRange(start, end)


def _within(column, rng: DayRange):
    """`column` falls inside the range. A naive column holds UTC wall time."""
    lo, hi = rng.lower, rng.upper
    if not getattr(column.type, "timezone", True):
        lo = lo.astimezone(timezone.utc).replace(tzinfo=None)
        hi = hi.astimezone(timezone.utc).replace(tzinfo=None)
    return and_(column >= lo, column < hi)


def _aware(value: datetime) -> datetime:
    if value.tzinfo is None:
        value = value.replace(tzinfo=timezone.utc)
    return value.astimezone(CLINIC_TZ)


def _item(at, event, status, patient_id, table, source_id) -> dict[str, Any]:
    return {
        "at": _aware(at),
        "event": event,
        "status": status,
        "patient_id": patient_id,
        "source": {"table": table, "id": str(source_id)},
        # A generation's typed outcome (S2); None for every other event.
        "outcome": None,
    }


def _generations(db, doctor_id, clinic_id, rng):
    J = PlanGenerationJob
    rows = (
        db.query(J.id, J.created_at, J.status, J.patient_id, J.outcome)
        .filter(J.doctor_id == doctor_id, J.clinic_id == clinic_id, _within(J.created_at, rng))
        .all()
    )
    # One row per generation: the doctor asked once. S2: what it produced is
    # its typed outcome, not its status - a technical stop is stored succeeded.
    out = []
    for r in rows:
        item = _item(r.created_at, "plan_generation", r.status, r.patient_id, "plan_generation_jobs", r.id)
        item["outcome"] = draft_outcome(r.status, r.outcome)
        out.append(item)
    return out


def _plan_milestones(db, doctor_id, clinic_id, rng):
    out = []
    for event, stamp, actor in (
        ("plan_approved", RehabPlan.approved_at, RehabPlan.approved_by_id),
        ("plan_activated", RehabPlan.activated_at, RehabPlan.doctor_id),
        ("plan_delivered", RehabPlan.delivered_at, RehabPlan.doctor_id),
    ):
        rows = (
            db.query(RehabPlan.id, stamp.label("at"), RehabPlan.status, RehabPlan.patient_id)
            .filter(actor == doctor_id, RehabPlan.clinic_id == clinic_id, _within(stamp, rng))
            .all()
        )
        out += [_item(r.at, event, r.status, r.patient_id, "rehab_plans", r.id) for r in rows]
    return out


def _assignments(db, doctor_id, clinic_id, rng):
    D = DoctorPatient
    rows = (
        db.query(D.id, D.assigned_at, D.status, D.patient_id)
        .filter(D.doctor_id == doctor_id, D.clinic_id == clinic_id, _within(D.assigned_at, rng))
        .all()
    )
    out = [_item(r.assigned_at, "patient_assigned", r.status, r.patient_id, "doctor_patient", r.id) for r in rows]
    E = DoctorPatientAssignmentEvent
    rows = (
        db.query(E.id, E.happened_at, E.event_type, E.new_status, E.patient_id)
        # "assigned" is the doctor_patient row above; counting it again would double every assignment.
        .filter(E.doctor_id == doctor_id, E.clinic_id == clinic_id, E.event_type != "assigned",
                _within(E.happened_at, rng))
        .all()
    )
    out += [
        _item(r.happened_at, f"assignment_{r.event_type}", r.new_status, r.patient_id,
              "doctor_patient_assignment_events", r.id)
        for r in rows
    ]
    return out


def _teleconsultations(db, doctor_id, clinic_id, rng):
    T = TeleconsultSession
    # A session that never started (cancelled, no-show) still happened on its scheduled day.
    at = func.coalesce(T.ended_at, T.started_at, T.scheduled_at)
    rows = (
        db.query(T.id, at.label("at"), T.status, T.patient_id)
        .filter(T.doctor_id == doctor_id, T.clinic_id == clinic_id, _within(at, rng))
        .all()
    )
    return [_item(r.at, "teleconsultation", r.status, r.patient_id, "teleconsult_sessions", r.id) for r in rows]


def _plan_actions(db, doctor_id, clinic_id, rng):
    A = DoctorAction
    rows = (
        db.query(A.id, A.created_at, A.action_type, A.patient_id)
        .outerjoin(RehabPlan, RehabPlan.id == A.plan_id)
        .filter(
            A.doctor_id == doctor_id,
            # doctor_actions.clinic_id is nullable until its backfill; the plan's clinic answers meanwhile.
            or_(A.clinic_id == clinic_id, and_(A.clinic_id.is_(None), RehabPlan.clinic_id == clinic_id)),
            _within(A.created_at, rng),
        )
        .all()
    )
    return [_item(r.created_at, f"plan_{r.action_type}", r.action_type, r.patient_id, "doctor_actions", r.id) for r in rows]


_SOURCES = (_generations, _plan_milestones, _assignments, _teleconsultations, _plan_actions)


def activity_items(db: Session, *, doctor_id: int, clinic_id: int, rng: DayRange) -> list[dict[str, Any]]:
    """Every recorded act of this doctor in this clinic within the range, newest first."""
    # ponytail: merged and sorted in Python; one doctor's range is small. Move to SQL UNION ALL past ~50k rows.
    items = [item for source in _SOURCES for item in source(db, doctor_id, clinic_id, rng)]
    items.sort(key=lambda i: (i["at"], i["source"]["table"], i["source"]["id"]), reverse=True)
    names = patient_name_map(db, {i["patient_id"] for i in items if i["patient_id"] is not None})
    for item in items:
        pid = item.pop("patient_id")
        item["patient"] = None if pid is None else {"id": pid, "name": names.get(pid) or None}
    return items


_GENERATION_BUCKET = {
    "succeeded": "succeeded",
    # These finished generating; what the doctor then decided is counted by plans_approved.
    "approving": "succeeded",
    "approved": "succeeded",
    "rejected": "succeeded",
    "needs_clinician_input": "needs_clinician_input",
    "failed": "failed",
    "cancelled": "cancelled",
    "queued": "in_progress",
    "running": "in_progress",
}


# A teleconsult is a visit once it started. A patient's pending request, a decline
# (stored as cancelled), a no-show or a later booking stays listed, but the doctor
# has not seen that patient through it.
_TELECONSULT_SEEN = frozenset({"in_progress", "completed"})


def _generation_bucket(item: dict[str, Any]) -> str:
    """`succeeded` only for a generated plan (S2). An approved job is a plan by
    the doctor's own act; any other settled job is counted by its outcome."""
    bucket = _GENERATION_BUCKET.get(item["status"], "other")
    if bucket != "succeeded" or item["status"] == "approved":
        return bucket
    outcome = item.get("outcome")
    if outcome == STOPPED:
        return "stopped_technical"
    if outcome == COMPLETED:
        return "succeeded"
    return "draft_incomplete"


def _saw_patient(item: dict[str, Any]) -> bool:
    return bool(item["patient"]) and (item["event"] != "teleconsultation" or item["status"] in _TELECONSULT_SEEN)


def activity_summary(db: Session, items: list[dict[str, Any]], *, doctor_id: int, clinic_id: int) -> dict[str, Any]:
    generated = dict.fromkeys(
        (
            "succeeded",
            "draft_incomplete",
            "stopped_technical",
            "needs_clinician_input",
            "failed",
            "cancelled",
            "in_progress",
            "other",
        ),
        0,
    )
    for item in items:
        if item["event"] == "plan_generation":
            generated[_generation_bucket(item)] += 1
    currently = (
        db.query(func.count(DoctorPatient.id))
        .filter(active_assignment_filter(doctor_id=doctor_id, clinic_id=clinic_id))
        .scalar()
    )
    return {
        "patients_seen": len({i["patient"]["id"] for i in items if _saw_patient(i)}),
        "currently_assigned": int(currently or 0),
        "plans_generated": {"total": sum(generated.values()), **generated},
        "plans_approved": sum(1 for i in items if i["event"] == "plan_approved"),
        "teleconsultations_completed": sum(
            1 for i in items if i["event"] == "teleconsultation" and i["status"] == "completed"
        ),
    }


def paginate(items: list, page: int, limit: int) -> dict[str, Any]:
    total = len(items)
    return {
        "items": items[(page - 1) * limit : page * limit],
        "total": total,
        "page": page,
        "limit": limit,
        "total_pages": (total - 1) // limit + 1 if total else 0,
    }


# ─── finance ─────────────────────────────────────────────────────────────


def ledger_currencies(db: Session, *, doctor_id: int, clinic_id: int) -> list[str]:
    rows = (
        db.query(DoctorRewardLedger.currency)
        .filter(DoctorRewardLedger.doctor_id == doctor_id, DoctorRewardLedger.clinic_id == clinic_id)
        .distinct()
        .all()
    )
    return sorted({r.currency for r in rows if r.currency})


def _amount(row) -> Decimal:
    return Decimal(row.calculated_reward_amount or 0)


def _base(row) -> Decimal:
    """What the share was calculated on: a family member's allocation, else the net eligible revenue.

    Not gross_subscription_amount: a family subscription's gross sits on every
    member's row, so summing it would count the subscription once per member.
    """
    value = row.allocated_patient_revenue
    if value is None:
        value = row.net_eligible_subscription_revenue
    return Decimal(value or 0)


def _day(row) -> date:
    return clinic_date_of(row.created_at)


def _figures(money_rows, assigned_days, start: date, end: date) -> dict[str, Any]:
    inside = [r for r in money_rows if start <= _day(r) <= end]
    paid_in = [r for r in inside if _amount(r) > 0]
    return {
        "new_patients": sum(1 for d in assigned_days if start <= d <= end),
        "paying_patients": len({r.patient_id for r in paid_in}),
        "brought_in": sum((_base(r) for r in paid_in), Decimal("0")),
        "earned": sum((_amount(r) for r in paid_in), Decimal("0")),
        # Negated per row, so an empty period is 0.00 and never -0.00.
        "reversed": sum((-_amount(r) for r in inside if _amount(r) < 0), Decimal("0")),
    }


def _as_money(figures: dict[str, Any]) -> dict[str, Any]:
    return {k: str(_money_q2(v)) if isinstance(v, Decimal) else v for k, v in figures.items()}


def _buckets(rng: DayRange, period: str) -> Iterator[tuple[date, date]]:
    step = 7 if period == "weekly" else 1
    start = rng.start
    while start <= rng.end:
        end = min(start + timedelta(days=step - 1), rng.end)
        yield start, end
        start = end + timedelta(days=1)


def _policy(db: Session, clinic_id: int) -> dict[str, str] | None:
    rule = billing_rules.resolve(
        db, rule_type=RULE_DOCTOR_SUBSCRIPTION_REWARD, at=datetime.now(timezone.utc), clinic_id=clinic_id
    )
    if rule is None:
        return None
    percent = f"{Decimal(rule.rate) * 100:f}".rstrip("0").rstrip(".")
    return {
        # Six places always: an unrefreshed rule holds the Decimal it was given ("0.25"), a loaded one "0.250000".
        "rate": f"{Decimal(rule.rate):.6f}",
        "rate_percent": percent,
        "effective_from": rule.effective_from.isoformat(),
        "calculation_basis": rule.calculation_basis,
    }


def doctor_finance(
    db: Session, *, doctor_id: int, clinic_id: int, rng: DayRange, period: str, currency: str | None,
    page: int, limit: int,
) -> dict[str, Any]:
    currencies = ledger_currencies(db, doctor_id=doctor_id, clinic_id=clinic_id)
    currency = currency or (currencies[0] if len(currencies) == 1 else "UZS")
    # ponytail: loads this doctor's ledger up to `to` for the opening balance; a SQL SUM if one ledger grows large.
    rows = (
        db.query(DoctorRewardLedger)
        .options(noload(DoctorRewardLedger.doctor), noload(DoctorRewardLedger.patient))
        .filter(
            DoctorRewardLedger.doctor_id == doctor_id,
            DoctorRewardLedger.clinic_id == clinic_id,
            DoctorRewardLedger.currency == currency,
            DoctorRewardLedger.created_at < rng.upper,
        )
        .order_by(DoctorRewardLedger.created_at.desc(), DoctorRewardLedger.id.desc())
        .all()
    )
    money_rows = [r for r in rows if r.eligibility_status in _EARNING_ELIGIBILITY]
    assigned_days = [
        clinic_date_of(r.assigned_at)
        for r in db.query(DoctorPatient.assigned_at).filter(
            DoctorPatient.doctor_id == doctor_id,
            DoctorPatient.clinic_id == clinic_id,
            _within(DoctorPatient.assigned_at, rng),
        )
    ]

    opening = sum((_amount(r) for r in money_rows if _day(r) < rng.start), Decimal("0"))
    totals = _figures(money_rows, assigned_days, rng.start, rng.end)
    periods, closing = [], opening
    for start, end in _buckets(rng, period):
        figures = _figures(money_rows, assigned_days, start, end)
        closing += figures["earned"] - figures["reversed"]
        periods.append(_as_money({"from": start.isoformat(), "to": end.isoformat(), **figures, "closing_balance": closing}))

    listed = [r for r in rows if _day(r) >= rng.start]
    names = patient_name_map(db, {r.patient_id for r in listed})
    ledger = [
        {
            **ledger_row_payload(r),
            "recorded_at": _aware(r.created_at).isoformat(),
            "patient": {"id": r.patient_id, "name": names.get(r.patient_id) or None},
        }
        for r in listed
    ]
    return {
        "range": rng.as_json(),
        "period": period,
        "currency": currency,
        "currencies": currencies,
        "policy": _policy(db, clinic_id),
        "totals": _as_money({
            **totals,
            "opening_balance": opening,
            "closing_balance": opening + totals["earned"] - totals["reversed"],
        }),
        "periods": periods,
        "ledger": paginate(ledger, page, limit),
    }
