"""Patient education card generator — Claude-powered, slot-aware.

Builds patient context from live DB (diagnosis, meds, plan phase, last
check-in) and asks Claude for personalized trilingual (en/ru/uz)
education cards. The slot label drives content type rotation per spec
§6 (morning/midday/evening) and pairs with the AdaptiveBurdenController
which limits the per-patient card count when pain/mood signals warrant
gentler delivery.

Cards are persisted to `patient_education_cards` with provenance fields
(`evidence_source`, `action_item`, `emoji_header`, `slot_label`,
`burden_level`, ...). Frontend reads via `/api/patient/learning/cards`.
"""

from __future__ import annotations

import json
import logging
import re
from datetime import datetime, timezone
from typing import Any, List, Literal, Optional

from sqlalchemy.orm import Session

from app.core.db_thread import db_in_thread_released
from app.models.daily_log import DailyLog
from app.models.patient import Patient
from app.models.patient_education_card import PatientEducationCard
from app.models.patient_learning_stat import PatientLearningStat
from app.models.patient_medication import PatientMedication
from app.models.rehab_plan import RehabPlan
from app.models.baseline_assessment import BaselineAssessment
from app.models.patient_allergy import PatientAllergy
from app.services.education_guideline_registry import guidelines_for, format_for_prompt
from app.services.adaptive_burden_controller import AdaptiveBurdenController
from app.services.llm_router import get_llm_router
from app.services.patient_education_firewall import PatientEducationFirewall

logger = logging.getLogger(__name__)


Slot = Literal["morning", "midday", "evening"]

# Per spec §6: each slot rotates through a fixed mix of content types.
# Two slashes mean "one or the other" — the LLM picks based on the
# patient context (e.g. labs available → lab_explainer, otherwise
# medication_guide).
SLOT_CONTENT_PLAN: dict[str, list[str]] = {
    "morning": [
        "medication_guide|lab_explainer",
        "condition_explainer|exercise_rationale",
        "disease_discovery|disease_news",
        "recovery_milestone",
    ],
    "midday": [
        "nutrition_lifestyle",
        "treatment_advance|success_story",
    ],
    "evening": [
        "mental_health",
        "disease_news|disease_discovery",
        "warning_signs",
        "recovery_milestone",
    ],
}

ALLOWED_THEMES = {
    "condition_explainer",
    "medication_guide",
    "exercise_rationale",
    "nutrition_lifestyle",
    "lab_explainer",
    "warning_signs",
    "recovery_milestone",
    "mental_health",
    "disease_discovery",
    "disease_news",
    "treatment_advance",
    "success_story",
}


_SYSTEM_PROMPT_TEMPLATE = """You are the UzCure Patient Education Engine —
a warm, clear, evidence-based health educator that helps patients
understand their own recovery.

WHO YOU ARE TALKING TO
You are talking to a PATIENT (not a doctor). Reading level: 6th grade
(age 12). Sentences ≤20 words. No medical jargon without one-line
definition. Trilingual: every card has English, Russian (Cyrillic), and
Uzbek (Latin) versions. Russian MUST be in Cyrillic — never
transliterated. Uzbek MUST use Latin with `oʻ` and `gʻ` correctly.

ABSOLUTE RULES (never break)
1. NEVER advise changing medication dose, timing, or stopping a drug.
2. NEVER diagnose or suggest a new condition.
3. NEVER contradict the doctor's plan.
4. NEVER use frightening language: avoid "fatal", "terminal",
   "incurable", "death", "die", "failure" (say "weak heart" instead of
   "heart failure").
5. NEVER discuss prognosis, survival rates, or cancer staging.
6. NEVER generate content about conditions NOT in the patient's chart.
7. ALWAYS reference the patient's first name in each card.
8. ALWAYS connect to the patient's own data (their meds, exercises,
   vitals, plan phase). Use REAL values from the input — never invent.

EVIDENCE GROUNDING — cite the patient's condition-specific guidelines
Ground every factual claim in the current, mainstream recommendations of these
authoritative international bodies, selected for THIS patient's condition and
comorbidities:
{guidelines}
Rules for evidence_source:
- Name ONE specific retrieved source from the list above per card and rotate across
  that list. Do not introduce a source that is absent from the retrieved evidence.
- Reflect that body's real, current recommendations. Draw on the patient's FULL case
  history above (diagnosis, ICD code, comorbidities, medications, age). Never invent
  a guideline the list does not support. Never cite PMIDs/DOIs.
- Match the source to the card topic (a medication card → a body covering that
  condition; an exercise/recovery card → the rehab or specialty society).

CONTENT TYPES YOU MAY EMIT (theme_type field):
condition_explainer · medication_guide · exercise_rationale ·
nutrition_lifestyle · lab_explainer · warning_signs · recovery_milestone ·
mental_health · disease_discovery · disease_news · treatment_advance ·
success_story

DELIVERY SLOT: {slot}
Per spec §6, this slot must rotate through these content slots in order
(pick the option after the slash that matches the patient's data best):

{slot_plan}

EMOJI HEADER: pick one relevant emoji per card:
condition→🧠/❤️/🦴/🫁/🩸  medication→💊  exercise→💪/🏃/🚶
nutrition→🥗/🍎/💧  lab→🩸/🩺  warning→⚠️  milestone→🏅/🎉/📈
mental_health→💙/🌅  disease_discovery→🔬  disease_news→📰
treatment_advance→🌟  success_story→🏅

LENGTH per card: 80-180 words in each language (en, ru, uz). Never
exceed 250 words.

OUTPUT FORMAT: strict JSON only. No markdown fences, no commentary.
Schema:
{{
  "cards": [
    {{
      "theme_type": "<one of allowed list above>",
      "title_en": "≤60 chars, includes trailing emoji",
      "title_ru": "≤60 chars in Cyrillic, includes trailing emoji",
      "title_uz": "≤60 chars in Latin Uzbek, includes trailing emoji",
      "content_en": "80-180 word body in English",
      "content_ru": "80-180 word body in Russian Cyrillic",
      "content_uz": "80-180 word body in Latin Uzbek",
      "action_item": "ONE concrete English action the patient can do today",
      "action_item_ru": "Same action, in Russian Cyrillic",
      "action_item_uz": "Same action, in Latin Uzbek",
      "evidence_source": "Trust badge: '📋 Based on: <body>' where <body> is ONE "
                         "specific society from the EVIDENCE GROUNDING list, "
                         "rotated across cards. Never invent a source.",
      "emoji_header": "single emoji from set above",
      "related_emoji_sticker": "optional motivational badge text, "
                               "omit on warning_signs",
      "read_time_minutes": 1
    }}
  ]
}}
"""


def _build_patient_context(db: Session, patient: Patient) -> dict[str, Any]:
    plan: Optional[RehabPlan] = (
        db.query(RehabPlan)
        .filter(
            RehabPlan.patient_id == patient.id,
            RehabPlan.clinic_id == patient.clinic_id,
            RehabPlan.is_current_version.is_(True),
        )
        .order_by(RehabPlan.created_at.desc(), RehabPlan.id.desc())
        .first()
    )
    meds: list[PatientMedication] = (
        db.query(PatientMedication)
        .filter(
            PatientMedication.patient_id == patient.id,
            PatientMedication.clinic_id == patient.clinic_id,
            PatientMedication.is_active.is_(True),
        )
        .all()
    )
    last_log: Optional[DailyLog] = (
        db.query(DailyLog)
        .filter(DailyLog.patient_id == patient.id)
        .order_by(DailyLog.log_date.desc())
        .first()
    )
    stat: Optional[PatientLearningStat] = (
        db.query(PatientLearningStat).filter(PatientLearningStat.patient_id == patient.id).first()
    )

    # Full case history — the education must be grounded in the WHOLE patient, not
    # just the rehab-plan diagnosis. Comorbidities + ICD code drive which
    # international guideline bodies are relevant; allergies keep any lifestyle/med
    # education safe. All read defensively (fail-open to empty).
    diagnosis = (plan.diagnosis if plan else None) or "unknown"
    icd_code = getattr(plan, "diagnosis_icd_code", None) if plan else None

    comorbidities: list[str] = []
    try:
        baseline: Optional[BaselineAssessment] = (
            db.query(BaselineAssessment)
            .filter(BaselineAssessment.patient_id == patient.id)
            .order_by(BaselineAssessment.id.desc())
            .first()
        )
        raw = getattr(baseline, "comorbidities", None) if baseline else None
        if isinstance(raw, list):
            comorbidities = [str(x).strip() for x in raw if str(x).strip()]
        elif isinstance(raw, str) and raw.strip():
            comorbidities = [s.strip() for s in raw.split(",") if s.strip()]
    except Exception:  # pragma: no cover - defensive
        comorbidities = []

    allergies: list[str] = []
    try:
        allergies = [
            str(a.allergen).strip()
            for a in db.query(PatientAllergy).filter(PatientAllergy.patient_id == patient.id).all()
            if getattr(a, "allergen", None) and str(a.allergen).strip()
        ]
    except Exception:  # pragma: no cover - defensive
        allergies = []

    age_years: Optional[int] = None
    dob = getattr(patient, "date_of_birth", None)
    if dob is not None:
        today = datetime.now(timezone.utc)
        age_years = today.year - dob.year - ((today.month, today.day) < (dob.month, dob.day))

    guideline_sources = guidelines_for(diagnosis, icd_code, comorbidities)

    return {
        "first_name": getattr(patient, "first_name", None) or "",
        "diagnosis": diagnosis,
        "diagnosis_icd_code": icd_code,
        "comorbidities": comorbidities,
        "allergies": allergies,
        "age_years": age_years,
        "gender": getattr(patient, "gender_identity", None),
        "current_phase": plan.current_phase_number if plan else None,
        "total_phases": plan.total_phases if plan else None,
        "plan_status": plan.status if plan else None,
        "medications": [{"name": m.drug_name, "class": m.drug_class, "dose": m.dose} for m in meds],
        # The condition-specific international guideline bodies this patient's content
        # must be grounded in (drives evidence_source — not a generic WHO default).
        "guideline_sources": guideline_sources,
        # Firewall + AdaptiveBurden inputs:
        "last_pain_score": last_log.pain_score if last_log else None,
        "last_mood_score": last_log.mood_score if last_log else None,
        "last_fatigue": last_log.fatigue_level if last_log else None,
        "learning_streak_days": stat.learning_streak_days if stat else 0,
        "total_articles_read": stat.total_articles_read if stat else 0,
        # Used by firewall off-topic check:
        "diagnoses": ([{"name": plan.diagnosis}] if plan and plan.diagnosis else []),
    }


def _extract_json(text: str) -> dict[str, Any]:
    candidate = text.strip()
    fence = re.search(r"```(?:json)?\s*(\{.*?\})\s*```", candidate, re.DOTALL)
    if fence:
        candidate = fence.group(1)
    else:
        start = candidate.find("{")
        end = candidate.rfind("}")
        if start != -1 and end > start:
            candidate = candidate[start : end + 1]
    return json.loads(candidate)


def _format_slot_plan(slot: Slot) -> str:
    plan = SLOT_CONTENT_PLAN.get(slot, SLOT_CONTENT_PLAN["midday"])
    return "\n".join(f"  {i + 1}. {item}" for i, item in enumerate(plan))


def _validate_evidence_source(
    evidence_source: Optional[str], allowed_sources: Optional[List[str]]
) -> Optional[str]:
    """Verify the card's "📋 Based on: <body>" trust badge is actually grounded.

    The badge is stored verbatim from the LLM's own output; without a check the
    model could name any society (or one outside the grounding set) and the card
    would display an unearned "based on <authority>" badge. Only keep the badge
    when the claimed body genuinely appears in the guideline set we provided;
    otherwise drop it (return None) so no ungrounded trust badge is shown.
    """
    if not evidence_source or not isinstance(evidence_source, str):
        return None
    if not allowed_sources:
        # No grounding set to validate against → cannot verify → no badge.
        return None
    haystack = evidence_source.lower()
    for src in allowed_sources:
        if src and str(src).strip().lower() in haystack:
            return evidence_source
    return None


async def generate_cards_for_patient(
    db: Session,
    patient_id: int,
    *,
    slot: Slot = "midday",
    count: int = 3,
) -> List[PatientEducationCard]:
    """Generate up to `count` education cards for the patient via Claude.

    The `slot` arg drives both the prompt template (slot-specific content
    type rotation) and the persisted `slot_label`. Returns inserted card
    rows; caller commits.
    """

    def _read():
        patient = db.query(Patient).filter(Patient.id == patient_id).first()
        ctx = _build_patient_context(db, patient) if patient else None
        return patient, ctx

    # In the threadpool: the scheduler awaits this on the event loop. The hop
    # ends its read, so no transaction stays open across the LLM call below;
    # the cards added after it are still the caller's to commit (P2-T18).
    patient, ctx = await db_in_thread_released(db, _read)
    if not patient:
        raise ValueError(f"Patient {patient_id} not found")

    if not ctx.get("guideline_sources"):
        logger.warning(
            "patient_education_generator: withholding cards for patient=%s; "
            "no retrieved applicable evidence",
            patient.id,
        )
        return []

    # Apply only an explicitly clinician-approved content burden. In the
    # absence of approved configuration the controller fails closed to its
    # conservative delivery level; it never infers a clinical rule from pain,
    # mood, age, engagement, or treatment phase.
    burden = AdaptiveBurdenController()
    burden_level = burden.compute_burden_level(ctx)
    if burden.should_skip_slot(burden_level, slot):
        logger.info(
            "patient_education_generator: skipping slot=%s patient=%s burden=%s",
            slot,
            patient.id,
            burden_level,
        )
        return []
    max_for_slot = burden.get_max_articles(burden_level, slot) or count
    effective_count = min(count, max_for_slot)
    tone_override = burden.get_tone_override(burden_level)

    system_prompt = _SYSTEM_PROMPT_TEMPLATE.format(
        slot=slot,
        slot_plan=_format_slot_plan(slot),
        guidelines=format_for_prompt(ctx.get("guideline_sources") or []),
    )
    if tone_override == "comfort":
        system_prompt += (
            "\n\nTONE OVERRIDE — the clinician-approved content setting is comfort. "
            "Generate ONLY mental_health cards. "
            "Pure validation, no educational push, no upbeat language, no "
            "stickers, no celebration. End with gentle when-to-call-doctor "
            "guidance."
        )
    user_prompt = (
        f"Patient context:\n{json.dumps(ctx, ensure_ascii=False, indent=2)}\n\n"
        f"Generate up to {effective_count} education cards for the "
        f"**{slot}** slot. Follow the slot content rotation strictly. If "
        f"a content type is not applicable for this patient (e.g. no "
        f"labs, no streak), skip it instead of inventing data. Return "
        f"JSON only."
    )

    router = get_llm_router()
    # The education engine's own instruction is the system message; it used to
    # ride inside the user message under the router's plan-generator default.
    response = await router.generate_subtask(
        user_prompt,
        max_tokens=4096,
        system_instruction=system_prompt,
    )
    try:
        payload = _extract_json(response.text)
    except json.JSONDecodeError as exc:
        logger.error(
            "patient_education_generator: JSON parse failed",
            extra={"patient_id": patient_id, "slot": slot, "error": str(exc)[:200]},
        )
        raise

    cards_data = payload.get("cards", [])
    if not isinstance(cards_data, list) or not cards_data:
        raise ValueError("LLM response did not contain a non-empty cards array")

    now = datetime.now(timezone.utc)
    inserted: List[PatientEducationCard] = []
    firewall = PatientEducationFirewall()
    rejected = 0
    flagged = 0
    for card in cards_data[:effective_count]:
        if not isinstance(card, dict):
            continue
        theme = (card.get("theme_type") or "condition_explainer").strip()
        if theme not in ALLOWED_THEMES:
            logger.warning(
                "patient_education_generator: unknown theme '%s' patient=%s — coercing",
                theme,
                patient.id,
            )
            theme = "condition_explainer"

        sticker = card.get("related_emoji_sticker")
        # Spec §5: NO sticker on warning_signs
        if theme == "warning_signs":
            sticker = None

        # Firewall validate (spec §12). Reject critical (medication-dose
        # advice or frightening language); persist FLAGGED for soft issues
        # so the doctor channel can audit later.
        firewall_input = {
            "theme_type": theme,
            "content_en": card.get("content_en") or "",
            "related_emoji_sticker": sticker,
        }
        firewall.validate(firewall_input, ctx)
        firewall_status = firewall_input.get("firewall_status", "PASSED")
        if firewall_status == "REJECTED":
            rejected += 1
            logger.warning(
                "patient_education_generator: card REJECTED patient=%s theme=%s flags=%s",
                patient.id,
                theme,
                firewall_input.get("firewall_flags", [])[:3],
            )
            continue
        if firewall_status == "FLAGGED":
            flagged += 1

        row = PatientEducationCard(
            patient_id=patient.id,
            theme_type=theme,
            title_en=card.get("title_en") or "",
            title_ru=card.get("title_ru") or None,
            title_uz=card.get("title_uz") or None,
            content_en=card.get("content_en") or "",
            content_ru=card.get("content_ru") or None,
            content_uz=card.get("content_uz") or None,
            reading_level="SIMPLE",
            # Only keep the "based on <society>" trust badge when the claimed body
            # is actually in the guideline set we grounded the prompt on — an
            # unverifiable badge is dropped rather than shown as earned.
            evidence_source=_validate_evidence_source(
                card.get("evidence_source"), ctx.get("guideline_sources")
            ),
            action_item=card.get("action_item") or None,
            action_item_ru=card.get("action_item_ru") or None,
            action_item_uz=card.get("action_item_uz") or None,
            emoji_header=card.get("emoji_header") or None,
            related_emoji_sticker=(sticker or None) if sticker else None,
            read_time_minutes=card.get("read_time_minutes") or 1,
            delivered_at=now,
            firewall_status=firewall_status,
            # CLEAR by construction: education cards cite guideline SOCIETIES (now
            # validated above), not specific PMIDs/DOIs, so there is no cited study
            # that could be retracted. Study-level retraction gating applies to the
            # PubMed/evidence path, not to these society-grounded cards.
            retraction_status="CLEAR",
            was_translated=False,
            original_language="en",
            slot_label=slot,
            burden_level=burden_level,
        )
        db.add(row)
        inserted.append(row)

    logger.info(
        "patient_education_generator: created %d cards (flagged=%d rejected=%d) "
        "patient=%s slot=%s tokens_in=%s tokens_out=%s cost=%s",
        len(inserted),
        flagged,
        rejected,
        patient.id,
        slot,
        getattr(response, "input_tokens", 0),
        getattr(response, "output_tokens", 0),
        getattr(response, "estimated_cost_usd", 0.0),
    )
    return inserted
