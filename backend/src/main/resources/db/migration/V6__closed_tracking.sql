-- V6: closed jobs tracking (no longer accepting applications; deletable later)
ALTER TABLE job_postings ADD COLUMN IF NOT EXISTS closed BOOLEAN DEFAULT FALSE;
ALTER TABLE job_postings ADD COLUMN IF NOT EXISTS closed_at TIMESTAMP;
CREATE INDEX IF NOT EXISTS idx_job_closed ON job_postings(closed);
