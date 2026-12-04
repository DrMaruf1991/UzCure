"""§2 / §19 Doctor "Today" — the prioritised workday, composed server-side.

The audit's finding: §2 defines Today as six NAMED blocks, and no backend
concept of them existed. A doctor dashboard endpoint existed but did not
compose the prioritised workday, so the frontend would have had to assemble
it from several unrelated endpoints and invent the prioritisation — which
§1 forbids in as many words ("no frontend component should independently
decide that a clinical event is urgent").

The six blocks, verbatim from §2:

    Needs Action | Review Soon | Plan Reviews | Follow-ups | Messages | MyHub Brief

Two design decisions worth stating plainly:

**The blocks are built from the §18.2 surfaces, not from priority.** The
surface taxonomy is already the backend-authoritative answer to "which queue
does this belong in", and deriving Today from anything else would create a
second, divergent grouping of the same rows — the doctor's inbox and their
Today page would disagree about where an alert lives. `plan_reviews` is the
one block that is NOT purely notification-derived: it reads generated drafts
and legacy pending-approval plans, because a plan in the queue is work whether
or not its notification was ever delivered. Deriving that block from
notifications alone would let a push failure hide a plan from its reviewer.

**MyHub Brief is a count, not a list.** §2 requires it "never compete with
patient safety", and §22.14 forbids routine content outranking clinical
items. A collapsed brief cannot compete; ten expanded content cards next to
two clinical alerts can.

Every item carries the full §2 row contract:

    patient -> reason -> severity/actionability -> time -> context/trend
            -> required action -> deep link
"""

from __future__ import annotations

import logging
from datetime import datetime, timedelta, timezone
from typing import Any, Dict, List, Optional, Set

from sqlalchemy import and_, case, exists, func, or_
from sqlalchemy.orm import Session, aliased

from app.domain.plan.lifecycle import PENDING_STATUSES
from app.features.plan_generation.infrastructure.job_repo import reviewable_episode_clause
from app.models.doctor_patient import DoctorPatient
from app.models.message import Message
from app.models.notification import Notification
from app.models.plan_generation_job import PlanGenerationJob
from app.models.rehab_plan import RehabPlan
from app.services.escalation_policy import ESCALATION_EVENT
from app.services.generation_outcome_view import COMPLETED, INCOMPLETE, STOPPED, draft_outcome
from app.services.message_read_sync import MESSAGE_REFERENCE_TYPE
from app.services.notification_reading import reader_language, reader_text  # noqa: F401  (reader_language re-exported for the endpoint)
from app.services.notification_surfaces import (
    ACTION_REQUIRED,
    actionability_for_event,
    build_deep_link,
    event_types_for_surface,
    surface_for_event,
)

logger = logging.getLogger(__name__)


# The §2 block names, in the order the spec lists them — which is also
# descending clinical urgency, and is the order the page must render.
TODAY_BLOCKS = (
    "needs_action",
    "review_soon",
    "plan_reviews",
    "follow_ups",
    "messages",
    "myhub_brief",
)

# Which §18.2 surfaces feed which §2 block.
#
# `critical` and `needs_action` collapse into one block on purpose: §2's
# "Needs Action" is defined as "critical/high-priority alerts, ... overdue
# critical follow-up", i.e. it already spans both. Splitting them here would
# put a red flag and an urgent task in two different places on the one page
# whose job is to say what to do first.
_BLOCK_SURFACES: Dict[str, tuple] = {
    "needs_action": ("critical", "needs_action"),
    "review_soon": ("review",),
    "follow_ups": ("mdt",),
    "messages": ("messages",),
    "myhub_brief": ("myhub",),
}

# Blocks whose required action IS reading (NOTIF-001).
#
# `is_resolved` is the right "done" for a clinical alert: a doctor who glanced
# at a red flag without acting on it still has to act on it. It is the WRONG
# "done" for a chat message and for a MyHub article, because there the whole
# demanded action is to read the thing — nothing else ever sets `is_resolved`
# on those rows, so they stayed on Today for the full lookback window after
# the doctor had read the conversation. That gave the badge and the
# conversation view two different definitions of "unread" for the same message
# (the /doctor/today count kept saying 2 while every message in the thread
# carried `read_at`). For these surfaces, read IS done.
#
# Read still does not mean RESOLVED: nothing here writes `is_resolved` or
# `acknowledged_at`. Opening a chat is not a clinical acknowledgement, and the
# row stays available to the inbox and the effectiveness metrics as a read,
# unresolved item.
_READ_CLEARS_BLOCK = frozenset({"messages", "myhub_brief"})

# How far back Today looks. Not "since midnight": an alert raised at 23:50
# that nobody actioned is still today's problem at 08:00, and a page that
# dropped it at the date boundary would silently lose exactly the item most
# likely to have been missed.
LOOKBACK_HOURS = 72

# Per-block cap. Today is a triage view, not an inbox — an unbounded list is
# the failure mode this page exists to prevent.
_BLOCK_LIMIT = 20

_PENDING_PLAN_STATUSES = {s.value for s in PENDING_STATUSES}

# One subject, one row (UI-R7). A block lists work items, not events: the
# notification table is the event history, and one work item can have several
# unresolved events. A finished generation job reaches its doctor as two
# notices when it is escalated — `plan_pending_approval` (tier 2, high,
# needs_action surface) and `plan_requires_review` (tier 1, critical, critical
# surface, armed with an acknowledgement deadline) — and Needs Action merges
# both surfaces, so staging listed 12 rows for 6 plans (2026-10-11). Both
# notices stay in the history; Today shows the job once, at the most severe of
# its unresolved notices.
#
# The subject of a plan-job notice is its job. `reference_id` is an integer
# column and job ids are not, so every completion notice carries the job in
# `template_params.job_id`; that is the identity read here. Every other row is
# its own subject: a row that merely names a patient (two alerts about one
# patient) is two things to do, never one.
_PLAN_JOB_REFERENCE = "plan_job"
_SEVERITY_RANK = (("critical", 4), ("high", 3), ("normal", 2), ("low", 1))

# ONE JOB, ONE ACTIONABLE ITEM (S3). Draft review is owned by one queue, Plan
# Reviews, read from the jobs themselves. The notices that announce a draft
# (`plan_pending_approval`, and `plan_requires_review` for an escalated one)
# are workflow notices about that same item: as rows of their own they made
# one job two or three things to do on one page (staging 2026-10-11: 12 Needs
# Action rows plus 6 Plan Reviews rows for 6 jobs), and the critical one was
# read as a clinical alert. They stay in the history (inbox, push, escalation
# sweeper); on Today their severity is an attribute of the job's queue row.
# Digests are summaries of rows Today already lists, never items of their own.
DRAFT_REVIEW_NOTICES = ("plan_pending_approval", "plan_requires_review")
_DIGEST_NOTICES = ("tier2_digest", "digest_morning", "digest_midday", "digest_evening")
_NOT_A_TODAY_ITEM = DRAFT_REVIEW_NOTICES + _DIGEST_NOTICES


def workflow_notice_clause(model=Notification):
    """Rows that are workflow about a generation job, not clinical risk (SQL).

    A notice about a job, a draft-review notice of any reference, or the
    escalation of an unacknowledged draft-review notice to a second clinician.
    """
    # COALESCE: the clause is negated by callers, and NOT over a NULL arm would
    # drop every row without a reference or an original type.
    return or_(
        func.coalesce(model.reference_type, "") == _PLAN_JOB_REFERENCE,
        model.notification_type.in_(DRAFT_REVIEW_NOTICES),
        func.coalesce(model.template_params["original_type"].as_string(), "").in_(
            DRAFT_REVIEW_NOTICES
        ),
    )


def _plan_job_subject(model):
    """The job a plan-job notice is about (SQL), NULL for any other row."""
    return case(
        (
            model.reference_type == _PLAN_JOB_REFERENCE,
            model.template_params["job_id"].as_string(),
        ),
        else_=None,
    )


def _severity_rank(model):
    return case(*((model.priority == name, rank) for name, rank in _SEVERITY_RANK), else_=0)


def _outranks(other, row):
    """`other` is the row a subject shows: higher severity, then newer, then id."""
    return or_(
        _severity_rank(other) > _severity_rank(row),
        and_(
            _severity_rank(other) == _severity_rank(row),
            or_(
                other.created_at > row.created_at,
                and_(other.created_at == row.created_at, other.id > row.id),
            ),
        ),
    )


def _aware(value: Optional[datetime]) -> Optional[datetime]:
    if value is None:
        return None
    return value if value.tzinfo else value.replace(tzinfo=timezone.utc)


def _tenancy_clause(db: Session, *, clinic_id: int, patient_ids: List[int], model=Notification):
    """Restrict rows to THIS clinic's authorized patients.

    The notification query was scoped by recipient, time, surface and state
    only — never by clinic or by the doctor's assignments, although
    `build_doctor_today` is handed both. A doctor who works in two clinics saw
    clinic B's rows on clinic A's page.

    That was survivable while `doctor_message` rows carried `patient_id=NULL`
    and said nothing. Naming the patient on them (NOTIF-003) turned a
    contentless row into a cross-tenant disclosure: patient id, the message
    body — which Today renders as `reason` — and a deep link into the other
    clinic's conversation. Only `patient_name` was ever scoped, because the
    endpoint attaches it from the authorized map rather than from the row.

    Two rules, and both are needed:

    1. **A row that NAMES a patient must name an authorized one.** A row that
       names none is clinic-agnostic doctor content — a digest, an earnings
       notice, a MyHub article — and belongs to the doctor wherever they work.
    2. **A row that REFERENCES a message must reference an authorized
       conversation.** Rule 1 alone would let every pre-NOTIF-003 row through
       on its NULL patient_id, which is exactly the population most likely to
       exist in a live database. Deriving the scope through the message closes
       that, and fails closed: a message row whose conversation cannot be
       resolved into this clinic does not appear.

    Both rules are built from `clinic_id` and `patient_ids` as passed in, so
    the tenancy decision still belongs to the endpoint that owns it and is not
    re-derived here.
    """
    named_patient_is_authorized = or_(
        model.patient_id.is_(None),
        model.patient_id.in_(patient_ids),
    )

    authorized_message_ids = (
        db.query(Message.id)
        .join(DoctorPatient, Message.doctor_patient_id == DoctorPatient.id)
        .filter(
            DoctorPatient.clinic_id == clinic_id,
            DoctorPatient.patient_id.in_(patient_ids),
        )
    )
    message_reference_is_authorized = or_(
        model.reference_type.is_(None),
        model.reference_type != MESSAGE_REFERENCE_TYPE,
        model.reference_id.in_(authorized_message_ids.scalar_subquery()),
    )

    return and_(named_patient_is_authorized, message_reference_is_authorized)


def _surface_clause(surfaces: tuple, model=Notification):
    """Match rows on any of several §18.2 surfaces.

    Both arms matter: `category` is authoritative for rows written from v1096
    onward, and the event-type arm keeps older rows (category NULL) in their
    correct block instead of stranding a doctor's recent history outside
    Today.
    """
    clauses = [model.category.in_(surfaces)]
    event_types: set = set()
    for surface in surfaces:
        event_types |= event_types_for_surface(surface)
    if event_types:
        clauses.append(
            model.category.is_(None) & model.notification_type.in_(event_types)
        )
    return or_(*clauses)


def _block_conditions(
    db: Session,
    block: str,
    model,
    *,
    doctor_user_id: int,
    since: datetime,
    clinic_id: int,
    patient_ids: List[int],
) -> list:
    """The filter that puts a row of `model` (Notification or an alias) in `block`."""
    conditions = [
        model.user_id == doctor_user_id,
        model.created_at >= since,
        _surface_clause(_BLOCK_SURFACES[block], model),
        _tenancy_clause(db, clinic_id=clinic_id, patient_ids=patient_ids, model=model),
        # Resolved items have left the workday; unread-only would be wrong,
        # because a doctor who glanced at a red flag without acting on it
        # still has to act on it. `is_resolved` is the state that means done.
        model.is_resolved.is_(False),
        # S3: draft review lives in Plan Reviews; digests restate other rows.
        ~model.notification_type.in_(_NOT_A_TODAY_ITEM),
    ]
    # …except where reading is the work itself — see _READ_CLEARS_BLOCK.
    # MyHub is content: once read it has served its purpose. A message the
    # doctor has opened is a message they have handled.
    if block in _READ_CLEARS_BLOCK:
        conditions.append(model.read_at.is_(None))
    return conditions


def _block_query(
    db: Session,
    block: str,
    *,
    doctor_user_id: int,
    since: datetime,
    clinic_id: int,
    patient_ids: List[int],
):
    """Every row one §2 block holds, uncapped and unordered: one row per subject.

    Today caps each block at `_BLOCK_LIMIT`; the counts endpoint and the
    patients list's attention flag must not, or a 21st urgent alert would
    leave its patient looking stable. All three read this one filter, so the
    page, its counts and the attention set agree on what one item is.

    A plan-job notice is kept only when no other row of the same block, about
    the same job, outranks it (`_outranks`): the job's most severe unresolved
    notice stands for it, and the others stay in the history. Resolving the
    shown notice lets the next one stand for the job, because the job is still
    waiting.
    """
    scope = dict(
        doctor_user_id=doctor_user_id, since=since, clinic_id=clinic_id, patient_ids=patient_ids
    )
    other = aliased(Notification)
    subject = _plan_job_subject(Notification)
    outranked_for_its_subject = exists().where(
        *_block_conditions(db, block, other, **scope),
        _plan_job_subject(other) == subject,
        _outranks(other, Notification),
    )
    return db.query(Notification).filter(
        *_block_conditions(db, block, Notification, **scope),
        or_(subject.is_(None), ~outranked_for_its_subject),
    )


def _required_action(notification_type: Optional[str], actionability: Optional[str]) -> str:
    """The §2 "required action" line.

    Derived from actionability rather than from a per-event lookup table: a
    table would be a third place event semantics live, and would drift from
    the taxonomy the moment someone adds a rule without updating it.
    """
    if actionability == ACTION_REQUIRED:
        return "review_and_act"
    if actionability == "review":
        return "review"
    return "read"


def _reader_text(n: Notification, lang: Optional[str], names: Any = None) -> tuple:
    """(title, reason) for the reader: a templated row is rendered in `lang`
    (app.services.notification_reading owns the rule); the canonical `reason`
    column, or the stored body, only for a row without a template."""
    if getattr(n, "template_key", None) and lang:
        return reader_text(n, lang, names)
    return n.title, n.reason or n.body


def _item_from_notification(n: Notification, lang: Optional[str] = None, names: Any = None) -> Dict[str, Any]:
    created = _aware(n.created_at)
    actionability = n.actionability or actionability_for_event(n.notification_type)
    title, reason = _reader_text(n, lang, names)
    job_id = (
        (getattr(n, "template_params", None) or {}).get("job_id")
        if getattr(n, "reference_type", None) == _PLAN_JOB_REFERENCE
        else None
    )
    return {
        "id": n.id,
        "source": "notification",
        "patient_id": n.patient_id,
        "event_type": n.notification_type,
        "title": title,
        # §2 asks for a REASON, distinct from the title. The canonical `reason`
        # column (v1096) holds it where the emitter supplied one; the body is
        # the honest fallback, since it is what the doctor would have read on
        # the lock screen. A templated row's body is rendered for the reader.
        "reason": reason,
        "severity": n.priority or "normal",
        "actionability": actionability,
        "surface": n.category or surface_for_event(n.notification_type),
        "occurred_at": created.isoformat() if created else None,
        "acknowledged": n.acknowledged_at is not None,
        # Escalated items are flagged so Today can show a doctor that an alert
        # reached them as a HAND-OFF. Without it they cannot tell whether they
        # are the first or second person to see it, and may duplicate a call.
        # S3b: the hand-off is the escalation notice addressed to THIS doctor.
        # `escalation_level > 0` is written by the sweeper on the ORIGINAL row
        # when it pages someone else: escalated onward, away from this doctor
        # (staging showed it as "Escalated to you" on the doctor's own rows).
        "escalated": n.notification_type == ESCALATION_EVENT,
        "escalated_onward": (n.escalation_level or 0) > 0,
        "required_action": _required_action(n.notification_type, actionability),
        # A plan-job notice stands for its job (see `_block_query`): the row
        # names the job and opens it, whichever of the job's notices it is.
        "subject": {"type": _PLAN_JOB_REFERENCE, "id": job_id} if job_id else None,
        "deep_link": (
            build_deep_link(_PLAN_JOB_REFERENCE, job_id, n.patient_id)
            if job_id
            else n.deep_link or build_deep_link(n.reference_type, n.reference_id, n.patient_id)
        ),
    }


def _plan_review_sources(
    db: Session, *, patient_ids: List[int], clinic_id: int, doctor_user_id: int | None
):
    """The Plan Reviews queue, uncapped: (legacy pending plans, ranked draft jobs).

    Generated drafts live in PlanGenerationJob until approval creates RehabPlan.
    Keep legacy pending plans, but show a linked draft once through its owning
    job. Assignment, tenant and job-owner scope match the review endpoint.
    A missing owner must never broaden the private generation-job scope, so
    with no `doctor_user_id` there is no job source (None).
    """
    pending_plan_scope = (
        RehabPlan.patient_id.in_(patient_ids),
        RehabPlan.clinic_id == clinic_id,
        RehabPlan.is_current_version.is_(True),
        RehabPlan.status.in_(_PENDING_PLAN_STATUSES),
        RehabPlan.is_approved.is_not(True),
    )
    eligible_jobs = db.query(PlanGenerationJob).filter(
        PlanGenerationJob.doctor_id == doctor_user_id,
        PlanGenerationJob.patient_id.in_(patient_ids),
        PlanGenerationJob.clinic_id == clinic_id,
        PlanGenerationJob.status == "succeeded",
        PlanGenerationJob.approved_at.is_(None),
        PlanGenerationJob.rejected_at.is_(None),
        PlanGenerationJob.result_json.is_not(None),
        # A draft a newer generation replaced cannot be approved: not an item (M8).
        reviewable_episode_clause(),
        or_(
            PlanGenerationJob.plan_id.is_(None),
            db.query(RehabPlan.id)
            .filter(
                *pending_plan_scope,
                RehabPlan.id == PlanGenerationJob.plan_id,
                RehabPlan.patient_id == PlanGenerationJob.patient_id,
            )
            .exists(),
        ),
    )
    # Deduplicate before applying the cap, without loading encrypted plan bodies.
    linked_job_exists = eligible_jobs.filter(PlanGenerationJob.plan_id == RehabPlan.id).exists()
    plans = db.query(RehabPlan).filter(*pending_plan_scope, ~linked_job_exists)
    if doctor_user_id is None:
        return plans, None
    ranked_jobs = eligible_jobs.with_entities(
        PlanGenerationJob.id,
        PlanGenerationJob.patient_id,
        PlanGenerationJob.created_at,
        PlanGenerationJob.edit_count,
        PlanGenerationJob.plan_id,
        # S2: the queue branches on the job's persisted typed outcome.
        PlanGenerationJob.status,
        PlanGenerationJob.outcome,
        func.row_number()
        .over(
            partition_by=(
                PlanGenerationJob.plan_id,
                case((PlanGenerationJob.plan_id.is_(None), PlanGenerationJob.id), else_=""),
            ),
            order_by=(PlanGenerationJob.created_at.desc(), PlanGenerationJob.id.desc()),
        )
        .label("revision_rank"),
    ).subquery()
    return plans, ranked_jobs


def _reviewable_jobs(db: Session, ranked_jobs) -> List[tuple]:
    """[(row, outcome)] of the queue's draft jobs, oldest first, uncapped (S2).

    `status == "succeeded"` is not "a plan exists": a technical stop is stored
    succeeded too. Every reader of the queue (the page, its counts, the
    attention set) reads this, and a technical stop is never an item.
    """
    rows = (
        db.query(ranked_jobs)
        .filter(ranked_jobs.c.revision_rank == 1)
        .order_by(ranked_jobs.c.created_at.asc(), ranked_jobs.c.id.asc())
        .all()
    )
    out = []
    for row in rows:
        outcome = draft_outcome(row.status, row.outcome)
        if outcome != STOPPED:
            out.append((row, outcome))
    return out


def _draft_notice_severity(db: Session, *, doctor_user_id, job_ids: List[str]) -> Dict[str, str]:
    """{job_id: most severe unresolved draft-review notice priority} for this doctor."""
    if not job_ids or doctor_user_id is None:
        return {}
    job = _plan_job_subject(Notification)
    rows = (
        db.query(job, Notification.priority)
        .filter(
            Notification.user_id == doctor_user_id,
            Notification.is_resolved.is_(False),
            Notification.notification_type.in_(DRAFT_REVIEW_NOTICES),
            job.in_(job_ids),
        )
        .all()
    )
    rank = dict(_SEVERITY_RANK)
    best: Dict[str, str] = {}
    for job_id, priority in rows:
        if priority and rank.get(priority, 0) > rank.get(best.get(job_id), 0):
            best[job_id] = priority
    return best


def _plan_review_items(
    db: Session, *, patient_ids: List[int], clinic_id: int, doctor_user_id: int | None = None
) -> List[Dict[str, Any]]:
    """§2 "Plan Reviews" — the actual approval queue, capped at `_BLOCK_LIMIT`."""
    if not patient_ids:
        return []
    plans_query, ranked_jobs = _plan_review_sources(
        db, patient_ids=patient_ids, clinic_id=clinic_id, doctor_user_id=doctor_user_id
    )
    plans = (
        plans_query.order_by(RehabPlan.created_at.asc(), RehabPlan.id.asc())
        .limit(_BLOCK_LIMIT)
        .all()
    )
    items = []
    for plan in plans:
        created = _aware(plan.created_at)
        waiting_hours = None
        if created:
            waiting_hours = int((datetime.now(timezone.utc) - created).total_seconds() // 3600)
        items.append(
            {
                "id": plan.id,
                "source": "plan",
                "patient_id": plan.patient_id,
                "event_type": "plan_pending_approval",
                "title": "Plan awaiting approval",
                "reason": plan.safety_verdict or plan.status or "pending approval",
                # A plan flagged by the safety engine outranks a routine one in
                # the same block, so severity is read from the plan's own risk
                # assessment rather than fixed for the whole block.
                "severity": (plan.risk_level or "normal"),
                "actionability": ACTION_REQUIRED,
                "surface": "needs_action",
                "occurred_at": created.isoformat() if created else None,
                "acknowledged": False,
                "escalated": False,
                # The §2 "trend/context" slot: how long this has been waiting
                # is the context that decides which of two pending plans to
                # open first.
                "context": {"waiting_hours": waiting_hours},
                "required_action": "review_and_act",
                "deep_link": build_deep_link("rehab_plan", plan.id, plan.patient_id),
            }
        )
    if ranked_jobs is not None:
        reviewable = _reviewable_jobs(db, ranked_jobs)[:_BLOCK_LIMIT]
        attention = _draft_notice_severity(
            db, doctor_user_id=doctor_user_id, job_ids=[job.id for job, _ in reviewable]
        )
        for job, outcome in reviewable:
            created = _aware(job.created_at)
            ready = outcome == COMPLETED
            items.append(
                {
                    "id": job.id,
                    "source": "plan_job",
                    "patient_id": job.patient_id,
                    "event_type": "plan_pending_approval",
                    # S2: what the run produced, from its typed outcome. A
                    # draft without a completed plan is never "ready".
                    "outcome": outcome,
                    "title": "Plan awaiting approval" if ready else "Draft awaiting completion",
                    "reason": "pending approval" if ready else INCOMPLETE,
                    # S3: the most severe unresolved notice about this draft
                    # (critical for an escalated one) is an attribute of its
                    # one row, not a second row.
                    "severity": attention.get(job.id, "normal"),
                    "actionability": ACTION_REQUIRED,
                    "surface": "needs_action",
                    "occurred_at": created.isoformat() if created else None,
                    "acknowledged": False,
                    "escalated": False,
                    "subject": {"type": _PLAN_JOB_REFERENCE, "id": job.id},
                    "context": {
                        "waiting_hours": int(
                            (datetime.now(timezone.utc) - created).total_seconds() // 3600
                        )
                        if created
                        else None,
                        "edit_count": job.edit_count,
                    },
                    "required_action": "review_and_act",
                    "deep_link": build_deep_link("plan_job", job.id, job.patient_id),
                }
            )
    return sorted(items, key=lambda item: (item["occurred_at"] or "", str(item["id"])))[
        :_BLOCK_LIMIT
    ]


def build_doctor_today(
    db: Session,
    *,
    doctor_user_id: int,
    clinic_id: int,
    patient_ids: Optional[List[int]] = None,
    lang: Optional[str] = None,
) -> Dict[str, Any]:
    """Compose the six §2 blocks for one doctor, in the reader's `lang`.

    `patient_ids` is the doctor's active-assignment scope, passed in by the
    endpoint so the tenancy decision stays with the layer that owns it and is
    not re-derived (and possibly re-derived differently) here. It bounds the
    notification query as well as the plan-review block — see
    `_tenancy_clause`; for a long time it bounded only the latter, and a doctor
    working in two clinics saw the other clinic's rows.
    """
    now = datetime.now(timezone.utc)
    since = now - timedelta(hours=LOOKBACK_HOURS)
    scope_patient_ids = list(patient_ids or [])

    blocks: Dict[str, List[Dict[str, Any]]] = {name: [] for name in TODAY_BLOCKS}
    from app.services.notification_reading import patient_names
    names = patient_names(db) if lang else None
    for block in _BLOCK_SURFACES:
        rows = (
            _block_query(
                db,
                block,
                doctor_user_id=doctor_user_id,
                since=since,
                clinic_id=clinic_id,
                patient_ids=scope_patient_ids,
            )
            .order_by(Notification.created_at.desc())
            .limit(_BLOCK_LIMIT)
            .all()
        )
        blocks[block] = [_item_from_notification(n, lang, names) for n in rows]

    blocks["plan_reviews"] = _plan_review_items(
        db, patient_ids=scope_patient_ids, clinic_id=clinic_id, doctor_user_id=doctor_user_id
    )

    # MyHub collapses to a brief — see the module docstring. The items are
    # still returned so the block can expand on demand, but `count` is what
    # the page is meant to render beside the clinical blocks.
    myhub_items = blocks["myhub_brief"]
    myhub_brief = {
        "count": len(myhub_items),
        "latest_title": myhub_items[0]["title"] if myhub_items else None,
        "items": myhub_items,
    }

    unacknowledged_critical = sum(
        1
        for item in blocks["needs_action"]
        if item.get("severity") == "critical" and not item.get("acknowledged")
    )

    return {
        "generated_at": now.isoformat(),
        "lookback_hours": LOOKBACK_HOURS,
        "blocks": {
            "needs_action": blocks["needs_action"],
            "review_soon": blocks["review_soon"],
            "plan_reviews": blocks["plan_reviews"],
            "follow_ups": blocks["follow_ups"],
            "messages": blocks["messages"],
            "myhub_brief": myhub_brief,
        },
        "counts": {
            "needs_action": len(blocks["needs_action"]),
            "review_soon": len(blocks["review_soon"]),
            "plan_reviews": len(blocks["plan_reviews"]),
            "follow_ups": len(blocks["follow_ups"]),
            "messages": len(blocks["messages"]),
            "myhub_brief": myhub_brief["count"],
        },
        # The single number the page leads with. Named for what it measures
        # rather than "urgent", so it cannot quietly acquire other meanings.
        "unacknowledged_critical": unacknowledged_critical,
    }


def needs_attention_patient_ids(
    db: Session, *, doctor_user_id: int, clinic_id: int, patient_ids: List[int]
) -> Set[int]:
    """Every patient Today would put under Needs Action or Plan Reviews, uncapped.

    The mobile patients list splits "needs attention" from "stable" with this,
    so it must never be narrower than Today: with 21 urgent alerts the 21st
    patient would otherwise be filed as stable. A plan waiting for its
    signature counts — it is work on that patient whether or not a
    notification about it was ever delivered.

    A UNION for the alerts and legacy plans, plus the draft queue read through
    `_reviewable_jobs` (a technical stop flags nobody). Rows that name no patient are clinic-wide
    content and flag nobody.
    """
    if not patient_ids:
        return set()
    since = datetime.now(timezone.utc) - timedelta(hours=LOOKBACK_HOURS)
    alerts = _block_query(
        db,
        "needs_action",
        doctor_user_id=doctor_user_id,
        since=since,
        clinic_id=clinic_id,
        patient_ids=patient_ids,
    ).with_entities(Notification.patient_id)
    plans, ranked_jobs = _plan_review_sources(
        db, patient_ids=patient_ids, clinic_id=clinic_id, doctor_user_id=doctor_user_id
    )
    flagged = {
        patient_id
        for (patient_id,) in alerts.union(plans.with_entities(RehabPlan.patient_id))
        if patient_id is not None
    }
    if ranked_jobs is not None:
        flagged |= {job.patient_id for job, _ in _reviewable_jobs(db, ranked_jobs)}
    return flagged


def doctor_today_counts(
    db: Session, *, doctor_user_id: int, clinic_id: int, patient_ids: List[int]
) -> Dict[str, int]:
    """`build_doctor_today`'s counts as COUNT queries, with no rows loaded.

    The ONE difference from `/doctor/today`: no `_BLOCK_LIMIT`. Today's
    `counts` and `unacknowledged_critical` are measured on the at-most-20
    rows it returns; these run the same filters uncapped, so above 20 they
    are larger, and they are the true number.
    """
    since = datetime.now(timezone.utc) - timedelta(hours=LOOKBACK_HOURS)
    def block(name: str):
        return _block_query(
            db,
            name,
            doctor_user_id=doctor_user_id,
            since=since,
            clinic_id=clinic_id,
            patient_ids=patient_ids,
        )

    counts = {name: block(name).count() for name in _BLOCK_SURFACES}
    counts["plan_reviews"] = 0
    if patient_ids:
        plans, ranked_jobs = _plan_review_sources(
            db, patient_ids=patient_ids, clinic_id=clinic_id, doctor_user_id=doctor_user_id
        )
        counts["plan_reviews"] = plans.count()
        if ranked_jobs is not None:
            counts["plan_reviews"] += len(_reviewable_jobs(db, ranked_jobs))
    counts["unacknowledged_critical"] = (
        block("needs_action")
        .filter(Notification.priority == "critical", Notification.acknowledged_at.is_(None))
        .count()
    )
    counts["needs_attention_patients"] = len(
        needs_attention_patient_ids(
            db, doctor_user_id=doctor_user_id, clinic_id=clinic_id, patient_ids=patient_ids
        )
    )
    return counts
