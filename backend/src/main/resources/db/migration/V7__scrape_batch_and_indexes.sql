-- V7: scrape-batch pools (fresh vs older scrapes) + browse/sort indexes
--
-- Each CSV import stamps its rows with scrape_batch (the output folder date,
-- e.g. '2026-09-23'). Browse APIs filter on it so the fresh batch is a
-- separate working pool; rows re-encountered by a later scrape get their
-- batch refreshed (= still live). Stale unapplied rows are soft-archived via
-- is_active=false (never deleted — old rows guard the platform+external_id
-- dedupe key against re-imports).

ALTER TABLE job_postings ADD COLUMN IF NOT EXISTS scrape_batch VARCHAR(32);

-- Backfill: everything currently in DB came from the 2026-09-17 scrape.
UPDATE job_postings SET scrape_batch = '2026-09-17' WHERE scrape_batch IS NULL;

-- Pool segregation (equality filter on every browse query)
CREATE INDEX IF NOT EXISTS idx_job_scrape_batch ON job_postings(scrape_batch);
CREATE INDEX IF NOT EXISTS idx_job_batch_active ON job_postings(scrape_batch, is_active);

-- Date-based sorting / freshness scans
CREATE INDEX IF NOT EXISTS idx_job_scraped_at ON job_postings(scraped_at DESC);
CREATE INDEX IF NOT EXISTS idx_job_active_posted ON job_postings(is_active, posted_at DESC);

-- Drill-down path: search_location > search_term > platform (covers the
-- GROUP BY / ORDER BY browse queries in one composite index)
CREATE INDEX IF NOT EXISTS idx_job_browse ON job_postings(search_location, search_term, platform);
