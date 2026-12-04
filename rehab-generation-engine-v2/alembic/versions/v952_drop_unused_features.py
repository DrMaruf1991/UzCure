"""v952: drop unused feature tables (MDT, teleconsult, pilot, empty drug refs).

Confirmed unused / dead in `docs/db_architecture_review.md`. Dropping
recovers schema clarity and removes maintenance load.

Categories:
  Empty drug reference tables (no rows ever in dev):
    drug_therapeutic_ranges, drug_washout_periods,
    food_drug_interactions, pharmacogenomic_rules

  MDT (multi-disciplinary team chat) — feature was scaffolded but never shipped:
    mdt_chat_message_reads, mdt_chat_messages, mdt_notes,
    mdt_meetings, mdt_members, mdt_teams

  Teleconsult — scaffolded, never shipped:
    teleconsult_reminders, teleconsult_sessions, teleconsult_availability

  Pilot studies — research scaffold:
    pilot_study_participants, pilot_studies

Drop order matters: child tables before parents (FK).

Revision ID: v952_drop_unused_features
Revises: v951_encrypt_clinical_phi
Create Date: 2026-05-05
"""
import sqlalchemy as sa
from alembic import op


revision = "v952_drop_unused_features"
down_revision = "v951_encrypt_clinical_phi"
branch_labels = None
depends_on = None


# Drop order: child first, parent last.
_DROP_ORDER = (
    # MDT chat children
    "mdt_chat_message_reads",
    "mdt_chat_messages",
    "mdt_notes",
    # MDT membership
    "mdt_members",
    "mdt_meetings",
    "mdt_teams",
    # Teleconsult
    "teleconsult_reminders",
    "teleconsult_sessions",
    "teleconsult_availability",
    # Pilot studies
    "pilot_study_participants",
    "pilot_studies",
    # Empty drug reference tables
    "drug_therapeutic_ranges",
    "drug_washout_periods",
    "food_drug_interactions",
    "pharmacogenomic_rules",
)


def upgrade() -> None:
    bind = op.get_bind()
    inspector = sa.inspect(bind)
    existing = set(inspector.get_table_names())
    for tbl in _DROP_ORDER:
        if tbl in existing:
            op.drop_table(tbl)


# The exact DDL of the dropped tables as `alembic upgrade v951_encrypt_clinical_phi` leaves them on
# PostgreSQL 16 (pg_dump, frozen 2026-10-05). The downgrade used to create
# placeholder shells (id, placeholder, created_at), so the earlier revisions that created these tables met a different table on their own downgrade (E5 downgrade chain). The schema is restored; the dropped rows are not.
_FROZEN_DDL = (
    ('drug_therapeutic_ranges', "CREATE TABLE drug_therapeutic_ranges (\n    id integer NOT NULL,\n    drug_class_code character varying(10),\n    rxcui integer,\n    drug_name character varying(255) NOT NULL,\n    route character varying(30) DEFAULT 'oral'::character varying,\n    dose_unit character varying(20) NOT NULL,\n    typical_dose_min numeric(10,2),\n    typical_dose_max numeric(10,2),\n    max_single_dose numeric(10,2),\n    max_daily_dose numeric(10,2),\n    frequency_typical character varying(30),\n    elderly_adjustment text,\n    renal_adjustment text,\n    source character varying(255) NOT NULL,\n    version integer DEFAULT 1,\n    is_active boolean DEFAULT true\n);"),
    ('drug_therapeutic_ranges', 'CREATE SEQUENCE drug_therapeutic_ranges_id_seq\n    AS integer\n    START WITH 1\n    INCREMENT BY 1\n    NO MINVALUE\n    NO MAXVALUE\n    CACHE 1;'),
    ('drug_therapeutic_ranges', 'ALTER SEQUENCE drug_therapeutic_ranges_id_seq OWNED BY drug_therapeutic_ranges.id;'),
    ('drug_washout_periods', 'CREATE TABLE drug_washout_periods (\n    id integer NOT NULL,\n    drug_class_code character varying(10),\n    rxcui integer,\n    washout_days integer NOT NULL,\n    restrictions_during_washout text NOT NULL,\n    excluded_exercise_tags_washout character varying[],\n    pharmacological_basis text,\n    evidence_source character varying(255),\n    version integer DEFAULT 1,\n    is_active boolean DEFAULT true\n);'),
    ('drug_washout_periods', 'CREATE SEQUENCE drug_washout_periods_id_seq\n    AS integer\n    START WITH 1\n    INCREMENT BY 1\n    NO MINVALUE\n    NO MAXVALUE\n    CACHE 1;'),
    ('drug_washout_periods', 'ALTER SEQUENCE drug_washout_periods_id_seq OWNED BY drug_washout_periods.id;'),
    ('food_drug_interactions', "CREATE TABLE food_drug_interactions (\n    id integer NOT NULL,\n    food_key character varying(120) NOT NULL,\n    drug_class character varying(120) NOT NULL,\n    severity character varying(20) DEFAULT 'MODERATE'::character varying NOT NULL,\n    mechanism text,\n    guidance_en text,\n    guidance_ru text,\n    guidance_uz text,\n    evidence_source character varying(500),\n    is_active boolean DEFAULT true NOT NULL,\n    created_at timestamp with time zone DEFAULT now(),\n    updated_at timestamp with time zone DEFAULT now(),\n    food_id integer,\n    food_category character varying(50),\n    food_name_pattern character varying(200),\n    atc_code character varying(10),\n    interaction_type character varying(30),\n    clinical_guidance_en text,\n    clinical_guidance_ru text,\n    clinical_guidance_uz text,\n    exercise_impact text,\n    monitoring_required text\n);"),
    ('food_drug_interactions', 'CREATE SEQUENCE food_drug_interactions_id_seq\n    AS integer\n    START WITH 1\n    INCREMENT BY 1\n    NO MINVALUE\n    NO MAXVALUE\n    CACHE 1;'),
    ('food_drug_interactions', 'ALTER SEQUENCE food_drug_interactions_id_seq OWNED BY food_drug_interactions.id;'),
    ('mdt_chat_message_reads', 'CREATE TABLE mdt_chat_message_reads (\n    id integer NOT NULL,\n    message_id integer NOT NULL,\n    user_id integer NOT NULL,\n    read_at timestamp with time zone DEFAULT CURRENT_TIMESTAMP NOT NULL\n);'),
    ('mdt_chat_message_reads', 'CREATE SEQUENCE mdt_chat_message_reads_id_seq\n    AS integer\n    START WITH 1\n    INCREMENT BY 1\n    NO MINVALUE\n    NO MAXVALUE\n    CACHE 1;'),
    ('mdt_chat_message_reads', 'ALTER SEQUENCE mdt_chat_message_reads_id_seq OWNED BY mdt_chat_message_reads.id;'),
    ('mdt_chat_messages', "CREATE TABLE mdt_chat_messages (\n    id integer NOT NULL,\n    team_id integer NOT NULL,\n    sender_id integer NOT NULL,\n    message_type character varying(30) DEFAULT 'text'::character varying NOT NULL,\n    content text NOT NULL,\n    reply_to_message_id integer,\n    is_deleted boolean DEFAULT false NOT NULL,\n    created_at timestamp with time zone DEFAULT CURRENT_TIMESTAMP NOT NULL,\n    edited_at timestamp with time zone\n);"),
    ('mdt_chat_messages', 'CREATE SEQUENCE mdt_chat_messages_id_seq\n    AS integer\n    START WITH 1\n    INCREMENT BY 1\n    NO MINVALUE\n    NO MAXVALUE\n    CACHE 1;'),
    ('mdt_chat_messages', 'ALTER SEQUENCE mdt_chat_messages_id_seq OWNED BY mdt_chat_messages.id;'),
    ('mdt_meetings', 'CREATE TABLE mdt_meetings (\n    id integer NOT NULL,\n    team_id integer NOT NULL,\n    meeting_date timestamp with time zone NOT NULL,\n    meeting_type character varying(50),\n    status character varying(30),\n    agenda text,\n    discussion_notes text,\n    decisions json,\n    action_items json,\n    attendees json,\n    follow_up_date timestamp with time zone,\n    follow_up_notes text,\n    created_by integer NOT NULL,\n    created_at timestamp with time zone DEFAULT now(),\n    updated_at timestamp with time zone DEFAULT now(),\n    is_recorded boolean DEFAULT false,\n    recording_url character varying(500),\n    duration_minutes integer,\n    started_at timestamp with time zone,\n    ended_at timestamp with time zone,\n    invited_user_ids json\n);'),
    ('mdt_meetings', 'CREATE SEQUENCE mdt_meetings_id_seq\n    AS integer\n    START WITH 1\n    INCREMENT BY 1\n    NO MINVALUE\n    NO MAXVALUE\n    CACHE 1;'),
    ('mdt_meetings', 'ALTER SEQUENCE mdt_meetings_id_seq OWNED BY mdt_meetings.id;'),
    ('mdt_members', 'CREATE TABLE mdt_members (\n    id integer NOT NULL,\n    team_id integer NOT NULL,\n    user_id integer,\n    name character varying(200) NOT NULL,\n    role character varying(100) NOT NULL,\n    specialty character varying(100),\n    email character varying(255),\n    phone character varying(50),\n    is_external boolean,\n    external_organization character varying(200),\n    is_active boolean,\n    joined_at timestamp with time zone DEFAULT now()\n);'),
    ('mdt_members', 'CREATE SEQUENCE mdt_members_id_seq\n    AS integer\n    START WITH 1\n    INCREMENT BY 1\n    NO MINVALUE\n    NO MAXVALUE\n    CACHE 1;'),
    ('mdt_members', 'ALTER SEQUENCE mdt_members_id_seq OWNED BY mdt_members.id;'),
    ('mdt_notes', 'CREATE TABLE mdt_notes (\n    id integer NOT NULL,\n    team_id integer NOT NULL,\n    meeting_id integer,\n    author_id integer NOT NULL,\n    author_role character varying(100),\n    note_type character varying(50),\n    content text NOT NULL,\n    is_urgent boolean,\n    requires_response boolean,\n    created_at timestamp with time zone DEFAULT now()\n);'),
    ('mdt_notes', 'CREATE SEQUENCE mdt_notes_id_seq\n    AS integer\n    START WITH 1\n    INCREMENT BY 1\n    NO MINVALUE\n    NO MAXVALUE\n    CACHE 1;'),
    ('mdt_notes', 'ALTER SEQUENCE mdt_notes_id_seq OWNED BY mdt_notes.id;'),
    ('mdt_teams', 'CREATE TABLE mdt_teams (\n    id integer NOT NULL,\n    patient_id integer NOT NULL,\n    team_name character varying(200),\n    lead_doctor_id integer NOT NULL,\n    is_active boolean,\n    created_at timestamp with time zone DEFAULT now(),\n    updated_at timestamp with time zone DEFAULT now()\n);'),
    ('mdt_teams', 'CREATE SEQUENCE mdt_teams_id_seq\n    AS integer\n    START WITH 1\n    INCREMENT BY 1\n    NO MINVALUE\n    NO MAXVALUE\n    CACHE 1;'),
    ('mdt_teams', 'ALTER SEQUENCE mdt_teams_id_seq OWNED BY mdt_teams.id;'),
    ('pharmacogenomic_rules', "CREATE TABLE pharmacogenomic_rules (\n    id integer NOT NULL,\n    gene character varying(50) NOT NULL,\n    gene_variant character varying(100),\n    drug_atc_code character varying(10),\n    drug_name character varying(100) NOT NULL,\n    risk_level character varying(20) DEFAULT 'moderate'::character varying NOT NULL,\n    interaction_type character varying(50),\n    clinical_consequence text,\n    recommendation_if_known text,\n    recommendation_if_unknown text,\n    exercise_impact text,\n    dose_adjustment text,\n    alternative_drugs text,\n    cpic_guideline_id character varying(50),\n    evidence_source text,\n    evidence_tier character varying(10) DEFAULT 'B'::character varying,\n    populations_at_risk text,\n    is_active boolean DEFAULT true,\n    created_at timestamp with time zone DEFAULT now(),\n    updated_at timestamp with time zone DEFAULT now()\n);"),
    ('pharmacogenomic_rules', 'CREATE SEQUENCE pharmacogenomic_rules_id_seq\n    AS integer\n    START WITH 1\n    INCREMENT BY 1\n    NO MINVALUE\n    NO MAXVALUE\n    CACHE 1;'),
    ('pharmacogenomic_rules', 'ALTER SEQUENCE pharmacogenomic_rules_id_seq OWNED BY pharmacogenomic_rules.id;'),
    ('pilot_studies', "CREATE TABLE pilot_studies (\n    id integer NOT NULL,\n    pilot_id character varying(100) NOT NULL,\n    name character varying(255) NOT NULL,\n    description text,\n    study_type character varying(50),\n    cohorts jsonb,\n    target_enrollment integer,\n    current_enrollment integer DEFAULT 0,\n    start_date timestamp with time zone,\n    end_date timestamp with time zone,\n    status character varying(30) DEFAULT 'planning'::character varying,\n    principal_investigator character varying(200),\n    ethics_approval_id character varying(100),\n    ethics_approval_date timestamp with time zone,\n    sponsor character varying(200),\n    protocol_ids jsonb,\n    inclusion_criteria jsonb,\n    exclusion_criteria jsonb,\n    primary_outcomes jsonb,\n    secondary_outcomes jsonb,\n    data_collection_strictness character varying(20) DEFAULT 'high'::character varying,\n    required_assessments jsonb,\n    created_at timestamp with time zone DEFAULT now(),\n    updated_at timestamp with time zone DEFAULT now()\n);"),
    ('pilot_studies', 'CREATE SEQUENCE pilot_studies_id_seq\n    AS integer\n    START WITH 1\n    INCREMENT BY 1\n    NO MINVALUE\n    NO MAXVALUE\n    CACHE 1;'),
    ('pilot_studies', 'ALTER SEQUENCE pilot_studies_id_seq OWNED BY pilot_studies.id;'),
    ('pilot_study_participants', "CREATE TABLE pilot_study_participants (\n    id integer NOT NULL,\n    study_id integer NOT NULL,\n    patient_id integer NOT NULL,\n    enrolled_at timestamp with time zone DEFAULT now(),\n    status character varying(20) DEFAULT 'enrolled'::character varying,\n    withdrawal_reason text,\n    completed_at timestamp with time zone,\n    clinic_id integer\n);"),
    ('pilot_study_participants', 'CREATE SEQUENCE pilot_study_participants_id_seq\n    AS integer\n    START WITH 1\n    INCREMENT BY 1\n    NO MINVALUE\n    NO MAXVALUE\n    CACHE 1;'),
    ('pilot_study_participants', 'ALTER SEQUENCE pilot_study_participants_id_seq OWNED BY pilot_study_participants.id;'),
    ('teleconsult_availability', 'CREATE TABLE teleconsult_availability (\n    id integer NOT NULL,\n    doctor_id integer NOT NULL,\n    day_of_week integer NOT NULL,\n    start_time time without time zone NOT NULL,\n    end_time time without time zone NOT NULL,\n    is_active boolean DEFAULT true,\n    created_at timestamp with time zone DEFAULT now(),\n    slot_duration_minutes integer\n);'),
    ('teleconsult_availability', 'CREATE SEQUENCE teleconsult_availability_id_seq\n    AS integer\n    START WITH 1\n    INCREMENT BY 1\n    NO MINVALUE\n    NO MAXVALUE\n    CACHE 1;'),
    ('teleconsult_availability', 'ALTER SEQUENCE teleconsult_availability_id_seq OWNED BY teleconsult_availability.id;'),
    ('teleconsult_reminders', "CREATE TABLE teleconsult_reminders (\n    id integer NOT NULL,\n    session_id integer NOT NULL,\n    remind_at timestamp with time zone NOT NULL,\n    sent boolean DEFAULT false,\n    sent_at timestamp with time zone,\n    channel character varying(20) DEFAULT 'push'::character varying,\n    created_at timestamp with time zone DEFAULT now(),\n    recipient_id integer,\n    recipient_type character varying(20),\n    remind_before_minutes integer,\n    scheduled_for timestamp with time zone,\n    sent_via character varying(20)\n);"),
    ('teleconsult_reminders', 'CREATE SEQUENCE teleconsult_reminders_id_seq\n    AS integer\n    START WITH 1\n    INCREMENT BY 1\n    NO MINVALUE\n    NO MAXVALUE\n    CACHE 1;'),
    ('teleconsult_reminders', 'ALTER SEQUENCE teleconsult_reminders_id_seq OWNED BY teleconsult_reminders.id;'),
    ('teleconsult_sessions', "CREATE TABLE teleconsult_sessions (\n    id integer NOT NULL,\n    patient_id integer NOT NULL,\n    doctor_id integer NOT NULL,\n    scheduled_at timestamp with time zone,\n    started_at timestamp with time zone,\n    ended_at timestamp with time zone,\n    status character varying(20) DEFAULT 'scheduled'::character varying,\n    session_type character varying(50) DEFAULT 'video'::character varying,\n    notes text,\n    created_at timestamp with time zone DEFAULT now(),\n    actual_duration_minutes integer,\n    doctor_notes text,\n    duration_minutes integer,\n    is_recorded boolean,\n    patient_feedback text,\n    patient_rating integer,\n    plan_modified boolean,\n    platform character varying(50),\n    recording_consent boolean,\n    recording_url character varying(500),\n    room_url character varying(500),\n    session_code character varying(20),\n    timezone character varying(50),\n    title character varying(200),\n    updated_at timestamp with time zone,\n    clinic_id integer\n);"),
    ('teleconsult_sessions', 'CREATE SEQUENCE teleconsult_sessions_id_seq\n    AS integer\n    START WITH 1\n    INCREMENT BY 1\n    NO MINVALUE\n    NO MAXVALUE\n    CACHE 1;'),
    ('teleconsult_sessions', 'ALTER SEQUENCE teleconsult_sessions_id_seq OWNED BY teleconsult_sessions.id;'),
    ('drug_therapeutic_ranges', "ALTER TABLE ONLY drug_therapeutic_ranges ALTER COLUMN id SET DEFAULT nextval('drug_therapeutic_ranges_id_seq'::regclass);"),
    ('drug_washout_periods', "ALTER TABLE ONLY drug_washout_periods ALTER COLUMN id SET DEFAULT nextval('drug_washout_periods_id_seq'::regclass);"),
    ('food_drug_interactions', "ALTER TABLE ONLY food_drug_interactions ALTER COLUMN id SET DEFAULT nextval('food_drug_interactions_id_seq'::regclass);"),
    ('mdt_chat_message_reads', "ALTER TABLE ONLY mdt_chat_message_reads ALTER COLUMN id SET DEFAULT nextval('mdt_chat_message_reads_id_seq'::regclass);"),
    ('mdt_chat_messages', "ALTER TABLE ONLY mdt_chat_messages ALTER COLUMN id SET DEFAULT nextval('mdt_chat_messages_id_seq'::regclass);"),
    ('mdt_meetings', "ALTER TABLE ONLY mdt_meetings ALTER COLUMN id SET DEFAULT nextval('mdt_meetings_id_seq'::regclass);"),
    ('mdt_members', "ALTER TABLE ONLY mdt_members ALTER COLUMN id SET DEFAULT nextval('mdt_members_id_seq'::regclass);"),
    ('mdt_notes', "ALTER TABLE ONLY mdt_notes ALTER COLUMN id SET DEFAULT nextval('mdt_notes_id_seq'::regclass);"),
    ('mdt_teams', "ALTER TABLE ONLY mdt_teams ALTER COLUMN id SET DEFAULT nextval('mdt_teams_id_seq'::regclass);"),
    ('pharmacogenomic_rules', "ALTER TABLE ONLY pharmacogenomic_rules ALTER COLUMN id SET DEFAULT nextval('pharmacogenomic_rules_id_seq'::regclass);"),
    ('pilot_studies', "ALTER TABLE ONLY pilot_studies ALTER COLUMN id SET DEFAULT nextval('pilot_studies_id_seq'::regclass);"),
    ('pilot_study_participants', "ALTER TABLE ONLY pilot_study_participants ALTER COLUMN id SET DEFAULT nextval('pilot_study_participants_id_seq'::regclass);"),
    ('teleconsult_availability', "ALTER TABLE ONLY teleconsult_availability ALTER COLUMN id SET DEFAULT nextval('teleconsult_availability_id_seq'::regclass);"),
    ('teleconsult_reminders', "ALTER TABLE ONLY teleconsult_reminders ALTER COLUMN id SET DEFAULT nextval('teleconsult_reminders_id_seq'::regclass);"),
    ('teleconsult_sessions', "ALTER TABLE ONLY teleconsult_sessions ALTER COLUMN id SET DEFAULT nextval('teleconsult_sessions_id_seq'::regclass);"),
    ('drug_therapeutic_ranges', 'ALTER TABLE ONLY drug_therapeutic_ranges\n    ADD CONSTRAINT drug_therapeutic_ranges_pkey PRIMARY KEY (id);'),
    ('drug_washout_periods', 'ALTER TABLE ONLY drug_washout_periods\n    ADD CONSTRAINT drug_washout_periods_pkey PRIMARY KEY (id);'),
    ('food_drug_interactions', 'ALTER TABLE ONLY food_drug_interactions\n    ADD CONSTRAINT food_drug_interactions_pkey PRIMARY KEY (id);'),
    ('mdt_chat_message_reads', 'ALTER TABLE ONLY mdt_chat_message_reads\n    ADD CONSTRAINT mdt_chat_message_reads_pkey PRIMARY KEY (id);'),
    ('mdt_chat_messages', 'ALTER TABLE ONLY mdt_chat_messages\n    ADD CONSTRAINT mdt_chat_messages_pkey PRIMARY KEY (id);'),
    ('mdt_meetings', 'ALTER TABLE ONLY mdt_meetings\n    ADD CONSTRAINT mdt_meetings_pkey PRIMARY KEY (id);'),
    ('mdt_members', 'ALTER TABLE ONLY mdt_members\n    ADD CONSTRAINT mdt_members_pkey PRIMARY KEY (id);'),
    ('mdt_notes', 'ALTER TABLE ONLY mdt_notes\n    ADD CONSTRAINT mdt_notes_pkey PRIMARY KEY (id);'),
    ('mdt_teams', 'ALTER TABLE ONLY mdt_teams\n    ADD CONSTRAINT mdt_teams_pkey PRIMARY KEY (id);'),
    ('pharmacogenomic_rules', 'ALTER TABLE ONLY pharmacogenomic_rules\n    ADD CONSTRAINT pharmacogenomic_rules_pkey PRIMARY KEY (id);'),
    ('pilot_studies', 'ALTER TABLE ONLY pilot_studies\n    ADD CONSTRAINT pilot_studies_pilot_id_key UNIQUE (pilot_id);'),
    ('pilot_studies', 'ALTER TABLE ONLY pilot_studies\n    ADD CONSTRAINT pilot_studies_pkey PRIMARY KEY (id);'),
    ('pilot_study_participants', 'ALTER TABLE ONLY pilot_study_participants\n    ADD CONSTRAINT pilot_study_participants_pkey PRIMARY KEY (id);'),
    ('teleconsult_availability', 'ALTER TABLE ONLY teleconsult_availability\n    ADD CONSTRAINT teleconsult_availability_pkey PRIMARY KEY (id);'),
    ('teleconsult_reminders', 'ALTER TABLE ONLY teleconsult_reminders\n    ADD CONSTRAINT teleconsult_reminders_pkey PRIMARY KEY (id);'),
    ('teleconsult_sessions', 'ALTER TABLE ONLY teleconsult_sessions\n    ADD CONSTRAINT teleconsult_sessions_pkey PRIMARY KEY (id);'),
    ('mdt_chat_message_reads', 'ALTER TABLE ONLY mdt_chat_message_reads\n    ADD CONSTRAINT uq_mdt_chat_message_read UNIQUE (message_id, user_id);'),
    ('pilot_study_participants', 'ALTER TABLE ONLY pilot_study_participants\n    ADD CONSTRAINT uq_study_patient UNIQUE (study_id, patient_id);'),
    ('drug_therapeutic_ranges', 'CREATE INDEX idx_dtr_class ON drug_therapeutic_ranges USING btree (drug_class_code);'),
    ('pharmacogenomic_rules', 'CREATE INDEX idx_pgx_drug_atc ON pharmacogenomic_rules USING btree (drug_atc_code) WHERE (is_active = true);'),
    ('pharmacogenomic_rules', 'CREATE INDEX idx_pgx_gene ON pharmacogenomic_rules USING btree (gene) WHERE (is_active = true);'),
    ('food_drug_interactions', 'CREATE INDEX ix_food_drug_interactions_atc_code ON food_drug_interactions USING btree (atc_code);'),
    ('food_drug_interactions', 'CREATE INDEX ix_food_drug_interactions_drug_class ON food_drug_interactions USING btree (drug_class);'),
    ('food_drug_interactions', 'CREATE INDEX ix_food_drug_interactions_food_category ON food_drug_interactions USING btree (food_category);'),
    ('food_drug_interactions', 'CREATE INDEX ix_food_drug_interactions_food_key ON food_drug_interactions USING btree (food_key);'),
    ('food_drug_interactions', 'CREATE INDEX ix_food_drug_interactions_food_name_pattern ON food_drug_interactions USING btree (food_name_pattern);'),
    ('food_drug_interactions', 'CREATE INDEX ix_food_drug_interactions_severity ON food_drug_interactions USING btree (severity);'),
    ('mdt_chat_message_reads', 'CREATE INDEX ix_mdt_chat_message_reads_message_id ON mdt_chat_message_reads USING btree (message_id);'),
    ('mdt_chat_message_reads', 'CREATE INDEX ix_mdt_chat_message_reads_user_id ON mdt_chat_message_reads USING btree (user_id);'),
    ('mdt_chat_messages', 'CREATE INDEX ix_mdt_chat_messages_created_at ON mdt_chat_messages USING btree (created_at);'),
    ('mdt_chat_messages', 'CREATE INDEX ix_mdt_chat_messages_reply_to_message_id ON mdt_chat_messages USING btree (reply_to_message_id);'),
    ('mdt_chat_messages', 'CREATE INDEX ix_mdt_chat_messages_sender_id ON mdt_chat_messages USING btree (sender_id);'),
    ('mdt_chat_messages', 'CREATE INDEX ix_mdt_chat_messages_team_id ON mdt_chat_messages USING btree (team_id);'),
    ('mdt_meetings', 'CREATE INDEX ix_mdt_meetings_created_by ON mdt_meetings USING btree (created_by);'),
    ('mdt_meetings', 'CREATE INDEX ix_mdt_meetings_team_id ON mdt_meetings USING btree (team_id);'),
    ('mdt_members', 'CREATE INDEX ix_mdt_members_team_id ON mdt_members USING btree (team_id);'),
    ('mdt_members', 'CREATE INDEX ix_mdt_members_user_id ON mdt_members USING btree (user_id);'),
    ('mdt_notes', 'CREATE INDEX ix_mdt_notes_author_id ON mdt_notes USING btree (author_id);'),
    ('mdt_notes', 'CREATE INDEX ix_mdt_notes_meeting_id ON mdt_notes USING btree (meeting_id);'),
    ('mdt_notes', 'CREATE INDEX ix_mdt_notes_team_id ON mdt_notes USING btree (team_id);'),
    ('mdt_teams', 'CREATE INDEX ix_mdt_teams_lead_doctor_id ON mdt_teams USING btree (lead_doctor_id);'),
    ('mdt_teams', 'CREATE INDEX ix_mdt_teams_patient_id ON mdt_teams USING btree (patient_id);'),
    ('pilot_studies', 'CREATE UNIQUE INDEX ix_pilot_studies_pilot_id ON pilot_studies USING btree (pilot_id);'),
    ('pilot_studies', 'CREATE INDEX ix_pilot_studies_status ON pilot_studies USING btree (status);'),
    ('pilot_study_participants', 'CREATE INDEX ix_pilot_study_participants_clinic_id ON pilot_study_participants USING btree (clinic_id);'),
    ('pilot_study_participants', 'CREATE INDEX ix_pilot_study_participants_patient_id ON pilot_study_participants USING btree (patient_id);'),
    ('pilot_study_participants', 'CREATE INDEX ix_pilot_study_participants_status ON pilot_study_participants USING btree (status);'),
    ('pilot_study_participants', 'CREATE INDEX ix_pilot_study_participants_study_id ON pilot_study_participants USING btree (study_id);'),
    ('teleconsult_reminders', 'CREATE INDEX ix_teleconsult_reminders_session_id ON teleconsult_reminders USING btree (session_id);'),
    ('teleconsult_sessions', 'CREATE INDEX ix_teleconsult_sessions_clinic_id ON teleconsult_sessions USING btree (clinic_id);'),
    ('teleconsult_sessions', 'CREATE INDEX ix_teleconsult_sessions_patient ON teleconsult_sessions USING btree (patient_id);'),
    ('mdt_chat_message_reads', 'ALTER TABLE ONLY mdt_chat_message_reads\n    ADD CONSTRAINT mdt_chat_message_reads_message_id_fkey FOREIGN KEY (message_id) REFERENCES mdt_chat_messages(id) ON DELETE CASCADE;'),
    ('mdt_chat_message_reads', 'ALTER TABLE ONLY mdt_chat_message_reads\n    ADD CONSTRAINT mdt_chat_message_reads_user_id_fkey FOREIGN KEY (user_id) REFERENCES users(id) ON DELETE CASCADE;'),
    ('mdt_chat_messages', 'ALTER TABLE ONLY mdt_chat_messages\n    ADD CONSTRAINT mdt_chat_messages_reply_to_message_id_fkey FOREIGN KEY (reply_to_message_id) REFERENCES mdt_chat_messages(id) ON DELETE SET NULL;'),
    ('mdt_chat_messages', 'ALTER TABLE ONLY mdt_chat_messages\n    ADD CONSTRAINT mdt_chat_messages_sender_id_fkey FOREIGN KEY (sender_id) REFERENCES users(id) ON DELETE CASCADE;'),
    ('mdt_chat_messages', 'ALTER TABLE ONLY mdt_chat_messages\n    ADD CONSTRAINT mdt_chat_messages_team_id_fkey FOREIGN KEY (team_id) REFERENCES mdt_teams(id) ON DELETE CASCADE;'),
    ('mdt_meetings', 'ALTER TABLE ONLY mdt_meetings\n    ADD CONSTRAINT mdt_meetings_created_by_fkey FOREIGN KEY (created_by) REFERENCES users(id);'),
    ('mdt_meetings', 'ALTER TABLE ONLY mdt_meetings\n    ADD CONSTRAINT mdt_meetings_team_id_fkey FOREIGN KEY (team_id) REFERENCES mdt_teams(id) ON DELETE CASCADE;'),
    ('mdt_members', 'ALTER TABLE ONLY mdt_members\n    ADD CONSTRAINT mdt_members_team_id_fkey FOREIGN KEY (team_id) REFERENCES mdt_teams(id) ON DELETE CASCADE;'),
    ('mdt_members', 'ALTER TABLE ONLY mdt_members\n    ADD CONSTRAINT mdt_members_user_id_fkey FOREIGN KEY (user_id) REFERENCES users(id);'),
    ('mdt_notes', 'ALTER TABLE ONLY mdt_notes\n    ADD CONSTRAINT mdt_notes_author_id_fkey FOREIGN KEY (author_id) REFERENCES users(id);'),
    ('mdt_notes', 'ALTER TABLE ONLY mdt_notes\n    ADD CONSTRAINT mdt_notes_meeting_id_fkey FOREIGN KEY (meeting_id) REFERENCES mdt_meetings(id) ON DELETE SET NULL;'),
    ('mdt_notes', 'ALTER TABLE ONLY mdt_notes\n    ADD CONSTRAINT mdt_notes_team_id_fkey FOREIGN KEY (team_id) REFERENCES mdt_teams(id) ON DELETE CASCADE;'),
    ('mdt_teams', 'ALTER TABLE ONLY mdt_teams\n    ADD CONSTRAINT mdt_teams_lead_doctor_id_fkey FOREIGN KEY (lead_doctor_id) REFERENCES users(id);'),
    ('mdt_teams', 'ALTER TABLE ONLY mdt_teams\n    ADD CONSTRAINT mdt_teams_patient_id_fkey FOREIGN KEY (patient_id) REFERENCES patients(id) ON DELETE CASCADE;'),
    ('pilot_study_participants', 'ALTER TABLE ONLY pilot_study_participants\n    ADD CONSTRAINT pilot_study_participants_clinic_id_fkey FOREIGN KEY (clinic_id) REFERENCES clinics(id) ON DELETE CASCADE;'),
    ('pilot_study_participants', 'ALTER TABLE ONLY pilot_study_participants\n    ADD CONSTRAINT pilot_study_participants_patient_id_fkey FOREIGN KEY (patient_id) REFERENCES patients(id) ON DELETE CASCADE;'),
    ('pilot_study_participants', 'ALTER TABLE ONLY pilot_study_participants\n    ADD CONSTRAINT pilot_study_participants_study_id_fkey FOREIGN KEY (study_id) REFERENCES pilot_studies(id) ON DELETE CASCADE;'),
    ('teleconsult_availability', 'ALTER TABLE ONLY teleconsult_availability\n    ADD CONSTRAINT teleconsult_availability_doctor_id_fkey FOREIGN KEY (doctor_id) REFERENCES users(id);'),
    ('teleconsult_reminders', 'ALTER TABLE ONLY teleconsult_reminders\n    ADD CONSTRAINT teleconsult_reminders_session_id_fkey FOREIGN KEY (session_id) REFERENCES teleconsult_sessions(id) ON DELETE CASCADE;'),
    ('teleconsult_sessions', 'ALTER TABLE ONLY teleconsult_sessions\n    ADD CONSTRAINT teleconsult_sessions_clinic_id_fkey FOREIGN KEY (clinic_id) REFERENCES clinics(id) ON DELETE CASCADE;'),
    ('teleconsult_sessions', 'ALTER TABLE ONLY teleconsult_sessions\n    ADD CONSTRAINT teleconsult_sessions_doctor_id_fkey FOREIGN KEY (doctor_id) REFERENCES users(id);'),
    ('teleconsult_sessions', 'ALTER TABLE ONLY teleconsult_sessions\n    ADD CONSTRAINT teleconsult_sessions_patient_id_fkey FOREIGN KEY (patient_id) REFERENCES patients(id) ON DELETE CASCADE;'),
)


def downgrade() -> None:
    present = set(sa.inspect(op.get_bind()).get_table_names())
    missing = {table for table, _ in _FROZEN_DDL if table not in present}
    for table, statement in _FROZEN_DDL:
        if table in missing:
            op.execute(statement)
