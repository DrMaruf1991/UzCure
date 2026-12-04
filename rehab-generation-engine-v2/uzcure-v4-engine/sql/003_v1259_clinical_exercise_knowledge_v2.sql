-- Migration v1259_clinical_exercise_knowledge_v2
-- Backward-compatible, additive upgrade to UzCure internal exercise knowledge registry.
-- Built strictly on live production baseline alembic revision: v1258_job_write_journal.
-- Preserves all existing columns, constraints, triggers (trg_check_deactivation, zz_registry_review_revision),
-- and exercise_content_fingerprint for all 957 owner-approved verified exercise videos.

BEGIN;

-- 1. Additive clinical knowledge & governance columns on exercise_library
ALTER TABLE public.exercise_library
  ADD COLUMN IF NOT EXISTS clinical_profile JSONB NOT NULL DEFAULT '{}'::jsonb,
  ADD COLUMN IF NOT EXISTS evidence_provenance JSONB NOT NULL DEFAULT '{}'::jsonb,
  ADD COLUMN IF NOT EXISTS governance_tier VARCHAR(32) NOT NULL DEFAULT 'AUTO_APPROVED',
  ADD COLUMN IF NOT EXISTS search_tsv TSVECTOR;

DO $$
BEGIN
  IF NOT EXISTS (
    SELECT 1 FROM pg_constraint
    WHERE conrelid = 'public.exercise_library'::regclass
      AND conname = 'ck_exercise_library_governance_tier'
  ) THEN
    ALTER TABLE public.exercise_library
      ADD CONSTRAINT ck_exercise_library_governance_tier
      CHECK (governance_tier IN ('AUTO_APPROVED', 'REVIEW_REQUIRED'));
  END IF;
END$$;

-- 2. Auto-maintained multilingual PostgreSQL Full-Text Search (FTS) trigger function
CREATE OR REPLACE FUNCTION public.exercise_library_update_search_tsv()
RETURNS trigger
LANGUAGE plpgsql
AS $$
DECLARE
  v_names TEXT;
  v_aliases TEXT;
  v_conds TEXT;
  v_icf TEXT;
  v_phases TEXT;
  v_tags TEXT;
  v_instr TEXT;
BEGIN
  v_names := concat_ws(' ',
    COALESCE(NEW.canonical_name, ''),
    COALESCE(NEW.display_name->>'en', ''),
    COALESCE(NEW.display_name->>'ru', ''),
    COALESCE(NEW.display_name->>'uz', ''),
    COALESCE(NEW.display_name->>'uz-Latn', ''),
    COALESCE(NEW.display_name->>'uz-Cyrl', '')
  );
  v_aliases := CASE
    WHEN NEW.aliases IS NOT NULL AND jsonb_typeof(NEW.aliases) = 'array'
    THEN COALESCE((SELECT string_agg(val, ' ') FROM jsonb_array_elements_text(NEW.aliases) AS val), '')
    ELSE ''
  END;
  v_conds := CASE
    WHEN NEW.applicable_conditions IS NOT NULL AND jsonb_typeof(NEW.applicable_conditions) = 'array'
    THEN replace(COALESCE((SELECT string_agg(val, ' ') FROM jsonb_array_elements_text(NEW.applicable_conditions) AS val), ''), '_', ' ')
    ELSE ''
  END;
  v_icf := CASE
    WHEN NEW.icf_codes IS NOT NULL AND jsonb_typeof(NEW.icf_codes::jsonb) = 'array'
    THEN COALESCE((SELECT string_agg(val, ' ') FROM jsonb_array_elements_text(NEW.icf_codes::jsonb) AS val), '')
    ELSE ''
  END;
  v_phases := CASE
    WHEN NEW.allowed_phases IS NOT NULL AND jsonb_typeof(NEW.allowed_phases) = 'array'
    THEN replace(COALESCE((SELECT string_agg(val, ' ') FROM jsonb_array_elements_text(NEW.allowed_phases) AS val), ''), '_', ' ')
    ELSE ''
  END;
  v_tags := CASE
    WHEN NEW.exercise_tags IS NOT NULL
    THEN replace(array_to_string(NEW.exercise_tags, ' '), '_', ' ')
    ELSE ''
  END;
  v_instr := concat_ws(' ',
    left(COALESCE(NEW.instructions->>'en', ''), 600),
    left(COALESCE(NEW.instructions->>'ru', ''), 400),
    left(COALESCE(NEW.instructions->>'uz-Latn', ''), 400),
    left(COALESCE(NEW.instructions->>'uz-Cyrl', ''), 400)
  );

  NEW.search_tsv :=
    setweight(to_tsvector('simple', COALESCE(NEW.exercise_id, '') || ' ' || v_names), 'A') ||
    setweight(to_tsvector('simple', concat_ws(' ', v_aliases, v_conds, v_icf, COALESCE(NEW.specialty, ''), COALESCE(NEW.body_region, ''), COALESCE(NEW.category, ''), COALESCE(NEW.subcategory, ''))), 'B') ||
    setweight(to_tsvector('simple', concat_ws(' ', v_phases, v_tags, v_instr)), 'C');

  RETURN NEW;
END;
$$;

DROP TRIGGER IF EXISTS aa_exercise_library_search_tsv ON public.exercise_library;
CREATE TRIGGER aa_exercise_library_search_tsv
  BEFORE INSERT OR UPDATE ON public.exercise_library
  FOR EACH ROW
  EXECUTE FUNCTION public.exercise_library_update_search_tsv();

-- Exclude search_tsv from bumping clinical version in zz_registry_review_revision
CREATE OR REPLACE FUNCTION public.registry_review_revision()
RETURNS trigger
LANGUAGE plpgsql
AS $$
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
$$;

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

-- 5. External Evidence -> Governed Registry Enhancement Proposals (Section 10 — NEVER auto-approved)
CREATE TABLE IF NOT EXISTS public.evidence_knowledge_proposals (
  id SERIAL PRIMARY KEY,
  proposal_key VARCHAR(128) NOT NULL UNIQUE,
  specialty VARCHAR(50) NOT NULL,
  target_exercise_id VARCHAR(100) REFERENCES public.exercise_library(exercise_id) ON DELETE SET NULL,
  proposal_type VARCHAR(40) NOT NULL CHECK (proposal_type IN ('new_exercise', 'dosage_update', 'safety_update', 'evidence_addition', 'guideline_update')),
  source_query TEXT NOT NULL,
  retrieved_evidence JSONB NOT NULL DEFAULT '[]'::jsonb,
  proposed_payload JSONB NOT NULL DEFAULT '{}'::jsonb,
  governance_tier VARCHAR(32) NOT NULL DEFAULT 'REVIEW_REQUIRED' CHECK (governance_tier = 'REVIEW_REQUIRED'),
  review_status VARCHAR(24) NOT NULL DEFAULT 'pending_review' CHECK (review_status IN ('pending_review', 'approved', 'rejected', 'superseded')),
  reviewed_by VARCHAR(100),
  reviewed_at TIMESTAMPTZ,
  review_notes TEXT,
  created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
  updated_at TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE INDEX IF NOT EXISTS ix_evidence_knowledge_proposals_status ON public.evidence_knowledge_proposals(review_status, specialty);

-- 6. High-Performance Retrieval Indexes on exercise_library & exercise_registry_embedding
CREATE INDEX IF NOT EXISTS ix_exercise_library_search_tsv ON public.exercise_library USING gin (search_tsv);
CREATE INDEX IF NOT EXISTS ix_exercise_library_offerable_spec ON public.exercise_library (specialty, is_active, approval_status);
CREATE INDEX IF NOT EXISTS ix_exercise_library_applicable_conditions_gin ON public.exercise_library USING gin (applicable_conditions jsonb_path_ops);
CREATE INDEX IF NOT EXISTS ix_exercise_library_allowed_phases_gin ON public.exercise_library USING gin (allowed_phases jsonb_path_ops);
CREATE INDEX IF NOT EXISTS ix_exercise_library_contraindications_gin ON public.exercise_library USING gin (contraindications jsonb_path_ops);
CREATE INDEX IF NOT EXISTS ix_exercise_library_equipment_gin ON public.exercise_library USING gin (equipment_needed jsonb_path_ops);
CREATE INDEX IF NOT EXISTS ix_exercise_library_icf_gin ON public.exercise_library USING gin ((icf_codes::jsonb) jsonb_path_ops);
CREATE INDEX IF NOT EXISTS ix_exercise_library_clinical_profile_gin ON public.exercise_library USING gin (clinical_profile jsonb_path_ops);

-- pgvector HNSW cosine index for fast semantic retrieval on 1024-dim intfloat/multilingual-e5-large embeddings
CREATE INDEX IF NOT EXISTS ix_exercise_registry_embedding_hnsw_1024
  ON public.exercise_registry_embedding
  USING hnsw ((vector::vector(1024)) vector_cosine_ops)
  WITH (m = 16, ef_construction = 64)
  WHERE dims = 1024;

-- 7. Record Alembic version cleanly if alembic_version is at v1258_job_write_journal
UPDATE public.alembic_version
SET version_num = 'v1259_clinical_exercise_knowledge_v2'
WHERE version_num = 'v1258_job_write_journal';

COMMIT;
