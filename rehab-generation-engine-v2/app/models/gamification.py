"""
Gamification Model
==================
Points, badges, streaks to increase patient engagement.
Created: v0.5.3
"""

from sqlalchemy import Column, Integer, String, DateTime, ForeignKey, Boolean
from sqlalchemy.sql import func
from app.db.database import Base


class PatientPoints(Base):
    """Track patient points and levels."""

    __tablename__ = "patient_points"

    id = Column(Integer, primary_key=True, index=True)
    patient_id = Column(Integer, ForeignKey("patients.id", ondelete="CASCADE"), nullable=False, unique=True, index=True)
    # Tenancy denormalization (migration v947_tenancy_denorm_batch3): clinic_id
    # for direct clinic-scoped filtering. nullable=True to match the migration
    # (NOT NULL deferred until backfill). Added so the ORM model the test harness
    # builds via create_all matches the real (migration-built) schema.
    clinic_id = Column(
        Integer, ForeignKey("clinics.id", ondelete="CASCADE"), nullable=True, index=True
    )

    # Points
    total_points = Column(Integer, default=0)
    weekly_points = Column(Integer, default=0)
    monthly_points = Column(Integer, default=0)

    # Streaks
    current_streak = Column(Integer, default=0)  # consecutive days
    longest_streak = Column(Integer, default=0)
    last_activity_date = Column(DateTime(timezone=True), nullable=True)

    # Level
    level = Column(Integer, default=1)
    level_name = Column(String(50), default="Beginner")
    points_to_next_level = Column(Integer, default=100)

    updated_at = Column(DateTime(timezone=True), server_default=func.now(), onupdate=func.now())


class PointTransaction(Base):
    """Log of all point transactions."""

    __tablename__ = "point_transactions"

    id = Column(Integer, primary_key=True, index=True)
    patient_id = Column(Integer, ForeignKey("patients.id", ondelete="CASCADE"), nullable=False, index=True)

    points = Column(Integer, nullable=False)  # positive or negative
    reason = Column(String(100), nullable=False)
    description = Column(String(255), nullable=True)

    created_at = Column(DateTime(timezone=True), server_default=func.now())


class Badge(Base):
    """Available badges/achievements."""

    __tablename__ = "badges"

    id = Column(Integer, primary_key=True, index=True)
    code = Column(String(50), unique=True, nullable=False)
    name = Column(String(100), nullable=False)
    description = Column(String(255), nullable=True)
    icon = Column(String(100), nullable=True)  # emoji or icon name

    # Requirements
    requirement_type = Column(String(50), nullable=False)  # streak, completion, points, milestone
    requirement_value = Column(Integer, nullable=False)

    # Points awarded
    points_reward = Column(Integer, default=0)

    is_active = Column(Boolean, default=True)


class PatientBadge(Base):
    """Badges earned by patients."""

    __tablename__ = "patient_badges"

    id = Column(Integer, primary_key=True, index=True)
    patient_id = Column(Integer, ForeignKey("patients.id", ondelete="CASCADE"), nullable=False, index=True)
    badge_id = Column(Integer, ForeignKey("badges.id", ondelete="CASCADE"), nullable=False, index=True)

    earned_at = Column(DateTime(timezone=True), server_default=func.now())
    notified = Column(Boolean, default=False)


# Point values for different actions
POINT_VALUES = {
    "exercise_completed": 10,
    "all_daily_exercises": 25,
    "video_watched": 5,
    "checkin_submitted": 15,
    "streak_7_days": 100,
    "streak_30_days": 500,
    "phase_completed": 200,
    "plan_completed": 1000,
    "pain_improved": 50,
    "first_exercise": 50,
}

# Level thresholds
LEVELS = [
    {"level": 1, "name": "Beginner", "min_points": 0},
    {"level": 2, "name": "Getting Started", "min_points": 100},
    {"level": 3, "name": "On Track", "min_points": 300},
    {"level": 4, "name": "Committed", "min_points": 600},
    {"level": 5, "name": "Dedicated", "min_points": 1000},
    {"level": 6, "name": "Champion", "min_points": 2000},
    {"level": 7, "name": "Warrior", "min_points": 3500},
    {"level": 8, "name": "Legend", "min_points": 5000},
    {"level": 9, "name": "Master", "min_points": 7500},
    {"level": 10, "name": "Rehab Hero", "min_points": 10000},
]

# Badge definitions
DEFAULT_BADGES = [
    {
        "code": "first_step",
        "name": "First Step",
        "description": "Completed your first exercise",
        "icon": "🎯",
        "requirement_type": "completion",
        "requirement_value": 1,
        "points_reward": 50,
    },
    {
        "code": "week_warrior",
        "name": "Week Warrior",
        "description": "7-day exercise streak",
        "icon": "🔥",
        "requirement_type": "streak",
        "requirement_value": 7,
        "points_reward": 100,
    },
    {
        "code": "month_master",
        "name": "Month Master",
        "description": "30-day exercise streak",
        "icon": "⭐",
        "requirement_type": "streak",
        "requirement_value": 30,
        "points_reward": 500,
    },
    {
        "code": "century",
        "name": "Century Club",
        "description": "Completed 100 exercises",
        "icon": "💯",
        "requirement_type": "completion",
        "requirement_value": 100,
        "points_reward": 200,
    },
    {
        "code": "pain_fighter",
        "name": "Pain Fighter",
        "description": "Pain reduced by 50%",
        "icon": "💪",
        "requirement_type": "milestone",
        "requirement_value": 50,
        "points_reward": 300,
    },
    {
        "code": "video_learner",
        "name": "Video Learner",
        "description": "Watched 50 exercise videos",
        "icon": "🎬",
        "requirement_type": "videos",
        "requirement_value": 50,
        "points_reward": 100,
    },
    {
        "code": "phase_complete",
        "name": "Phase Champion",
        "description": "Completed a rehab phase",
        "icon": "🏆",
        "requirement_type": "phase",
        "requirement_value": 1,
        "points_reward": 200,
    },
    {
        "code": "fully_recovered",
        "name": "Fully Recovered",
        "description": "Completed entire rehab plan",
        "icon": "🌟",
        "requirement_type": "plan",
        "requirement_value": 1,
        "points_reward": 1000,
    },
]
