-- UzCure v4 job store (only when V4_JOB_STORE=postgres). Own table; touches no existing platform table.
-- The case text stored here is the privacy-scrubbed one; the raw case is never written.
CREATE TABLE IF NOT EXISTS uzcure_v4_jobs (
    id              text PRIMARY KEY,
    request_key     text        NOT NULL,          -- sha256(scrubbed case + language + engine config + registry hash)
    status          text        NOT NULL,          -- queued | running | done | error
    engine_version  text        NOT NULL,
    created_at      timestamptz NOT NULL DEFAULT now(),
    updated_at      timestamptz NOT NULL DEFAULT now(),
    result          jsonb       NOT NULL
);
CREATE INDEX IF NOT EXISTS uzcure_v4_jobs_done_key ON uzcure_v4_jobs (request_key) WHERE status = 'done';
CREATE INDEX IF NOT EXISTS uzcure_v4_jobs_created ON uzcure_v4_jobs (created_at DESC);
