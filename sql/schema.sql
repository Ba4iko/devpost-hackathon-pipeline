-- =====================================================================
-- SQLite schema for the Devpost hackathon pipeline  (data/output.db)
-- Executed by src/loader.py (create_tables) before every load.
-- "IF NOT EXISTS" makes it safe to run many times (idempotent).
-- =====================================================================

-- One row = one hackathon from devpost.com/hackathons
CREATE TABLE IF NOT EXISTS hackathons (
    id                    INTEGER PRIMARY KEY AUTOINCREMENT,
    hackathon_url         TEXT    NOT NULL UNIQUE,      -- natural key, used for UPSERT
    devpost_id            INTEGER,                      -- Devpost internal id (if captured)
    title                 TEXT    NOT NULL,
    organizer             TEXT    NOT NULL DEFAULT 'Unknown',
    status                TEXT    NOT NULL CHECK (status IN ('open', 'upcoming', 'ended', 'unknown')),
    location              TEXT,
    is_online             INTEGER NOT NULL DEFAULT 0 CHECK (is_online IN (0, 1)),
    prize_raw             TEXT,                         -- original text, e.g. '$100,000'
    prize_amount          REAL    CHECK (prize_amount IS NULL OR prize_amount >= 0),
    prize_currency        TEXT,                         -- ISO 4217 code: USD, EUR, INR ...
    prize_type            TEXT    NOT NULL CHECK (prize_type IN ('cash', 'non_cash', 'unknown')),
    participants          INTEGER CHECK (participants IS NULL OR participants >= 0),
    submission_period_raw TEXT,                         -- original text, e.g. 'Oct 30 - Dec 04, 2026'
    start_date            TEXT,                         -- ISO date YYYY-MM-DD
    end_date              TEXT,                         -- ISO date = submission deadline
    duration_days         INTEGER,
    time_left_raw         TEXT,                         -- e.g. '3 days left', 'Ended'
    themes                TEXT,                         -- '; ' separated, also normalized below
    theme_count           INTEGER NOT NULL DEFAULT 0,
    scraped_at            TEXT    NOT NULL,             -- when the page was scraped (UTC)
    loaded_at             TEXT    NOT NULL              -- when the row was inserted/updated (UTC)
);

-- Many-to-many: a hackathon has several themes (AI, Web3, Fintech ...)
CREATE TABLE IF NOT EXISTS hackathon_themes (
    hackathon_id INTEGER NOT NULL REFERENCES hackathons(id) ON DELETE CASCADE,
    theme        TEXT    NOT NULL,
    PRIMARY KEY (hackathon_id, theme)
);

-- Audit table: one row per pipeline run (proves daily Airflow runs)
CREATE TABLE IF NOT EXISTS pipeline_runs (
    run_id        INTEGER PRIMARY KEY AUTOINCREMENT,
    airflow_run   TEXT,                                 -- Airflow run_id or 'manual'
    started_at    TEXT NOT NULL,
    rows_in_file  INTEGER NOT NULL,
    rows_inserted INTEGER NOT NULL,
    rows_updated  INTEGER NOT NULL,
    total_rows    INTEGER NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_hackathons_status    ON hackathons(status);
CREATE INDEX IF NOT EXISTS idx_hackathons_end_date  ON hackathons(end_date);
CREATE INDEX IF NOT EXISTS idx_themes_theme         ON hackathon_themes(theme);
