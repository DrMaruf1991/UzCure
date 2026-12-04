-- Structural fixture captured from PostgreSQL 16.15 production schema; no row data.
CREATE TABLE public.exercise_library (
    id integer NOT NULL,
    exercise_id character varying(100) NOT NULL,
    canonical_name character varying(300) NOT NULL,
    display_name jsonb,
    aliases jsonb,
    specialty character varying(50) NOT NULL,
    body_system character varying(50),
    body_region character varying(50),
    category character varying(100),
    subcategory character varying(100),
    allowed_phases jsonb,
    applicable_conditions jsonb,
    contraindications jsonb,
    precautions jsonb,
    evidence_level character varying(10),
    evidence_source character varying(500),
    safety_level character varying(20),
    default_sets character varying(50),
    default_reps character varying(50),
    default_hold character varying(50),
    default_frequency character varying(100),
    progression_criteria text,
    video_url character varying(500),
    thumbnail_url character varying(500),
    equipment_needed jsonb,
    supervision_level character varying(50),
    source_registry character varying(50),
    quality_score numeric(5,2) DEFAULT 100.0,
    times_used integer DEFAULT 0,
    is_active boolean DEFAULT true,
    created_at timestamp with time zone DEFAULT now(),
    updated_at timestamp with time zone DEFAULT now(),
    dosage_ranges json,
    equipment_materials character varying[],
    exercise_tags character varying[],
    video_status character varying(20) DEFAULT 'placeholder'::character varying,
    version integer DEFAULT 1,
    updated_by character varying(100),
    change_reason character varying(500),
    evidence_pmids json,
    icf_codes json,
    approval_status character varying(20) DEFAULT 'pending_review'::character varying,
    next_exercise_id character varying(100),
    prerequisite_exercise_id character varying(100),
    difficulty_rank integer,
    instructions json,
    video_content_sha256 character varying(64),
    video_content_review json,
    video_managed_object_id character varying(36),
    amount_requirement character varying(20),
    clinical_profile jsonb DEFAULT '{}'::jsonb NOT NULL,
    evidence_provenance jsonb DEFAULT '{}'::jsonb NOT NULL,
    governance_tier character varying(32) DEFAULT 'AUTO_APPROVED'::character varying NOT NULL,
    search_tsv tsvector,
    CONSTRAINT ck_exercise_library_amount_consistency CHECK (((amount_requirement IS NULL) OR ((amount_requirement)::text <> 'not_required'::text) OR (((default_sets IS NULL) OR ((default_sets)::text = ''::text)) AND ((default_reps IS NULL) OR ((default_reps)::text = ''::text)) AND ((default_hold IS NULL) OR ((default_hold)::text = ''::text)) AND ((dosage_ranges IS NULL) OR ((dosage_ranges)::jsonb = 'null'::jsonb) OR ((jsonb_typeof((dosage_ranges)::jsonb) = 'object'::text) AND ((jsonb_strip_nulls((dosage_ranges)::jsonb) - ARRAY['days'::text, 'days_max'::text, 'days_min'::text, 'days_per_week'::text, 'days_per_week_max'::text, 'days_per_week_min'::text, 'frequency'::text, 'rest'::text, 'rest_max'::text, 'rest_min'::text, 'rest_minutes'::text, 'rest_minutes_max'::text, 'rest_minutes_min'::text, 'rest_seconds'::text, 'rest_seconds_max'::text, 'rest_seconds_min'::text, 'sessions_per_day'::text, 'sessions_per_day_max'::text, 'sessions_per_day_min'::text, 'sessions_per_week'::text, 'sessions_per_week_max'::text, 'sessions_per_week_min'::text]) = '{}'::jsonb)))))),
    CONSTRAINT ck_exercise_library_amount_requirement CHECK (((amount_requirement IS NULL) OR ((amount_requirement)::text = ANY ((ARRAY['required'::character varying, 'not_required'::character varying])::text[])))),
    CONSTRAINT ck_exercise_library_governance_tier CHECK (((governance_tier)::text = ANY ((ARRAY['AUTO_APPROVED'::character varying, 'REVIEW_REQUIRED'::character varying])::text[])))
);

ALTER TABLE public.exercise_library ADD PRIMARY KEY(id), ADD UNIQUE(exercise_id);
-- 3. Directed Exercise Relationship Graph (progression, regression, alternatives, position/laterality variants)
CREATE TABLE IF NOT EXISTS public.exercise_relationships (
  id SERIAL PRIMARY KEY,
  source_exercise_id VARCHAR(100) NOT NULL REFERENCES public.exercise_library(exercise_id) ON DELETE CASCADE,
  target_exercise_id VARCHAR(100) NOT NULL REFERENCES public.exercise_library(exercise_id) ON DELETE CASCADE,
  relation_type VARCHAR(40) NOT NULL CHECK (
    relation_type IN (
      'progression',
      'regression',
      'alternative',
      'equipment_free_alternative',
      'seated_variant',
      'standing_variant',
      'supported_variant',
      'unilateral_variant',
      'bilateral_variant'
    )
  ),
  clinical_rationale TEXT,
  created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
  CONSTRAINT uq_exercise_relationship UNIQUE (source_exercise_id, target_exercise_id, relation_type),
  CONSTRAINT ck_exercise_relationship_no_self CHECK (source_exercise_id <> target_exercise_id)
);

CREATE INDEX IF NOT EXISTS ix_exercise_relationships_source ON public.exercise_relationships(source_exercise_id);
CREATE INDEX IF NOT EXISTS ix_exercise_relationships_target ON public.exercise_relationships(target_exercise_id);
CREATE INDEX IF NOT EXISTS ix_exercise_relationships_type ON public.exercise_relationships(relation_type);

-- 4. Authoritative DB <-> Engine Synchronization Ledger
CREATE TABLE IF NOT EXISTS public.exercise_registry_sync_state (
  id SERIAL PRIMARY KEY,
  sync_version INTEGER NOT NULL,
  catalog_sha256 VARCHAR(64) NOT NULL,
  active_approved_count INTEGER NOT NULL,
  pending_review_count INTEGER NOT NULL DEFAULT 0,
  inactive_count INTEGER NOT NULL DEFAULT 0,
  embeddings_current_count INTEGER NOT NULL DEFAULT 0,
  media_verified_count INTEGER NOT NULL DEFAULT 0,
  engine_instance VARCHAR(100),
  engine_sha256 VARCHAR(64),
  engine_rows_loaded INTEGER,
  integrity_status VARCHAR(24) NOT NULL DEFAULT 'pending' CHECK (integrity_status IN ('pending', 'verified', 'failed', 'rolled_back')),
  integrity_report JSONB NOT NULL DEFAULT '{}'::jsonb,
  synced_at TIMESTAMPTZ NOT NULL DEFAULT now(),
  engine_confirmed_at TIMESTAMPTZ
);

CREATE INDEX IF NOT EXISTS ix_exercise_registry_sync_state_synced_at ON public.exercise_registry_sync_state(synced_at DESC);


SET search_path=public;
CREATE OR REPLACE FUNCTION public.registry_review_revision()
 RETURNS trigger
 LANGUAGE plpgsql
AS $function$
BEGIN
  IF (to_jsonb(NEW) - ARRAY['version','times_used','created_at','updated_at','search_tsv'])
     IS DISTINCT FROM
     (to_jsonb(OLD) - ARRAY['version','times_used','created_at','updated_at','search_tsv']) THEN
    NEW.version := COALESCE(OLD.version, 0) + 1;
  ELSE
    NEW.version := OLD.version;
  END IF;
  RETURN NEW;
END;
$function$
;
CREATE TRIGGER zz_registry_review_revision BEFORE UPDATE ON public.exercise_library FOR EACH ROW EXECUTE FUNCTION registry_review_revision();
