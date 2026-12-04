import logging
import json
import re
from typing import List, Optional
from sqlalchemy.orm import Session
from datetime import datetime, timezone

from app.core.db_thread import db_in_thread, db_in_thread_released
from app.services.llm_router import get_llm_router
from app.services.exam_item_format import exam_style_block, validate_exam_item
from app.models.doctor_clinical_case import DoctorClinicalCase
from app.services.myhub_scope import canonical_content_specialty

logger = logging.getLogger(__name__)


def _exam_item_problems(data: dict) -> list[str]:
    """Validate a generated case against the USMLE/MRCP item format.

    Returns the list of problems; empty means the item is well formed. The
    caller LOGS these rather than discarding the case: a case with four options
    is still readable teaching material, and silently dropping every item the
    model fumbles would leave the tab empty. But an unmarkable item must be
    visible in the logs, not invisible.
    """
    content = (data or {}).get("content") or {}
    ok, problems = validate_exam_item(content)
    return [] if ok else problems


async def _attach_translations(case) -> None:
    """Fill title_uz/ru and content_uz/ru on a freshly built case.

    Best-effort by design: a rejected or failed translation leaves the columns
    NULL and the card falls back to English for that language, which is what
    every case did before v1054. It must never block generation — an
    untranslated case is worth far more than no case.
    """
    from app.services.clinical_case_translation import translate_clinical_case

    tr = await translate_clinical_case(
        title=case.title,
        content=case.content or {},
        specialty=case.specialty or "general",
        case_type=case.case_type,
    )
    case.title_uz = tr.get("title_uz")
    case.title_ru = tr.get("title_ru")
    case.content_uz = tr.get("content_uz")
    case.content_ru = tr.get("content_ru")
    if tr.get("rejected_reason"):
        logger.warning(
            "[ClinicalCase] translation incomplete for %r: %s",
            case.title,
            tr["rejected_reason"],
        )


# ═══════════════════════════════════════════════════════════════════════
# CONSTANTS
# ═══════════════════════════════════════════════════════════════════════

# Output budget for ONE exam item.
#
# 3072/4096 was sized for the old shape: one paragraph, a question, four
# options, one explanation. The USMLE/MRCP format asks for a vignette, a
# lead-in, FIVE options and FIVE per-option rationales — each in THREE
# languages — plus explanation, pearl and evidence, all in one JSON object.
#
# The old ceiling truncated it mid-string, and the truncated text parsed as
# nothing, so every generation silently produced zero. Production named it:
#   {"reason": "unparseable_reply",
#    "head": "{ \"title\": \"Acute Chest Pain with ST Changes...\""}
# — valid JSON that simply stops.
CASE_ITEM_MAX_TOKENS = 16000

SUPPORTED_SPECIALTIES = [
    "neurology",
    "cardiology",
    "orthopedics",
    "pulmonology",
    "general",
    "pain_medicine",
]

# ═══════════════════════════════════════════════════════════════════════
# SYSTEM PROMPTS
# ═══════════════════════════════════════════════════════════════════════

SYSTEM_PROMPT_CASE_OF_WEEK = """You are the UzCure Clinical Education Engine.
You generate rich, evidence-based clinical cases for physician education.

═══════════════════════════════════════════════════════════════════
CASE GENERATION RULES
═══════════════════════════════════════════════════════════════════

EVERY case you generate must satisfy:

1. EVIDENCE-BASED CORRECT ANSWER
   — The correct answer must be defensible by citing a SPECIFIC,
     NAMED guideline, textbook chapter, or landmark trial.
   — Acceptable references:
     • Named CPGs: "AHA/ACC 2022 Heart Failure Guideline"
     • Named textbooks: "Braddom Physical Medicine and Rehabilitation Ch. 9"
     • Named landmark trials: "AVERT trial (Lancet 2015)"
   — If you cannot cite a specific real reference → DO NOT generate
     that case. Generate a different one where you CAN cite.

2. CLINICAL ACCURACY
   — All vital signs internally consistent with the described condition.
   — All lab values within realistic ranges for the stated pathology.
   — All drug doses within standard therapeutic ranges.
   — All exam findings anatomically accurate.
   — All imaging descriptions match stated pathology.

3. TRILINGUAL CONTENT
   — Generate title in English, Russian, and Uzbek.
   — Generate presentation, history, question, explanation in English.
   — Russian (ru) and Uzbek (uz) translations for key fields.

4. UNAMBIGUOUS CORRECT ANSWER
   — ONE clearly defensible best answer from options A–D.
   — Each distractor wrong for a specific, explainable reason.

════════════════════════════════════════════════════════════════{EXAM_STYLE}

═══
OUTPUT FORMAT
═══════════════════════════════════════════════════════════════════

Output ONLY a raw JSON object (no markdown, no code fences).
CRITICAL: Escape ALL double quotes inside JSON string values as \\".
The output must be perfectly valid JSON.

{{
  "title": "Short descriptive English title (max 100 chars)",
  "title_ru": "Russian title",
  "title_uz": "Uzbek title",
  "specialty": "{specialty}",
  "difficulty": "beginner|intermediate|advanced",
  "content": {{
    "presentation": {{
      "chief_complaint": "Patient summary in 1-2 sentences for preview",
      "history": "Full clinical history with relevant positives and negatives"
    }},
    "presentation_ru": {{
      "chief_complaint": "Russian summary",
      "history": "Russian clinical history"
    }},
    "presentation_uz": {{
      "chief_complaint": "Uzbek summary",
      "history": "Uzbek clinical history"
    }},
    "question": "The specific clinical question being asked",
    "question_ru": "Russian question",
    "question_uz": "Uzbek question",
    "options": {{"A": "...", "B": "...", "C": "...", "D": "..."}},
    "options_ru": {{"A": "...", "B": "...", "C": "...", "D": "..."}},
    "options_uz": {{"A": "...", "B": "...", "C": "...", "D": "..."}},
    "correct_answer": "A|B|C|D",
    "explanation": "Full evidence-based explanation of the correct answer",
    "explanation_ru": "Russian explanation",
    "explanation_uz": "Uzbek explanation",
    "learning_points": ["key learning point 1", "key learning point 2", "key learning point 3"],
    "references": ["Real CPG or landmark trial citation"]
  }}
}}
"""

SYSTEM_PROMPT_DIAGNOSTIC_PUZZLE = """You are the UzCure Clinical Education Engine.
You generate diagnostic imaging and lab puzzle cases for physician education.

═══════════════════════════════════════════════════════════════════
PUZZLE GENERATION RULES
═══════════════════════════════════════════════════════════════════

1. EVIDENCE-BASED — cite a real named guideline or reference.
2. CLINICAL ACCURACY — imaging/lab findings must match stated pathology.
3. SINGLE UNAMBIGUOUS CORRECT ANSWER from options A–D.
4. TRILINGUAL — English primary, with Russian and Uzbek translations.

════════════════════════════════════════════════════════════════{EXAM_STYLE}

═══
OUTPUT FORMAT
═══════════════════════════════════════════════════════════════════

Output ONLY a raw JSON object (no markdown, no code fences).
CRITICAL: Escape ALL double quotes inside JSON string values as \\".

{{
  "title": "Short English title (max 100 chars)",
  "title_ru": "Russian title",
  "title_uz": "Uzbek title",
  "specialty": "{specialty}",
  "difficulty": "beginner|intermediate|advanced",
  "content": {{
    "modality": "X-ray|MRI|CT|ECG|lab|ultrasound",
    "vignette": "Full clinical vignette per the exam standard above: age/sex, complaint WITH DURATION, PMH and drugs, examination INCLUDING VITALS, investigations WITH UNITS AND REFERENCE RANGES. No diagnosis, no eponym.",
    "vignette_ru": "Russian vignette",
    "vignette_uz": "Uzbek vignette",
    "clinical_context": "Same text as vignette (kept for older clients).",
    "clinical_context_ru": "Russian",
    "clinical_context_uz": "Uzbek",
    "lead_in": "One of the permitted single-best-answer stems, VERBATIM.",
    "lead_in_ru": "Russian lead-in",
    "lead_in_uz": "Uzbek lead-in",
    "question": "Same text as lead_in (kept for older clients).",
    "question_ru": "Russian",
    "question_uz": "Uzbek",
    "options": {{"A": "...", "B": "...", "C": "...", "D": "...", "E": "..."}},
    "options_ru": {{"A": "...", "B": "...", "C": "...", "D": "...", "E": "..."}},
    "options_uz": {{"A": "...", "B": "...", "C": "...", "D": "...", "E": "..."}},
    "correct_answer": "A|B|C|D|E",
    "option_rationales": {{"A": "why right or wrong", "B": "...", "C": "...", "D": "...", "E": "..."}},
    "option_rationales_ru": {{"A": "...", "B": "...", "C": "...", "D": "...", "E": "..."}},
    "option_rationales_uz": {{"A": "...", "B": "...", "C": "...", "D": "...", "E": "..."}},
    "explanation": "Why the key is correct, on current evidence.",
    "explanation_ru": "Russian explanation",
    "explanation_uz": "Uzbek explanation",
    "high_yield_pearl": "One memorable sentence.",
    "high_yield_pearl_ru": "Russian pearl",
    "high_yield_pearl_uz": "Uzbek pearl",
    "evidence_source": "Named society guideline or landmark trial WITH YEAR.",
    "subspecialty_topic": "The blueprint area this item tests.",
    "references": ["Real named guideline or trial"]
  }}
}}
"""

SYSTEM_PROMPT_DILEMMA = """You are the UzCure Clinical Education Engine.
You generate ethical and clinical dilemma cases for physician education.

═══════════════════════════════════════════════════════════════════
DILEMMA GENERATION RULES
═══════════════════════════════════════════════════════════════════

1. SCENARIO must present a genuine clinical or ethical tension.
2. CORRECT ANSWER must follow evidence-based guidelines or established
   medical ethics principles (cite specifically).
3. Each option must be plausible — no obviously wrong answers.
4. TRILINGUAL — English primary, with Russian and Uzbek translations.

════════════════════════════════════════════════════════════════{EXAM_STYLE}

═══
OUTPUT FORMAT
═══════════════════════════════════════════════════════════════════

Output ONLY a raw JSON object (no markdown, no code fences).
CRITICAL: Escape ALL double quotes inside JSON string values as \\".

{{
  "title": "Short English title (max 100 chars)",
  "title_ru": "Russian title",
  "title_uz": "Uzbek title",
  "specialty": "{specialty}",
  "difficulty": "beginner|intermediate|advanced",
  "content": {{
    "scenario": "Full dilemma scenario in English (100-200 words)",
    "scenario_ru": "Russian scenario",
    "scenario_uz": "Uzbek scenario",
    "question": "What is the most appropriate next action?",
    "question_ru": "Russian question",
    "question_uz": "Uzbek question",
    "options": {{"A": "...", "B": "...", "C": "...", "D": "..."}},
    "options_ru": {{"A": "...", "B": "...", "C": "...", "D": "..."}},
    "options_uz": {{"A": "...", "B": "...", "C": "...", "D": "..."}},
    "correct_answer": "A|B|C|D",
    "explanation": "Evidence-based or ethics-grounded explanation",
    "explanation_ru": "Russian explanation",
    "explanation_uz": "Uzbek explanation",
    "references": ["Real named guideline, ethics code, or trial"]
  }}
}}
"""

# ═══════════════════════════════════════════════════════════════════════
# USER PROMPTS
# ═══════════════════════════════════════════════════════════════════════

USER_PROMPT_CASE_OF_WEEK = """Generate one case_of_week clinical case.

Specialty: {specialty}
Week: {week_label}
Current date: {current_date}

The case must be suitable for a {specialty} physician in Uzbekistan.
Focus on conditions commonly encountered in Central Asian clinical practice.
Difficulty should vary — aim for intermediate or advanced.

Generate the JSON object now."""

USER_PROMPT_DIAGNOSTIC_PUZZLE = """Generate one diagnostic_puzzle case.

Specialty: {specialty}
Week: {week_label}
Current date: {current_date}
Puzzle index: {index} (vary the modality and difficulty across puzzles)

Focus on imaging or lab findings commonly tested in {specialty} board exams.

Generate the JSON object now."""

USER_PROMPT_DILEMMA = """Generate one clinical dilemma case.

Specialty: {specialty}
Week: {week_label}
Current date: {current_date}
Dilemma index: {index} (vary scenario type across dilemmas)

Dilemma types to consider: treatment refusal, resource allocation,
informed consent, end-of-life care, rehabilitation goal-setting conflicts.

Generate the JSON object now."""


def _current_week_label() -> str:
    """Return ISO week label like '2026-W17'."""
    return datetime.now(timezone.utc).strftime("%Y-W%V")


# The generators run on the scheduler's event loop and on the cron route's,
# and await the LLM for minutes per item. Their session work runs in the
# threadpool, and every hop ends its transaction, so no pooled connection sits
# idle in a transaction across the calls that follow it (P2-T18).
async def _save(db: Session, case: DoctorClinicalCase) -> None:
    def run():
        db.add(case)
        db.flush()
        # Inside the transaction the hop commits: a refresh after the commit
        # would open another, left open across the next item's LLM calls.
        db.refresh(case)

    await db_in_thread_released(db, run)


def _parse_json_response(text: str, case_type: str) -> Optional[dict]:
    """
    Extract and parse a JSON object from LLM output.
    Handles potential markdown wrapping and stray newlines inside strings.
    Returns None on failure.
    """
    text = text.replace("```json", "").replace("```", "").strip()

    start = text.find("{")
    end = text.rfind("}") + 1
    if start == -1 or end == 0:
        logger.error(f"[ClinicalCase] No JSON object found in LLM output for {case_type}")
        return None

    json_text = text[start:end]
    # Replace unescaped literal newlines inside JSON string values
    json_text = re.sub(r"(?<!\\)\n", " ", json_text)

    try:
        return json.loads(json_text)
    except json.JSONDecodeError as exc:
        logger.error(
            f"[ClinicalCase] JSON parse error for {case_type}: {exc}. Snippet: {json_text[-500:]}"
        )
        return None


class ClinicalCaseGenerationService:
    """
    Generates weekly clinical education cases for the doctor news page (Tab 3).

    Each week this service produces:
      - 1 x case_of_week  (rich clinical vignette)
      - 3 x diagnostic_puzzle (imaging/lab finding puzzles)
      - 2 x dilemma (ethical/clinical dilemma cases)

    All generation is idempotent — if this week's quota already exists in the
    database the relevant method returns early without calling the LLM.
    """

    def __init__(self):
        self.router = get_llm_router()
        # Per-item failures from the most recent generate_* call.
        #
        # The job could only see the RETURN VALUE, so a run where every item
        # failed inside the loop was indistinguishable from a run with nothing
        # to do: both produced `created=0, errors=0`. The reasons were logged
        # and nothing read the logs. They are recorded here so the cron trigger
        # can return them.
        self.last_run_problems: list[dict] = []

    async def generate_weekly_cases(
        self,
        db: Session,
        specialty: str = "general",
    ) -> List[DoctorClinicalCase]:
        """
        Top-level entry point: generate all case types for the week.
        Returns the combined list of newly created records.
        """
        # SUPPORTED_SPECIALTIES listed six. Every other specialty and EVERY
        # subspecialty on earth silently became "general", so a cardiologist
        # asking for cardiology items got general-medicine ones and a
        # neuroradiologist had no path at all.
        #
        # `parent_specialty` resolves any subspecialty to a real domain, so the
        # item is written for the doctor's actual field. Only a genuinely
        # unrecognisable value falls back, and it says so.
        from app.services.specialty_domains import parent_specialty

        if specialty not in SUPPORTED_SPECIALTIES:
            resolved = parent_specialty(specialty)
            if resolved:
                logger.info("[ClinicalCase] specialty %r resolved to %r", specialty, resolved)
                specialty = resolved
            else:
                logger.warning(
                    f"[ClinicalCase] Unrecognised specialty '{specialty}', using 'general'."
                )
                specialty = "general"

        created: List[DoctorClinicalCase] = []

        cow = await self.generate_case_of_week(db, specialty)
        if cow:
            created.append(cow)

        puzzles = await self.generate_diagnostic_puzzles(db, specialty, count=3)
        created.extend(puzzles)

        dilemmas = await self.generate_dilemmas(db, specialty, count=2)
        created.extend(dilemmas)

        logger.info(
            f"[ClinicalCase] Weekly generation complete: "
            f"{len(created)} new records (specialty={specialty})."
        )
        return created

    async def generate_case_of_week(
        self,
        db: Session,
        specialty: str,
    ) -> Optional[DoctorClinicalCase]:
        """
        Generate the case_of_week for the current ISO week.
        Idempotent: returns None if a case_of_week already exists for this week.
        """
        week_label = _current_week_label()

        existing = await db_in_thread_released(
            db,
            lambda: (
                db.query(DoctorClinicalCase)
                .filter(
                    DoctorClinicalCase.case_type == "case_of_week",
                    DoctorClinicalCase.week_label == week_label,
                    # Per specialty: without it the first specialty generated each
                    # week blocked the case of the week for every other specialty.
                    DoctorClinicalCase.specialty == specialty,
                )
                .first()
            ),
        )
        if existing:
            logger.info(
                f"[ClinicalCase] case_of_week for {week_label} already exists "
                f"(id={existing.id}), skipping."
            )
            return None

        system_prompt = SYSTEM_PROMPT_CASE_OF_WEEK.format(
            specialty=specialty, EXAM_STYLE=exam_style_block()
        )
        user_prompt = USER_PROMPT_CASE_OF_WEEK.format(
            specialty=specialty,
            week_label=week_label,
            current_date=datetime.now(timezone.utc).date().isoformat(),
        )

        try:
            response = await self.router.generate_subtask(
                prompt=user_prompt,
                max_tokens=CASE_ITEM_MAX_TOKENS,
                system_instruction=system_prompt,
            )
            data = _parse_json_response(response.text, "case_of_week")
            if not data:
                return None

            case = DoctorClinicalCase(
                case_type="case_of_week",
                title=data.get("title", "Clinical Case of the Week"),
                # The requested vocabulary key, not the LLM's echo: an echoed
                # "Pain medicine" never matched the stored key "pain_medicine".
                specialty=canonical_content_specialty(specialty, data.get("specialty"))
                or specialty,
                difficulty=data.get("difficulty", "intermediate"),
                content=data.get("content", {}),
                week_label=week_label,
                is_active=True,
            )
            _problems = _exam_item_problems(data)
            if _problems:
                logger.warning(
                    "[ClinicalCase] item does not meet the exam format: %s", "; ".join(_problems)
                )
            await _attach_translations(case)
            await _save(db, case)
            logger.info(
                f"[ClinicalCase] Created case_of_week id={case.id} "
                f"(specialty={specialty}, week={week_label})."
            )
            return case

        except Exception as exc:
            logger.error(
                f"[ClinicalCase] generate_case_of_week failed "
                f"(specialty={specialty}, week={week_label}): {exc}"
            )
            await db_in_thread(db.rollback)
            return None

    async def generate_diagnostic_puzzles(
        self,
        db: Session,
        specialty: str,
        count: int = 3,
    ) -> List[DoctorClinicalCase]:
        """
        Generate diagnostic_puzzle cases for the current week.
        Idempotent: skips if the existing count for this week already meets target.
        """
        week_label = _current_week_label()

        # PER SPECIALTY. Counting every puzzle for the week regardless of
        # specialty meant the first specialty to fill the week's quota blocked
        # every other one: a cardiology request returned created=0 because nine
        # GENERAL puzzles already existed. Same class of defect as the
        # generation job that never passed a specialty at all.
        existing_count = await db_in_thread_released(
            db,
            lambda: (
                db.query(DoctorClinicalCase)
                .filter(
                    DoctorClinicalCase.case_type == "diagnostic_puzzle",
                    DoctorClinicalCase.week_label == week_label,
                    DoctorClinicalCase.specialty == specialty,
                )
                .count()
            ),
        )
        if existing_count >= count:
            logger.info(
                f"[ClinicalCase] {existing_count} diagnostic_puzzle(s) already "
                f"exist for {week_label}, skipping."
            )
            return []

        self.last_run_problems = []
        to_generate = count - existing_count
        system_prompt = SYSTEM_PROMPT_DIAGNOSTIC_PUZZLE.format(
            specialty=specialty, EXAM_STYLE=exam_style_block()
        )
        created: List[DoctorClinicalCase] = []

        for i in range(to_generate):
            user_prompt = USER_PROMPT_DIAGNOSTIC_PUZZLE.format(
                specialty=specialty,
                week_label=week_label,
                current_date=datetime.now(timezone.utc).date().isoformat(),
                index=existing_count + i + 1,
            )

            try:
                response = await self.router.generate_subtask(
                    prompt=user_prompt,
                    max_tokens=CASE_ITEM_MAX_TOKENS,
                    system_instruction=system_prompt,
                )
                data = _parse_json_response(response.text, "diagnostic_puzzle")
                if not data:
                    # A silent `continue` here made an unparseable model reply
                    # indistinguishable from "already had enough": both showed
                    # created=0, errors=0 to the caller.
                    logger.warning(
                        "[ClinicalCase] unparseable diagnostic_puzzle reply "
                        "(specialty=%s, index=%s); head=%r",
                        specialty,
                        i + 1,
                        " ".join((response.text or "")[:120].split()),
                    )
                    raw = response.text or ""
                    # A reply that starts like JSON and does not close is
                    # truncated, not malformed. Naming which one tells you
                    # whether to raise the budget or fix the prompt.
                    truncated = raw.lstrip().startswith("{") and not raw.rstrip().endswith("}")
                    self.last_run_problems.append(
                        {
                            "index": i + 1,
                            "reason": "truncated_reply" if truncated else "unparseable_reply",
                            "chars": len(raw),
                            "head": " ".join(raw[:150].split()),
                            "tail": " ".join(raw[-80:].split()),
                        }
                    )
                    continue

                case = DoctorClinicalCase(
                    case_type="diagnostic_puzzle",
                    title=data.get("title", "Diagnostic Puzzle"),
                    # The requested vocabulary key, not the LLM's echo: an echoed
                    # "Pain medicine" never matched the stored key "pain_medicine".
                    specialty=canonical_content_specialty(specialty, data.get("specialty"))
                    or specialty,
                    difficulty=data.get("difficulty", "intermediate"),
                    content=data.get("content", {}),
                    week_label=week_label,
                    is_active=True,
                )
                _problems = _exam_item_problems(data)
                if _problems:
                    logger.warning(
                        "[ClinicalCase] item does not meet the exam format: %s",
                        "; ".join(_problems),
                    )
                await _attach_translations(case)
                await _save(db, case)
                created.append(case)
                logger.info(
                    f"[ClinicalCase] Created diagnostic_puzzle id={case.id} "
                    f"({i + 1}/{to_generate}, specialty={specialty})."
                )

            except Exception as exc:
                logger.exception(
                    "[ClinicalCase] generate_diagnostic_puzzles failed at index %s (specialty=%s)",
                    i + 1,
                    specialty,
                )
                self.last_run_problems.append(
                    {
                        "index": i + 1,
                        "reason": type(exc).__name__,
                        "detail": str(exc)[:300],
                    }
                )
                await db_in_thread(db.rollback)

        return created

    async def generate_dilemmas(
        self,
        db: Session,
        specialty: str,
        count: int = 2,
    ) -> List[DoctorClinicalCase]:
        """
        Generate dilemma cases for the current week.
        Idempotent: skips if the existing count for this week already meets target.
        """
        week_label = _current_week_label()

        existing_count = await db_in_thread_released(
            db,
            lambda: (
                db.query(DoctorClinicalCase)
                .filter(
                    DoctorClinicalCase.case_type == "dilemma",
                    DoctorClinicalCase.week_label == week_label,
                    DoctorClinicalCase.specialty == specialty,
                )
                .count()
            ),
        )
        if existing_count >= count:
            logger.info(
                f"[ClinicalCase] {existing_count} dilemma(s) already exist "
                f"for {week_label}, skipping."
            )
            return []

        to_generate = count - existing_count
        system_prompt = SYSTEM_PROMPT_DILEMMA.format(
            specialty=specialty, EXAM_STYLE=exam_style_block()
        )
        created: List[DoctorClinicalCase] = []

        for i in range(to_generate):
            user_prompt = USER_PROMPT_DILEMMA.format(
                specialty=specialty,
                week_label=week_label,
                current_date=datetime.now(timezone.utc).date().isoformat(),
                index=existing_count + i + 1,
            )

            try:
                response = await self.router.generate_subtask(
                    prompt=user_prompt,
                    max_tokens=CASE_ITEM_MAX_TOKENS,
                    system_instruction=system_prompt,
                )
                data = _parse_json_response(response.text, "dilemma")
                if not data:
                    continue

                case = DoctorClinicalCase(
                    case_type="dilemma",
                    title=data.get("title", "Clinical Dilemma"),
                    # The requested vocabulary key, not the LLM's echo: an echoed
                    # "Pain medicine" never matched the stored key "pain_medicine".
                    specialty=canonical_content_specialty(specialty, data.get("specialty"))
                    or specialty,
                    difficulty=data.get("difficulty", "intermediate"),
                    content=data.get("content", {}),
                    week_label=week_label,
                    is_active=True,
                )
                _problems = _exam_item_problems(data)
                if _problems:
                    logger.warning(
                        "[ClinicalCase] item does not meet the exam format: %s",
                        "; ".join(_problems),
                    )
                await _attach_translations(case)
                await _save(db, case)
                created.append(case)
                logger.info(
                    f"[ClinicalCase] Created dilemma id={case.id} "
                    f"({i + 1}/{to_generate}, specialty={specialty})."
                )

            except Exception as exc:
                logger.error(
                    f"[ClinicalCase] generate_dilemmas failed at index "
                    f"{i + 1} (specialty={specialty}): {exc}"
                )
                await db_in_thread(db.rollback)

        return created
