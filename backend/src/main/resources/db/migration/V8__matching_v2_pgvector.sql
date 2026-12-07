-- V8: matching v2 — ANN retrieval, canonical dedupe key, score provenance
--
-- 1. dedupe_key: normalized company|title, shared across platforms/batches so
--    scoring happens once per canonical posting (sources are still kept).
-- 2. HNSW partial index over active job embeddings: turns the resume-vs-pool
--    similarity from a full scan into an ANN top-K retrieval.
-- 3. job_matches audit columns: raw vs calibrated semantic, JD skills found,
--    matcher version + profile hash + scored_at for reproducible re-scoring.

ALTER TABLE job_postings ADD COLUMN IF NOT EXISTS dedupe_key VARCHAR(600);

-- Backfill existing rows with the same normalization the app uses.
UPDATE job_postings
SET dedupe_key = lower(regexp_replace(COALESCE(company_name, ''), '[^a-zA-Z0-9]', '', 'g'))
                 || '|' ||
                 lower(regexp_replace(COALESCE(title, ''), '[^a-zA-Z0-9]', '', 'g'))
WHERE dedupe_key IS NULL;

CREATE INDEX IF NOT EXISTS idx_job_dedupe_key ON job_postings(dedupe_key);

-- ANN index (pgvector >= 0.5). Partial: only rows that are eligible for scoring.
CREATE INDEX IF NOT EXISTS idx_job_embedding_hnsw
    ON job_postings USING hnsw (embedding vector_cosine_ops)
    WHERE is_active = true
      AND COALESCE(applied, false) = false
      AND COALESCE(closed, false) = false;

ALTER TABLE job_matches ADD COLUMN IF NOT EXISTS semantic_raw_score FLOAT;
ALTER TABLE job_matches ADD COLUMN IF NOT EXISTS jd_skills TEXT;
ALTER TABLE job_matches ADD COLUMN IF NOT EXISTS matcher_version VARCHAR(32);
ALTER TABLE job_matches ADD COLUMN IF NOT EXISTS profile_hash VARCHAR(64);
ALTER TABLE job_matches ADD COLUMN IF NOT EXISTS scored_at TIMESTAMP;
