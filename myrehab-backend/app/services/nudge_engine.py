"""
Nudge Engine - Smart patient engagement nudges.
Generates non-clinical engagement nudges from task completion and gamification data.
"""

from datetime import datetime, timezone, timedelta
from typing import List, Dict, Optional
from sqlalchemy.orm import Session
from app.models.daily_task import DailyTask
from app.models.gamification import PatientPoints
import logging

logger = logging.getLogger(__name__)


class NudgeType:
    STREAK = "streak"
    MISSED = "missed_session"
    MILESTONE = "milestone"
    EDUCATION = "education"
    ENCOURAGEMENT = "encouragement"
    PAIN_CHECK = "pain_check"
    PHASE_PROGRESS = "phase_progress"


class NudgeEngine:
    """Patient engagement nudges that do not make clinical decisions."""

    @staticmethod
    def generate_nudges(
        patient_id: int,
        db: Session,
        language: str = "en",
        max_nudges: int = 3,
    ) -> List[Dict]:
        """Generate prioritized nudges for a patient."""
        nudges = []
        now = datetime.now(timezone.utc)
        today = now.date()

        # 1. Check streak
        streak_nudge = NudgeEngine._check_streak(patient_id, db, today, language)
        if streak_nudge:
            nudges.append(streak_nudge)

        # 2. Check missed sessions
        missed_nudge = NudgeEngine._check_missed(patient_id, db, today, language)
        if missed_nudge:
            nudges.append(missed_nudge)

        # 3. Milestone proximity
        milestone_nudge = NudgeEngine._check_milestone(patient_id, db, language)
        if milestone_nudge:
            nudges.append(milestone_nudge)

        # Sort by priority and limit
        nudges.sort(key=lambda n: n.get("priority", 99))
        return nudges[:max_nudges]

    @staticmethod
    def _check_streak(patient_id: int, db: Session, today, language: str) -> Optional[Dict]:
        """Encourage streak maintenance."""
        completed_days = 0
        for days_back in range(1, 8):
            check_date = today - timedelta(days=days_back)
            tasks = (
                db.query(DailyTask)
                .filter(
                    DailyTask.patient_id == patient_id,
                    DailyTask.scheduled_date == check_date,
                )
                .all()
            )
            if tasks and all(t.is_completed for t in tasks):
                completed_days += 1
            else:
                break

        if completed_days >= 7:
            return {
                "type": NudgeType.STREAK,
                "priority": 1,
                "title": {
                    "en": "Amazing streak!",
                    "ru": "Потрясающая серия!",
                    "uz": "Ajoyib natija!",
                }.get(language, "Amazing streak!"),
                "message": {
                    "en": f"You've completed {completed_days} days in a row! Keep it up!",
                    "ru": f"Вы занимаетесь {completed_days} дней подряд! Так держать!",
                    "uz": f"Siz {completed_days} kun ketma-ket mashq qildingiz! Davom eting!",
                }.get(language, f"You've completed {completed_days} days in a row!"),
                "icon": "local_fire_department",
                "color": "#FF6B00",
            }
        elif completed_days >= 3:
            return {
                "type": NudgeType.STREAK,
                "priority": 2,
                "title": {
                    "en": "Great progress!",
                    "ru": "Отличный прогресс!",
                    "uz": "Ajoyib natija!",
                }.get(language, "Great progress!"),
                "message": {
                    "en": f"{completed_days}-day streak! You're building a healthy habit.",
                    "ru": f"Серия {completed_days} дней! Вы формируете здоровую привычку.",
                    "uz": f"{completed_days} kunlik natija! Sog'lom odat shakllanmoqda.",
                }.get(language, f"{completed_days}-day streak!"),
                "icon": "trending_up",
                "color": "#4CAF50",
            }
        return None

    @staticmethod
    def _check_missed(patient_id: int, db: Session, today, language: str) -> Optional[Dict]:
        """Gentle reminder for missed sessions."""
        yesterday = today - timedelta(days=1)
        tasks = (
            db.query(DailyTask)
            .filter(
                DailyTask.patient_id == patient_id,
                DailyTask.scheduled_date == yesterday,
                DailyTask.is_completed == False,
            )
            .all()
        )
        if len(tasks) >= 2:
            return {
                "type": NudgeType.MISSED,
                "priority": 3,
                "title": {
                    "en": "Let's get back on track",
                    "ru": "Давайте вернёмся к плану",
                    "uz": "Rejaga qaytaylik",
                }.get(language, "Let's get back on track"),
                "message": {
                    "en": "You missed some exercises yesterday. Even a short session helps recovery!",
                    "ru": "Вы пропустили несколько упражнений вчера. Даже короткая тренировка помогает восстановлению!",
                    "uz": "Kecha bir necha mashqni o'tkazib yubordingiz. Qisqa mashg'ulot ham tiklanishga yordam beradi!",
                }.get(language, "You missed some exercises yesterday."),
                "icon": "refresh",
                "color": "#FF9800",
            }
        return None

    @staticmethod
    def _check_milestone(patient_id: int, db: Session, language: str) -> Optional[Dict]:
        """Check proximity to gamification milestones."""
        points = db.query(PatientPoints).filter(PatientPoints.patient_id == patient_id).first()
        if not points:
            return None
        total = points.total_points or 0
        milestones = [50, 100, 250, 500, 1000]
        for m in milestones:
            if total < m and (m - total) <= 20:
                return {
                    "type": NudgeType.MILESTONE,
                    "priority": 2,
                    "title": {
                        "en": f"Almost at {m} points!",
                        "ru": f"Почти {m} очков!",
                        "uz": f"Deyarli {m} ball!",
                    }.get(language, f"Almost at {m} points!"),
                    "message": {
                        "en": f"You need just {m - total} more points. Complete today's exercises!",
                        "ru": f"Осталось всего {m - total} очков. Выполните сегодняшние упражнения!",
                        "uz": f"Atigi {m - total} ball kerak. Bugungi mashqlarni bajaring!",
                    }.get(language, f"Just {m - total} more points to go!"),
                    "icon": "emoji_events",
                    "color": "#9C27B0",
                }
        return None
