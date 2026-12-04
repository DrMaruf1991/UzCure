"""
Gamification Service - Points, Streaks, Badges
"""

from datetime import datetime, timedelta, timezone
from sqlalchemy.orm import Session

from app.models.gamification import (
    PatientPoints,
    PointTransaction,
    Badge,
    PatientBadge,
    POINT_VALUES,
    LEVELS,
)


class GamificationService:
    def __init__(self, db: Session):
        self.db = db

    def get_or_create_points(self, patient_id: int) -> PatientPoints:
        points = self.db.query(PatientPoints).filter(PatientPoints.patient_id == patient_id).first()
        if not points:
            points = PatientPoints(patient_id=patient_id)
            self.db.add(points)
            self.db.commit()
            self.db.refresh(points)
        return points

    def award_points(self, patient_id: int, reason: str, description: str = None) -> dict:
        points_value = POINT_VALUES.get(reason, 10)
        patient_points = self.get_or_create_points(patient_id)

        transaction = PointTransaction(
            patient_id=patient_id, points=points_value, reason=reason, description=description
        )
        self.db.add(transaction)

        patient_points.total_points += points_value
        patient_points.weekly_points += points_value
        patient_points.last_activity_date = datetime.now(timezone.utc)

        self._check_level_up(patient_points)
        self.db.commit()

        return {
            "points_awarded": points_value,
            "total_points": patient_points.total_points,
            "level": patient_points.level,
        }

    def update_streak(self, patient_id: int) -> dict:
        patient_points = self.get_or_create_points(patient_id)
        today = datetime.now(timezone.utc).date()

        if patient_points.last_activity_date:
            last_date = patient_points.last_activity_date.date()
            if last_date == today:
                return {"streak": patient_points.current_streak}
            elif last_date == today - timedelta(days=1):
                patient_points.current_streak += 1
            else:
                patient_points.current_streak = 1
        else:
            patient_points.current_streak = 1

        if patient_points.current_streak > patient_points.longest_streak:
            patient_points.longest_streak = patient_points.current_streak

        patient_points.last_activity_date = datetime.now(timezone.utc)
        self.db.commit()

        self._check_streak_badges(patient_id, patient_points.current_streak)

        return {"streak": patient_points.current_streak, "longest": patient_points.longest_streak}

    def _check_level_up(self, patient_points: PatientPoints):
        for level_info in reversed(LEVELS):
            if patient_points.total_points >= level_info["min_points"]:
                if patient_points.level < level_info["level"]:
                    patient_points.level = level_info["level"]
                    patient_points.level_name = level_info["name"]
                break

    def _check_streak_badges(self, patient_id: int, streak: int):
        badge_thresholds = [(7, "week_warrior"), (30, "month_master")]
        for threshold, badge_code in badge_thresholds:
            if streak >= threshold:
                self._award_badge(patient_id, badge_code)

    def _award_badge(self, patient_id: int, badge_code: str) -> bool:
        badge = self.db.query(Badge).filter(Badge.code == badge_code).first()
        if not badge:
            return False

        existing = (
            self.db.query(PatientBadge)
            .filter(PatientBadge.patient_id == patient_id, PatientBadge.badge_id == badge.id)
            .first()
        )

        if existing:
            return False

        patient_badge = PatientBadge(patient_id=patient_id, badge_id=badge.id)
        self.db.add(patient_badge)

        if badge.points_reward > 0:
            self.award_points(patient_id, "badge_earned", f"Earned badge: {badge.name}")

        self.db.commit()
        return True

    def get_patient_stats(self, patient_id: int) -> dict:
        points = self.get_or_create_points(patient_id)
        badges = self.db.query(PatientBadge).filter(PatientBadge.patient_id == patient_id).count()

        return {
            "total_points": points.total_points,
            "level": points.level,
            "level_name": points.level_name,
            "current_streak": points.current_streak,
            "longest_streak": points.longest_streak,
            "badges_earned": badges,
        }
