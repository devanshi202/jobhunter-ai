-- V5: application state tracking (mark applied, visible on revisit)
ALTER TABLE job_postings ADD COLUMN IF NOT EXISTS applied BOOLEAN DEFAULT FALSE;
ALTER TABLE job_postings ADD COLUMN IF NOT EXISTS applied_at TIMESTAMP;
CREATE INDEX IF NOT EXISTS idx_job_applied ON job_postings(applied);
