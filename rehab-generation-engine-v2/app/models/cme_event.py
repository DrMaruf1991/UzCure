from sqlalchemy import Column, ForeignKey, Integer, String, Text, Boolean, DateTime, Date, JSON, func, Numeric
from app.db.database import Base


class CMEEvent(Base):
    __tablename__ = "cme_events"
    id = Column(Integer, primary_key=True, index=True)
    name = Column(String(300), nullable=False)
    organizer = Column(String(200), nullable=True)
    event_type = Column(
        String(30), nullable=False, index=True
    )  # "conference" | "webinar" | "workshop" | "fellowship" | "grant"
    start_date = Column(Date, nullable=True)
    end_date = Column(Date, nullable=True)
    location_city = Column(String(100), nullable=True)
    location_country = Column(String(100), nullable=True)
    is_virtual = Column(Boolean, default=False)
    cpd_credits = Column(Numeric(5, 2), nullable=True)
    registration_url = Column(String(500), nullable=True)
    abstract_deadline = Column(Date, nullable=True)
    registration_deadline = Column(Date, nullable=True)
    funding_amount = Column(String(100), nullable=True)  # for fellowships/grants
    eligibility_notes = Column(Text, nullable=True)
    description = Column(Text, nullable=True)
    name_ru = Column(String(300), nullable=True)
    name_uz = Column(String(300), nullable=True)
    description_ru = Column(Text(), nullable=True)
    description_uz = Column(Text(), nullable=True)
    specialties = Column(JSON, nullable=True)  # list of specialty strings
    status = Column(String(20), default="upcoming")  # "upcoming" | "open" | "past" | "cancelled"
    is_active = Column(Boolean, default=True)
    # v1056. NULL means the ingestion cron created it; a value means a doctor
    # typed it. Nullable because every pre-existing row genuinely has no human
    # author, and backfilling one would be a lie.
    created_by_user_id = Column(
        Integer, ForeignKey("users.id", ondelete="SET NULL"), nullable=True, index=True
    )
    created_at = Column(DateTime(timezone=True), server_default=func.now())
