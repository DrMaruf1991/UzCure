-- Rollback for v1259_clinical_exercise_knowledge_v2 -> v1258_job_write_journal
BEGIN;

DROP INDEX IF EXISTS public.ix_exercise_registry_embedding_hnsw_1024;
DROP INDEX IF EXISTS public.ix_exercise_library_clinical_profile_gin;
DROP INDEX IF EXISTS public.ix_exercise_library_icf_gin;
DROP INDEX IF EXISTS public.ix_exercise_library_equipment_gin;
DROP INDEX IF EXISTS public.ix_exercise_library_contraindications_gin;
DROP INDEX IF EXISTS public.ix_exercise_library_allowed_phases_gin;
DROP INDEX IF EXISTS public.ix_exercise_library_applicable_conditions_gin;
DROP INDEX IF EXISTS public.ix_exercise_library_offerable_spec;
DROP INDEX IF EXISTS public.ix_exercise_library_search_tsv;

DROP TABLE IF EXISTS public.evidence_knowledge_proposals;
DROP TABLE IF EXISTS public.exercise_registry_sync_state;
DROP TABLE IF EXISTS public.exercise_relationships;

DROP TRIGGER IF EXISTS aa_exercise_library_search_tsv ON public.exercise_library;
DROP FUNCTION IF EXISTS public.exercise_library_update_search_tsv();

CREATE OR REPLACE FUNCTION public.registry_review_revision()
RETURNS trigger
LANGUAGE plpgsql
AS $$
BEGIN
  IF (to_jsonb(NEW) - ARRAY['version','times_used','created_at','updated_at'])
     IS DISTINCT FROM
     (to_jsonb(OLD) - ARRAY['version','times_used','created_at','updated_at']) THEN
    NEW.version := COALESCE(OLD.version, 0) + 1;
  ELSE
    NEW.version := OLD.version;
  END IF;
  RETURN NEW;
END;
$$;

ALTER TABLE public.exercise_library
  DROP CONSTRAINT IF EXISTS ck_exercise_library_governance_tier,
  DROP COLUMN IF EXISTS search_tsv,
  DROP COLUMN IF EXISTS governance_tier,
  DROP COLUMN IF EXISTS evidence_provenance,
  DROP COLUMN IF EXISTS clinical_profile;

UPDATE public.alembic_version
SET version_num = 'v1258_job_write_journal'
WHERE version_num = 'v1259_clinical_exercise_knowledge_v2';

COMMIT;
