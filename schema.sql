CREATE TABLE IF NOT EXISTS import_runs (
    id BIGSERIAL PRIMARY KEY,
    source_name TEXT NOT NULL,
    source_path TEXT NOT NULL,
    sync_mode BOOLEAN NOT NULL DEFAULT FALSE,
    files_count INTEGER NOT NULL CHECK (files_count > 0),
    declared_rows INTEGER NOT NULL CHECK (declared_rows >= 0),
    raw_rows INTEGER NOT NULL CHECK (raw_rows >= 0),
    deduplicated_rows INTEGER NOT NULL CHECK (deduplicated_rows >= 0),
    duplicate_rows INTEGER NOT NULL CHECK (duplicate_rows >= 0),
    rejected_rows INTEGER NOT NULL DEFAULT 0 CHECK (rejected_rows >= 0),
    affected_rows INTEGER,
    deleted_stale_rows INTEGER NOT NULL DEFAULT 0,
    status TEXT NOT NULL CHECK (status IN ('running', 'succeeded', 'failed')),
    error_message TEXT,
    started_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    finished_at TIMESTAMPTZ
);

-- Lightweight migration support for a volume created by an earlier version.
ALTER TABLE import_runs ADD COLUMN IF NOT EXISTS source_name TEXT;
ALTER TABLE import_runs ADD COLUMN IF NOT EXISTS sync_mode BOOLEAN NOT NULL DEFAULT FALSE;
ALTER TABLE import_runs ADD COLUMN IF NOT EXISTS error_message TEXT;
ALTER TABLE import_runs ADD COLUMN IF NOT EXISTS rejected_rows INTEGER NOT NULL DEFAULT 0;
UPDATE import_runs SET source_name = 'internal-api' WHERE source_name IS NULL;
ALTER TABLE import_runs ALTER COLUMN source_name SET NOT NULL;

CREATE TABLE IF NOT EXISTS import_rejections (
    id BIGSERIAL PRIMARY KEY,
    import_run_id BIGINT NOT NULL REFERENCES import_runs(id) ON DELETE CASCADE,
    source_name TEXT NOT NULL,
    source_file TEXT NOT NULL,
    source_row INTEGER NOT NULL CHECK (source_row > 0),
    source_id TEXT,
    reason_codes TEXT[] NOT NULL CHECK (cardinality(reason_codes) > 0),
    details TEXT[] NOT NULL DEFAULT '{}',
    raw_payload JSONB NOT NULL,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE INDEX IF NOT EXISTS idx_import_rejections_run
    ON import_rejections (import_run_id, source_row);

CREATE INDEX IF NOT EXISTS idx_import_rejections_reason_codes
    ON import_rejections USING GIN (reason_codes);

CREATE TABLE IF NOT EXISTS companies (
    id BIGSERIAL PRIMARY KEY,
    source_name TEXT NOT NULL,
    source_id TEXT NOT NULL,
    name TEXT NOT NULL,
    category TEXT NOT NULL,
    city TEXT NOT NULL,
    address TEXT NOT NULL,
    rating NUMERIC(3,2),
    reviews_count INTEGER NOT NULL,
    website TEXT,
    phone TEXT,
    business_key CHAR(64) NOT NULL,
    source_file TEXT NOT NULL,
    source_page SMALLINT NOT NULL,
    source_row SMALLINT NOT NULL,
    raw_payload JSONB NOT NULL,
    last_import_run_id BIGINT REFERENCES import_runs(id) ON DELETE SET NULL,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT now(),

    CONSTRAINT companies_rating_range CHECK (rating IS NULL OR rating BETWEEN 0 AND 5),
    CONSTRAINT companies_reviews_nonnegative CHECK (reviews_count >= 0),
    CONSTRAINT companies_source_page_positive CHECK (source_page > 0),
    CONSTRAINT companies_source_row_positive CHECK (source_row > 0),
    CONSTRAINT companies_business_key_sha256 CHECK (business_key ~ '^[0-9a-f]{64}$')
);

ALTER TABLE companies ADD COLUMN IF NOT EXISTS source_name TEXT;
UPDATE companies SET source_name = 'internal-api' WHERE source_name IS NULL;
ALTER TABLE companies ALTER COLUMN source_name SET NOT NULL;

-- Replace global uniqueness from the first version with source-scoped identity.
ALTER TABLE companies DROP CONSTRAINT IF EXISTS companies_source_id_unique;
ALTER TABLE companies DROP CONSTRAINT IF EXISTS companies_business_key_unique;

CREATE UNIQUE INDEX IF NOT EXISTS uq_companies_source_source_id
    ON companies (source_name, source_id);

-- A collision is rejected by the loader and reinforced at the database layer.
CREATE UNIQUE INDEX IF NOT EXISTS uq_companies_source_business_key
    ON companies (source_name, business_key);

-- Supports category aggregations used by queries 1 and 3.
CREATE INDEX IF NOT EXISTS idx_companies_category
    ON companies (category);

-- Partial covering index for query 2: only rows eligible for the average.
CREATE INDEX IF NOT EXISTS idx_companies_city_rating_10plus_reviews
    ON companies (city) INCLUDE (rating)
    WHERE reviews_count >= 10 AND rating IS NOT NULL;

-- Source-scoped operational lookups and per-source analytics.
CREATE INDEX IF NOT EXISTS idx_companies_source_category
    ON companies (source_name, category);

-- Useful for lookups/debugging against source export pages.
CREATE INDEX IF NOT EXISTS idx_companies_source_location
    ON companies (source_name, source_page, source_row);

CREATE INDEX IF NOT EXISTS idx_import_runs_source_started
    ON import_runs (source_name, started_at DESC);

-- Web feature indexes: exact city filter and case-insensitive substring search.
CREATE EXTENSION IF NOT EXISTS pg_trgm;

CREATE INDEX IF NOT EXISTS idx_companies_source_city
    ON companies (source_name, city);

CREATE INDEX IF NOT EXISTS idx_companies_name_trgm
    ON companies USING GIN (LOWER(name) gin_trgm_ops);
