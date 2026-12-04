"""create_education_news_tables

Revision ID: e1a2b3c4d5f6
Revises: c7d4e1b9a201
Create Date: 2026-04-16 16:05:00.000000

"""
from typing import Sequence, Union

from alembic import op


# revision identifiers, used by Alembic.
revision: str = "e1a2b3c4d5f6"
down_revision: Union[str, Sequence[str], None] = "c7d4e1b9a201"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.execute(
        """
        CREATE TABLE IF NOT EXISTS doctor_journal_feeds (
            id SERIAL PRIMARY KEY,
            doctor_id INTEGER NOT NULL REFERENCES doctors(id) ON DELETE CASCADE,
            specialty VARCHAR(100),
            source_pmid VARCHAR(50),
            source_doi VARCHAR(200),
            title TEXT NOT NULL,
            authors_short VARCHAR(200),
            journal_name VARCHAR(200),
            pub_date VARCHAR(50),
            summary_html_en TEXT,
            summary_html_ru TEXT,
            summary_html_uz TEXT,
            clinical_bottom_line_en TEXT,
            clinical_bottom_line_ru TEXT,
            clinical_bottom_line_uz TEXT,
            evidence_level VARCHAR(50),
            study_design VARCHAR(100),
            sample_size INTEGER,
            blinding_status VARCHAR(50),
            rob_proxy VARCHAR(50),
            retraction_status VARCHAR(50) DEFAULT 'CLEAR',
            is_read BOOLEAN DEFAULT FALSE,
            read_at TIMESTAMP WITH TIME ZONE,
            is_saved BOOLEAN DEFAULT FALSE,
            created_at TIMESTAMP WITH TIME ZONE DEFAULT now()
        )
        """
    )
    op.execute("CREATE INDEX IF NOT EXISTS ix_doctor_journal_feeds_doctor_id ON doctor_journal_feeds (doctor_id)")
    op.execute("CREATE INDEX IF NOT EXISTS ix_doctor_journal_feeds_created_at ON doctor_journal_feeds (created_at)")

    op.execute(
        """
        CREATE TABLE IF NOT EXISTS doctor_board_questions (
            id SERIAL PRIMARY KEY,
            doctor_id INTEGER NOT NULL REFERENCES doctors(id) ON DELETE CASCADE,
            specialty VARCHAR(100),
            theme VARCHAR(50) DEFAULT 'board_prep',
            question_text_en TEXT,
            question_text_ru TEXT,
            question_text_uz TEXT,
            options JSONB NOT NULL DEFAULT '{}'::jsonb,
            correct_answer VARCHAR(10) NOT NULL,
            explanation_en TEXT,
            explanation_ru TEXT,
            explanation_uz TEXT,
            topic VARCHAR(100),
            difficulty VARCHAR(50) DEFAULT 'medium',
            is_answered BOOLEAN DEFAULT FALSE,
            answered_correctly BOOLEAN,
            selected_option VARCHAR(10),
            answered_at TIMESTAMP WITH TIME ZONE,
            created_at TIMESTAMP WITH TIME ZONE DEFAULT now()
        )
        """
    )
    op.execute("CREATE INDEX IF NOT EXISTS ix_doctor_board_questions_doctor_id ON doctor_board_questions (doctor_id)")

    op.execute(
        """
        CREATE TABLE IF NOT EXISTS patient_education_cards (
            id SERIAL PRIMARY KEY,
            patient_id INTEGER NOT NULL REFERENCES patients(id) ON DELETE CASCADE,
            applicable_condition VARCHAR(100),
            applicable_medication VARCHAR(100),
            theme_type VARCHAR(50) NOT NULL,
            title_en VARCHAR(200),
            title_ru VARCHAR(200),
            title_uz VARCHAR(200),
            content_en TEXT,
            content_ru TEXT,
            content_uz TEXT,
            reading_level VARCHAR(50),
            is_read BOOLEAN DEFAULT FALSE,
            read_at TIMESTAMP WITH TIME ZONE,
            reaction VARCHAR(20),
            delivered_at TIMESTAMP WITH TIME ZONE DEFAULT now()
        )
        """
    )
    op.execute("CREATE INDEX IF NOT EXISTS ix_patient_education_cards_patient_id ON patient_education_cards (patient_id)")
    op.execute("CREATE INDEX IF NOT EXISTS ix_patient_education_cards_read_at ON patient_education_cards (read_at)")

    op.execute(
        """
        CREATE TABLE IF NOT EXISTS patient_learning_stats (
            id SERIAL PRIMARY KEY,
            patient_id INTEGER NOT NULL UNIQUE REFERENCES patients(id) ON DELETE CASCADE,
            learning_streak_days INTEGER DEFAULT 0,
            articles_read_this_month INTEGER DEFAULT 0,
            total_articles_read INTEGER DEFAULT 0,
            interested_topics JSONB,
            last_read_date TIMESTAMP WITH TIME ZONE,
            created_at TIMESTAMP WITH TIME ZONE DEFAULT now(),
            updated_at TIMESTAMP WITH TIME ZONE DEFAULT now()
        )
        """
    )
    op.execute("CREATE INDEX IF NOT EXISTS ix_patient_learning_stats_patient_id ON patient_learning_stats (patient_id)")


def downgrade() -> None:
    op.execute("DROP TABLE IF EXISTS patient_learning_stats")
    op.execute("DROP TABLE IF EXISTS patient_education_cards")
    op.execute("DROP TABLE IF EXISTS doctor_board_questions")
    op.execute("DROP TABLE IF EXISTS doctor_journal_feeds")

