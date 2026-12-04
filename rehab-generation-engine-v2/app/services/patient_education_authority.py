"""Server-owned, content-bound clinician authority for patient education.

A source URL, an automated firewall badge, or a caller-supplied reference is
not approval. Legacy records stay stored but cannot create a new delivery.
"""

from datetime import datetime, timezone
import hashlib
import json


from app.models.patient_education_review import PatientEducationReview

CLINICAL_EDUCATION_EVENTS = frozenset(
    {"education_micro", "nutrition_tip", "fear_reassurance", "contextual_tip"}
)
REVIEW_REQUIRED = "patient_evidence_review_required"
CONTENT_FIELDS = (
    "patient_id",
    "applicable_condition",
    "applicable_medication",
    "theme_type",
    "title_en",
    "title_ru",
    "title_uz",
    "content_en",
    "content_ru",
    "content_uz",
    "action_item",
    "action_item_ru",
    "action_item_uz",
    "evidence_source",
    "source_url",
    "original_language",
    "was_translated",
    "slot_label",
    "burden_level",
)


def fingerprint(value):
    return hashlib.sha256(
        json.dumps(
            value, sort_keys=True, ensure_ascii=False, separators=(",", ":"), default=str
        ).encode()
    ).hexdigest()


def card_content_hash(card):
    return fingerprint({key: getattr(card, key, None) for key in CONTENT_FIELDS})


def _utc(value):
    return (
        value.replace(tzinfo=timezone.utc)
        if value.tzinfo is None
        else value.astimezone(timezone.utc)
    )


class EducationReviewRefused(ValueError):
    def __init__(self, code):
        self.code = code
        super().__init__(code)


def _bound_context(db, *, plan_id, patient_id, clinic_id, lock=False):
    from app.models.rehab_plan import RehabPlan
    from app.models.plan_generation_job import PlanGenerationJob
    from app.features.plan_generation.infrastructure.plan_writer import verified_pipeline_signature

    plan_query = db.query(RehabPlan).filter(
        RehabPlan.id == plan_id,
        RehabPlan.patient_id == patient_id,
        RehabPlan.clinic_id == clinic_id,
    )
    plan = (plan_query.with_for_update() if lock else plan_query).first()
    if (
        not plan
        or not plan.is_current_version
        or not plan.is_approved
        or not plan.approved_at
        or not plan.approved_by_id
    ):
        raise EducationReviewRefused("current_approved_plan_required")
    job_query = (
        db.query(PlanGenerationJob)
        .filter(
            PlanGenerationJob.plan_id == plan.id,
            PlanGenerationJob.patient_id == patient_id,
            PlanGenerationJob.clinic_id == clinic_id,
            PlanGenerationJob.status == "succeeded",
        )
        .order_by(PlanGenerationJob.created_at.desc())
    )
    job = (job_query.with_for_update() if lock else job_query).first()
    if not job or not job.approved_at:
        raise EducationReviewRefused("retrieved_plan_evidence_required")
    result = job.result_json or {}
    try:
        signature = verified_pipeline_signature(result)
    except Exception:
        raise EducationReviewRefused("plan_evidence_lineage_invalid") from None
    if not signature:
        raise EducationReviewRefused("plan_evidence_lineage_invalid")
    artifact = (result.get("__meta") or {}).get("artifact") or {}
    included = {
        str(row["evidence_id"]): row
        for row in artifact.get("evidence_pack", [])
        if isinstance(row, dict)
        and row.get("evidence_id")
        and row.get("title")
        and row.get("retraction_status") in {"pubmed_current", "label_version"}
    }
    # Only passages actually retrieved for this job AND included in its signed
    # artifact may be reviewed. Citation-only metadata is not usable evidence.
    evidence = {}
    checkpoint = job.candidate_checkpoint_json or {}
    for key, entry in (checkpoint.get("entries") or {}).items():
        if not key.startswith("evidence:") or not isinstance(entry, dict):
            continue
        for row in entry.get("articles", []):
            if not isinstance(row, dict):
                continue
            identity = str(row.get("pmid") or "")
            citation = included.get(identity)
            if not citation or row.get("title") != citation["title"]:
                continue
            if row.get("retraction_status") != citation["retraction_status"] or not row.get(
                "passage"
            ):
                continue
            evidence[identity] = {
                "evidence_id": identity,
                **{
                    field: row.get(field)
                    for field in (
                        "title",
                        "passage",
                        "url",
                        "source",
                        "journal",
                        "year",
                        "publication_types",
                        "retraction_status",
                    )
                },
            }
    if not evidence:
        raise EducationReviewRefused("retrieved_plan_evidence_required")
    revision = fingerprint(
        {
            "plan_id": plan.id,
            "patient_id": plan.patient_id,
            "clinic_id": plan.clinic_id,
            "version": plan.version_number,
            "approved_at": str(plan.approved_at),
            "approved_by": plan.approved_by_id,
            "job_id": job.id,
            "edit_count": job.edit_count,
            "artifact_signature": signature,
        }
    )
    return plan, job, evidence, revision


def review_context(db, *, card, plan_id, clinic_id):
    plan, job, evidence, revision = _bound_context(
        db, plan_id=plan_id, patient_id=card.patient_id, clinic_id=clinic_id
    )
    return {
        "card_id": card.id,
        "content_hash": card_content_hash(card),
        "plan_id": plan.id,
        "plan_revision": revision,
        "job_id": job.id,
        "job_edit_count": job.edit_count,
        "evidence": list(evidence.values()),
    }


def record_review(
    db,
    *,
    card,
    plan_id,
    clinic_id,
    reviewer_user_id,
    expected_content_hash,
    expected_plan_revision,
    evidence_ids,
    valid_until,
):
    from app.models.doctor_patient import DoctorPatient, active_assignment_filter

    if (
        not db.query(DoctorPatient.id)
        .filter(
            active_assignment_filter(
                doctor_id=reviewer_user_id, patient_id=card.patient_id, clinic_id=clinic_id
            )
        )
        .first()
    ):
        raise EducationReviewRefused("active_treating_assignment_required")
    if valid_until.tzinfo is None or _utc(valid_until) <= datetime.now(timezone.utc):
        raise EducationReviewRefused("future_review_expiry_required")
    plan, job, evidence, revision = _bound_context(
        db, plan_id=plan_id, patient_id=card.patient_id, clinic_id=clinic_id, lock=True
    )
    if card_content_hash(card) != expected_content_hash or revision != expected_plan_revision:
        raise EducationReviewRefused("education_review_revision_changed")
    identifiers = sorted(set(evidence_ids))
    if not identifiers or any(key not in evidence for key in identifiers):
        raise EducationReviewRefused("retrieved_plan_evidence_required")
    review = PatientEducationReview(
        card_id=card.id,
        patient_id=card.patient_id,
        clinic_id=clinic_id,
        plan_id=plan.id,
        job_id=job.id,
        job_edit_count=job.edit_count,
        plan_revision=revision,
        content_hash=expected_content_hash,
        evidence_ids=identifiers,
        evidence_hash=fingerprint([evidence[key] for key in identifiers]),
        reviewer_user_id=reviewer_user_id,
        valid_until=valid_until,
    )
    db.add(review)
    db.flush()
    return review


def _stored_patient_locale(card, patient):
    """Use explicit content-language metadata, never a base-UI fallback.

    Legacy cards have three stored variants. A Cyrillic or unknown preference
    is a missing presentation, even when another language has reviewed text.
    No transliteration or clinical text inference is authorized here.
    """
    from app.features.plan_generation.domain.entities import PlanLanguage

    language = PlanLanguage.match(getattr(patient, "primary_language", None))
    if language is None or language.value not in {"en", "ru", "uz"}:
        return None
    locale = language.value
    return locale if all(
        isinstance(getattr(card, f"{field}_{locale}", None), str)
        and getattr(card, f"{field}_{locale}").strip()
        for field in ("title", "content")
    ) else None


def card_is_authorized(db, card, *, now=None):
    if not card or not isinstance(getattr(card, "id", None), int):
        return False
    try:
        review = (
            db.query(PatientEducationReview)
            .filter(
                PatientEducationReview.card_id == card.id,
                PatientEducationReview.patient_id == card.patient_id,
            )
            .order_by(PatientEducationReview.id.desc())
            .first()
        )
        if (
            not isinstance(review, PatientEducationReview)
            or review.revoked_at
            or not review.reviewed_at
        ):
            return False
        if _utc(review.valid_until) <= (
            now or datetime.now(timezone.utc)
        ) or review.content_hash != card_content_hash(card):
            return False
        if (
            getattr(card, "firewall_status", None) != "PASSED"
            or getattr(card, "retraction_status", None) != "CLEAR"
        ):
            return False
        from app.models.patient import Patient
        patient = db.query(Patient).filter(Patient.id == card.patient_id).first()
        if not patient or not _stored_patient_locale(card, patient):
            return False
        plan, job, evidence, revision = _bound_context(
            db, plan_id=review.plan_id, patient_id=review.patient_id, clinic_id=review.clinic_id
        )
        from app.domain.plan.lifecycle import is_patient_visible

        if (
            not is_patient_visible(plan.status)
            or job.id != review.job_id
            or job.edit_count != review.job_edit_count
            or revision != review.plan_revision
        ):
            return False
        ids = review.evidence_ids or []
        return (
            bool(ids)
            and all(key in evidence for key in ids)
            and fingerprint([evidence[key] for key in ids]) == review.evidence_hash
        )
    except (EducationReviewRefused, TypeError, ValueError, AttributeError):
        return False


def notification_is_authorized(db, notification):
    if getattr(notification, "notification_type", None) not in CLINICAL_EDUCATION_EVENTS:
        return True
    if getattr(notification, "reference_type", None) != "patient_education_card" or not isinstance(
        getattr(notification, "reference_id", None), int
    ):
        return False
    from app.models.patient_education_card import PatientEducationCard
    from app.models.patient import Patient

    try:
        card = (
            db.query(PatientEducationCard)
            .filter(PatientEducationCard.id == notification.reference_id)
            .first()
        )
        if not card or not card_is_authorized(db, card):
            return False
        patient = (
            db.query(Patient)
            .filter(Patient.id == card.patient_id, Patient.user_id == notification.user_id)
            .first()
        )
        if not patient or getattr(notification, "patient_id", None) != card.patient_id:
            return False
        # The queued text itself must be an exact reviewed locale excerpt. A
        # forged card ID cannot authorize arbitrary text or a different dose.
        if getattr(notification, "template_key", None):
            return False
        language = _stored_patient_locale(card, patient)
        return bool(language) and (
            notification.title == (getattr(card, f"title_{language}", None) or "")[:200]
            and notification.body == (getattr(card, f"content_{language}", None) or "")[:200]
        )
    except (TypeError, ValueError, AttributeError):
        return False


REVIEW_PENDING_COPY = {
    "en": (
        "Education awaiting review",
        "Your care team must review the source evidence before this information can be shown.",
    ),
    "ru": (
        "Материал ожидает проверки",
        "Ваша лечащая команда должна проверить источники, прежде чем этот материал будет показан.",
    ),
    "uz": (
        "Maʼlumot tekshiruvni kutmoqda",
        "Bu maʼlumotni ko‘rsatishdan oldin davolovchi jamoangiz manbalarni tekshirishi kerak.",
    ),
    "uz-cyrl": (
        "Маълумот текширувни кутмоқда",
        "Бу маълумотни кўрсатишдан олдин даволовчи жамоангиз манбаларни текшириши керак.",
    ),
}


def reviewed_notification_text(db, notification, language="en"):
    """A placeholder preserves the inbox record without delivering its advice."""
    if notification_is_authorized(db, notification):
        return None
    return REVIEW_PENDING_COPY.get(language, REVIEW_PENDING_COPY["en"])
