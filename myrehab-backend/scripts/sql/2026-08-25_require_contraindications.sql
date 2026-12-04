-- Guard: an exercise may not be approved+active with no contraindications.
--
-- WHY
-- The deterministic safety scan reads exercise_library.contraindications directly
-- (ports.py:81) in EVERY language. Measured on production 2026-08-25:
--   1,347 of 2,461 exercises (55%) have no contraindications at all
--   ...yet all 2,461 are approval_status='approved' AND is_active=true
--   worst covered is safety_level='high' -- 46 of 64 missing (72%)
--   21 specialties are at 100% missing, incl. spinal_cord_injury, neonatal_infant,
--   icu_pics, dysphagia, amputee_prosthetic, hand_therapy
-- For those rows the safety scan has nothing to check against, so enforcement is
-- silently disabled per-exercise. This makes that state unreachable going forward.
--
-- WHY A TRIGGER AND NOT A CHECK CONSTRAINT
-- plan_save.py:388 runs, on every single plan save:
--   UPDATE exercise_library SET times_used = COALESCE(times_used,0)+1 WHERE exercise_id = ANY(:ids)
-- A CHECK constraint is evaluated on ANY update of the row, so it would reject that
-- increment for all 1,347 affected rows. plan_save.py catches and logs it as
-- "non-blocking" (line 397), so plans would still save while outcome tracking died
-- silently for exactly the exercises this guard is about. The trigger therefore acts
-- only when approval_status, is_active or contraindications actually CHANGE -- i.e.
-- on the transition INTO approved+active -- and never on a times_used increment.
--
-- EXISTING ROWS ARE NOT TOUCHED. The 1,347 stay exactly as they are and remain
-- fully readable and updatable. This stops the gap growing; it does not backfill it.
-- Backfill is clinical authorship and must be done by a clinician.
--
-- Apply:  psql "$DATABASE_URL" -f 2026-08-25_require_contraindications.sql
-- Revert: DROP TRIGGER trg_exercise_library_require_contraindications ON exercise_library;

CREATE OR REPLACE FUNCTION exercise_library_require_contraindications()
RETURNS trigger LANGUAGE plpgsql AS $fn$
DECLARE
  empty_ci boolean;
BEGIN
  -- Draft / inactive rows are unconstrained, so an exercise can be staged before review.
  IF NOT (NEW.approval_status = 'approved' AND NEW.is_active IS TRUE) THEN
    RETURN NEW;
  END IF;

  -- Never block the times_used increment: only act when a governing column changes.
  IF TG_OP = 'UPDATE'
     AND NEW.approval_status IS NOT DISTINCT FROM OLD.approval_status
     AND NEW.is_active IS NOT DISTINCT FROM OLD.is_active
     AND NEW.contraindications::text IS NOT DISTINCT FROM OLD.contraindications::text THEN
    RETURN NEW;
  END IF;

  empty_ci := NEW.contraindications IS NULL
              OR NEW.contraindications::text IN ('null', '[]', '{}');

  IF empty_ci THEN
    RAISE EXCEPTION
      'exercise % cannot be approved+active with no contraindications: the deterministic safety scan reads this field, so an empty value disables enforcement for this exercise',
      NEW.exercise_id
      USING ERRCODE = 'check_violation';
  END IF;

  RETURN NEW;
END;
$fn$;

DROP TRIGGER IF EXISTS trg_exercise_library_require_contraindications ON exercise_library;

CREATE TRIGGER trg_exercise_library_require_contraindications
  BEFORE INSERT OR UPDATE ON exercise_library
  FOR EACH ROW EXECUTE FUNCTION exercise_library_require_contraindications();
