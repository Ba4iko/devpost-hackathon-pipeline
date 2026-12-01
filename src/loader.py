"""Step 3 — LOADING into SQLite.

Reads data/clean_hackathons.csv and stores it in data/output.db.

* The tables are created from sql/schema.sql (CREATE TABLE IF NOT EXISTS).
* Rows are written with an UPSERT on hackathon_url: a new hackathon is
  inserted, a hackathon we already have is updated (prize, participants
  and status change every day). So daily Airflow runs never create duplicates.
* Themes are stored in a separate table hackathon_themes (many-to-many).
* Every run is recorded in pipeline_runs.
* Everything happens in ONE transaction: if something fails, nothing is half-written.

Run:  python -m src.loader
"""
import sqlite3
from datetime import datetime, timezone
from pathlib import Path

import pandas as pd

from src.config import (CLEAN_CSV_PATH, DB_PATH, MIN_CLEAN_RECORDS, SCHEMA_PATH,
                        get_logger)

log = get_logger("loader")

COLUMNS = [
    "hackathon_url", "devpost_id", "title", "organizer", "status", "location", "is_online",
    "prize_raw", "prize_amount", "prize_currency", "prize_type", "participants",
    "submission_period_raw", "start_date", "end_date", "duration_days", "time_left_raw",
    "themes", "theme_count", "scraped_at", "loaded_at",
]

UPSERT_SQL = f"""
INSERT INTO hackathons ({", ".join(COLUMNS)})
VALUES ({", ".join("?" for _ in COLUMNS)})
ON CONFLICT(hackathon_url) DO UPDATE SET
    {", ".join(f"{c} = excluded.{c}" for c in COLUMNS if c != "hackathon_url")}
"""


def create_tables(conn, schema_path=SCHEMA_PATH):
    """Run the CREATE TABLE script."""
    conn.executescript(Path(schema_path).read_text(encoding="utf-8"))
    log.info("Schema applied from %s", schema_path)


def _to_python(value):
    """pandas NaN / NA -> None (SQL NULL); numpy numbers -> plain Python numbers."""
    if value is None or pd.isna(value):
        return None
    return value.item() if hasattr(value, "item") else value


def load_to_sqlite(csv_path=CLEAN_CSV_PATH, db_path=DB_PATH, run_label="manual"):
    """Load the clean CSV into SQLite. Returns the total number of rows in the table."""
    df = pd.read_csv(csv_path, dtype={"themes": str})
    df["loaded_at"] = datetime.now(timezone.utc).isoformat(timespec="seconds")
    log.info("Read %d clean rows from %s", len(df), csv_path)

    Path(db_path).parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(db_path)
    try:
        conn.execute("PRAGMA foreign_keys = ON")
        create_tables(conn)
        existing = {row[0] for row in conn.execute("SELECT hackathon_url FROM hackathons")}

        with conn:  # transaction: commit on success, rollback on error
            rows = [tuple(_to_python(v) for v in rec)
                    for rec in df[COLUMNS].itertuples(index=False, name=None)]
            conn.executemany(UPSERT_SQL, rows)

            # rebuild themes for the hackathons from this run
            ids = dict(conn.execute("SELECT hackathon_url, id FROM hackathons"))
            theme_rows = []
            for url, themes in zip(df["hackathon_url"], df["themes"].fillna("")):
                hid = ids[url]
                conn.execute("DELETE FROM hackathon_themes WHERE hackathon_id = ?", (hid,))
                theme_rows += [(hid, t.strip()) for t in themes.split(";") if t.strip()]
            conn.executemany("INSERT OR IGNORE INTO hackathon_themes VALUES (?, ?)", theme_rows)

            inserted = sum(url not in existing for url in df["hackathon_url"])
            updated = len(df) - inserted
            total = conn.execute("SELECT COUNT(*) FROM hackathons").fetchone()[0]
            conn.execute(
                "INSERT INTO pipeline_runs (airflow_run, started_at, rows_in_file, rows_inserted,"
                " rows_updated, total_rows) VALUES (?, ?, ?, ?, ?, ?)",
                (run_label, df["loaded_at"].iloc[0], len(df), inserted, updated, total),
            )
        log.info("Inserted %d new, updated %d existing, %d theme links", inserted, updated, len(theme_rows))
        log.info("Table 'hackathons' now has %d rows (database: %s)", total, db_path)
        return total
    finally:
        conn.close()


def validate_database(db_path=DB_PATH, min_rows=MIN_CLEAN_RECORDS):
    """Quality checks after loading. Raises an error (task fails) if a check fails."""
    conn = sqlite3.connect(db_path)
    try:
        total = conn.execute("SELECT COUNT(*) FROM hackathons").fetchone()[0]
        dup = conn.execute("SELECT COUNT(*) - COUNT(DISTINCT hackathon_url) FROM hackathons").fetchone()[0]
        no_title = conn.execute("SELECT COUNT(*) FROM hackathons WHERE title IS NULL OR title = ''").fetchone()[0]
        by_status = dict(conn.execute("SELECT status, COUNT(*) FROM hackathons GROUP BY status"))
        top = conn.execute("SELECT title, prize_amount, prize_currency, participants FROM hackathons "
                           "ORDER BY participants DESC LIMIT 3").fetchall()
    finally:
        conn.close()

    log.info("VALIDATION: total=%d, duplicates=%d, empty titles=%d", total, dup, no_title)
    log.info("VALIDATION: rows by status = %s", by_status)
    for row in top:
        log.info("VALIDATION: top by participants -> %s", row)
    if total < min_rows:
        raise ValueError(f"Only {total} rows in database, at least {min_rows} required")
    if dup or no_title:
        raise ValueError("Data quality check failed (duplicates or empty titles)")
    log.info("VALIDATION PASSED: %d rows >= %d", total, min_rows)
    return total


if __name__ == "__main__":
    load_to_sqlite()
    validate_database()
