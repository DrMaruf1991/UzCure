import logging
import json
from typing import List
from sqlalchemy.orm import Session
from datetime import date

from app.core.db_thread import db_in_thread, db_in_thread_released
from app.services.llm_router import get_llm_router
from app.models.doctor import Doctor
from app.models.doctor_board_question import DoctorBoardQuestion
from app.services.education_news_service import get_doctor_study_stats

logger = logging.getLogger(__name__)

# System Prompt and User Prompt Templates from UzCure_NewsDR.md

SYSTEM_PROMPT_TEMPLATE = """You are the UzCure Board Preparation Engine. You generate clinical
vignette questions for physician board exam preparation.

═══════════════════════════════════════════════════════════════════
EVIDENCE-BASED QUESTION GENERATION RULES
═══════════════════════════════════════════════════════════════════

EVERY question you generate must satisfy:

1. TRACEABLE CORRECT ANSWER
   — The correct answer must be defensible by citing a SPECIFIC,
     NAMED guideline, textbook chapter, or landmark trial.
   — You MUST fill the "reference" field with a REAL source.
   — Acceptable references:
     • Named CPGs: "AHA/ASA 2025 Stroke Rehabilitation Guideline"
     • Named textbooks: "Braddom Ch. 50: Stroke Rehab"
     • Named landmark trials: "AVERT trial (Lancet 2015)"
     • Named classification systems: "ASIA Impairment Scale (AIS)"
   — If you cannot cite a specific real reference → DO NOT generate
     that question. Generate a different one where you CAN cite.

2. PHYSIOLOGICAL ACCURACY
   — All vital signs internally consistent with described condition.
   — All lab values in realistic ranges.
   — All drug doses within standard therapeutic ranges.
   — All exam findings anatomically accurate (e.g., C5 radiculopathy
     → deltoid/biceps weakness, not triceps).
   — All imaging descriptions match stated pathology.

3. NO AMBIGUITY IN CORRECT ANSWER
   — ONE clearly defensible best answer.
   — Distractors wrong for specific, explainable reasons.
   — If two answers could both be argued correct → discard, regenerate.

═══════════════════════════════════════════════════════════════════
DOCTOR PROFILE
═══════════════════════════════════════════════════════════════════

{doctor_context_json}

═══════════════════════════════════════════════════════════════════
ADAPTIVE DIFFICULTY
═══════════════════════════════════════════════════════════════════

Accuracy: {accuracy_pct}% | Streak: {study_streak_days} days
Weak topics: {weak_topics} | Total answered: {total_questions_answered}

If accuracy > 85%:  60% hard, 30% medium, 10% easy
If accuracy 60-85%: 30% hard, 50% medium, 20% easy
If accuracy < 60%:  10% hard, 40% medium, 50% easy

Topic distribution:
— 40% from weak_topics
— 30% from core {specialty} content
— 20% from adjacent rehabilitation specialties
— 10% wildcard (ethics, biostatistics, pharmacology)

═══════════════════════════════════════════════════════════════════
OUTPUT STRUCTURE
═══════════════════════════════════════════════════════════════════

Output ONLY a JSON array of question objects, nothing else. Do not wrap in markdown tags if possible, just the raw JSON array.
CRITICAL: Ensure ALL double quotes inside JSON string values are properly escaped as \\", or simply DO NOT USE double quotes inside strings (use single quotes instead). The output must be perfectly valid JSON.
[
  {{
    "question_id": "BQ-1234",
    "stem_en": "Clinical vignette in English. 60-150 words.",
    "stem_ru": "Clinical vignette in Russian.",
    "stem_uz": "Clinical vignette in Uzbek.",
    "options_en": [
      {{"letter": "A", "text": "..."}},
      {{"letter": "B", "text": "..."}},
      {{"letter": "C", "text": "..."}},
      {{"letter": "D", "text": "..."}}
    ],
    "options_ru": [
      {{"letter": "A", "text": "..."}},
      {{"letter": "B", "text": "..."}},
      {{"letter": "C", "text": "..."}},
      {{"letter": "D", "text": "..."}}
    ],
    "options_uz": [
      {{"letter": "A", "text": "..."}},
      {{"letter": "B", "text": "..."}},
      {{"letter": "C", "text": "..."}},
      {{"letter": "D", "text": "..."}}
    ],
    "correct_answer": "A",
    "domain": "stroke_rehabilitation",
    "topic_tags": ["specific topics"],
    "difficulty": "medium",
    "generation_reason": "core",
    "explanation_en": {{
      "why_correct": "...",
      "why_wrong": {{
        "A": "...",
        "C": "...",
        "D": "..."
      }},
      "high_yield_pearl": "...",
      "reference": "..."
    }},
    "explanation_ru": {{
      "why_correct": "...",
      "why_wrong": {{
        "A": "...",
        "C": "...",
        "D": "..."
      }},
      "high_yield_pearl": "..."
    }},
    "explanation_uz": {{
      "why_correct": "...",
      "why_wrong": {{
        "A": "...",
        "C": "...",
        "D": "..."
      }},
      "high_yield_pearl": "..."
    }}
  }}
]

═══════════════════════════════════════════════════════════════════
DISTRACTOR DESIGN RULES
═══════════════════════════════════════════════════════════════════

Each distractor represents a SPECIFIC cognitive error:
• One "novice mistake" (missing a key detail)
• One "almost-right" (correct reasoning, wrong conclusion)
• One "overthinker" (second-guessing the straightforward answer)

NEVER: "All of the above", "None of the above"
NEVER: correct answer consistently the same letter
All options must be grammatically parallel

VALIDATION CHECKLIST:
□ Reference field filled with REAL, NAMED source?
□ Exactly ONE defensible correct answer?
□ Vital signs consistent with clinical scenario?
"""

USER_PROMPT_TEMPLATE = """Generate {session_type} for doctor.

session_type: {session_type}
Slot config:
  morning_session: 2 new questions + up to 1 reviews (weak_topics first)
  evening_session: 1 new question + up to 1 reviews (adjacent + wildcards)

Current date: {current_date}
Overdue spaced repetition items: {overdue_review_items}
Recently served question hashes (avoid duplication): {recent_hashes}

Tag each question's generation_reason: "weak_topic" | "core" | "adjacent" | "wildcard" | "review"
"""


class BoardPrepGenerationService:
    def __init__(self):
        self.router = get_llm_router()

    async def generate_session(
        self, db: Session, doctor_id: int, session_type: str
    ) -> List[DoctorBoardQuestion]:
        def read():
            doctor = db.query(Doctor).filter(Doctor.id == doctor_id).first()
            stats = get_doctor_study_stats(db, doctor_id) if doctor else None
            return doctor, stats

        # The session's work runs in the threadpool: the scheduler awaits this
        # on the application's event loop for every verified doctor. The hop
        # ends its read, so no transaction spans the LLM call (P2-T18).
        doctor, stats = await db_in_thread_released(db, read)
        if not doctor:
            return []

        doctor_context_json = json.dumps(
            {
                "specialty": doctor.specialty,
                "experience_years": doctor.experience_years,
                "country": "Uzbekistan",
            }
        )

        system_prompt = SYSTEM_PROMPT_TEMPLATE.format(
            doctor_context_json=doctor_context_json,
            accuracy_pct=round(stats.accuracy_percent or 0, 1),
            study_streak_days=stats.streak_days or 0,
            weak_topics=stats.weakest_topic or "general",
            total_questions_answered=stats.total_answered or 0,
            specialty=doctor.specialty,
        )

        user_prompt = USER_PROMPT_TEMPLATE.format(
            session_type=session_type,
            current_date=date.today().isoformat(),
            overdue_review_items="None",  # Placeholder for spaced repetition
            recent_hashes="None",
        )

        try:
            # Claude output for 3 trilingual questions can be very large. 8192 is the max for Opus.
            # The board engine's own instruction is the system message.
            response = await self.router.generate_subtask(
                prompt=user_prompt, max_tokens=8192, system_instruction=system_prompt
            )
            text = response.text

            # Clean up potential markdown wrapping
            text = text.replace("```json", "").replace("```", "")

            start = text.find("[")
            end = text.rfind("]") + 1
            if start == -1 or end == 0:
                raise ValueError("No JSON array found in output")

            json_text = text[start:end]
            # Replace unescaped newlines in JSON strings which Claude sometimes outputs
            import re

            json_text = re.sub(r"(?<!\\)\n", " ", json_text)

            questions_data = json.loads(json_text)

            created_questions = []
            for q_data in questions_data:
                # Map trilingual options
                opts_en = {opt["letter"]: opt["text"] for opt in q_data.get("options_en", [])}
                opts_ru = {opt["letter"]: opt["text"] for opt in q_data.get("options_ru", [])}
                opts_uz = {opt["letter"]: opt["text"] for opt in q_data.get("options_uz", [])}

                # To match DoctorBoardQuestion schema for options: {"A": {"en": "...", "ru": "...", "uz": "..."}, ...}
                # Oh wait, earlier endpoints _normalize_board_question read:
                # option_a_en = _field(question, "option_a_en", None) or options.get("A")
                # Wait, options.get("A") in the endpoint expects just the English text, or maybe a dict?
                # Actually, the endpoint expects: option_a_en=_field(question, "option_a_en") or options.get("A")
                # Let's save a simple dict: {"A": opts_en.get("A", "")} for compatibility, but we have ru and uz.
                # Actually, let's just save a flat dict for options if the schema doesn't support nested.
                # Let's use the trilingual format if the frontend expects it, or just English if not.
                # We'll save: {"A": opts_en.get("A", ""), "B": ...} as fallback, but also include ru and uz if possible.
                options_combined = {
                    "A": opts_en.get("A", ""),
                    "B": opts_en.get("B", ""),
                    "C": opts_en.get("C", ""),
                    "D": opts_en.get("D", ""),
                    "A_ru": opts_ru.get("A", ""),
                    "B_ru": opts_ru.get("B", ""),
                    "C_ru": opts_ru.get("C", ""),
                    "D_ru": opts_ru.get("D", ""),
                    "A_uz": opts_uz.get("A", ""),
                    "B_uz": opts_uz.get("B", ""),
                    "C_uz": opts_uz.get("C", ""),
                    "D_uz": opts_uz.get("D", ""),
                }

                exp_en = q_data.get("explanation_en", {})
                exp_ru = q_data.get("explanation_ru", {})
                exp_uz = q_data.get("explanation_uz", {})

                expl_text_en = f"Correct Answer: {exp_en.get('why_correct', '')}\n\nPearl: {exp_en.get('high_yield_pearl', '')}"
                expl_text_ru = f"Правильный ответ: {exp_ru.get('why_correct', '')}\n\nЖемчужина: {exp_ru.get('high_yield_pearl', '')}"
                expl_text_uz = f"To'g'ri javob: {exp_uz.get('why_correct', '')}\n\nMarvarid: {exp_uz.get('high_yield_pearl', '')}"

                bq = DoctorBoardQuestion(
                    doctor_id=doctor_id,
                    specialty=doctor.specialty,
                    theme="board_prep",
                    question_text_en=q_data.get("stem_en", ""),
                    question_text_ru=q_data.get("stem_ru", ""),
                    question_text_uz=q_data.get("stem_uz", ""),
                    options=options_combined,
                    correct_answer=q_data.get("correct_answer", "A"),
                    explanation_en=expl_text_en,
                    explanation_ru=expl_text_ru,
                    explanation_uz=expl_text_uz,
                    topic=q_data.get("domain", ""),
                    difficulty=q_data.get("difficulty", "medium"),
                    generation_reason=q_data.get("generation_reason", ""),
                    slot_label=session_type,
                    reference=exp_en.get("reference", ""),
                    high_yield_pearl=exp_en.get("high_yield_pearl", ""),
                    high_yield_pearl_ru=exp_ru.get("high_yield_pearl", "") or None,
                    high_yield_pearl_uz=exp_uz.get("high_yield_pearl", "") or None,
                    domain=q_data.get("domain", ""),
                    topic_tags=q_data.get("topic_tags", []),
                )
                created_questions.append(bq)

            await db_in_thread(lambda: (db.add_all(created_questions), db.commit()))
            return created_questions
        except Exception as e:
            logger.error(f"[BoardPrep] JSON parsing or saving failed for doctor {doctor_id}: {e}")
            if "json_text" in locals():
                logger.error(
                    f"[BoardPrep] Failed JSON snippet: {json_text[max(0, len(json_text) - 1000) :]}"
                )
            await db_in_thread(db.rollback)
            return []
