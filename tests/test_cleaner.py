"""Unit tests for the cleaning functions.   Run:  python -m pytest -q"""
import json
import sqlite3
from datetime import date

from src.cleaner import (clean_hackathons, derive_status, normalize_text, normalize_url,
                         parse_int, parse_prize, parse_submission_period)
from src.loader import load_to_sqlite, validate_database


def test_parse_prize():
    assert parse_prize("$100,000") == (100000.0, "USD", "cash")
    assert parse_prize("€ 10.000") == (10000.0, "EUR", "cash")
    assert parse_prize("₹50,000") == (50000.0, "INR", "cash")
    assert parse_prize("CA$5,000") == (5000.0, "CAD", "cash")
    assert parse_prize("$0") == (0.0, "USD", "non_cash")
    assert parse_prize("Non-cash prizes") == (0.0, None, "non_cash")
    assert parse_prize(None) == (None, None, "unknown")


def test_parse_submission_period():
    assert parse_submission_period("Oct 30 - Dec 04, 2026") == (date(2026, 10, 30), date(2026, 12, 4))
    assert parse_submission_period("Dec 15 - Jan 10, 2027") == (date(2026, 12, 15), date(2027, 1, 10))
    assert parse_submission_period("Dec 28, 2025 - Jan 05, 2026") == (date(2025, 12, 28), date(2026, 1, 5))
    assert parse_submission_period("Dec 05 - 07, 2025") == (date(2025, 12, 5), date(2025, 12, 7))
    assert parse_submission_period("Nov 12, 2026") == (date(2026, 11, 12), date(2026, 11, 12))
    assert parse_submission_period("garbage") == (None, None)


def test_small_helpers():
    assert normalize_text("  Hello \n  World ") == "Hello World"
    assert normalize_text("N/A") is None
    assert normalize_url("https://X.devpost.com/?ref_feature=challenge") == "https://x.devpost.com"
    assert parse_int("22,325 participants") == 22325
    assert parse_int(None) is None
    assert derive_status("hackathon-tile ended", None, None) == "ended"
    assert derive_status("", "3 days left", None) == "open"


def test_end_to_end_small(tmp_path):
    raw = {"scraped_at": "2026-12-01T10:00:00+00:00", "extraction_method": "dom", "records": [
        {"title": " AI  Hack ", "url": "https://ai.devpost.com/?ref=x", "organizer": "Org",
         "prize": "$1,000", "participants": "120", "submission_period": "Nov 01 - Nov 30, 2026",
         "time_left": "Ended", "location": "Online", "themes": ["Machine Learning/AI", "Web"],
         "tile_classes": "hackathon-tile ended"},
        {"title": "AI Hack", "url": "https://ai.devpost.com/", "organizer": "Org"},   # duplicate
        {"title": None, "url": "https://empty.devpost.com/"},                          # no title
        {"title": "Web3 Jam", "url": "https://web3.devpost.com/", "organizer": None,
         "prize": None, "participants": None, "submission_period": "Dec 10 - 12, 2026",
         "time_left": "Starts in 9 days", "location": "Almaty, Kazakhstan", "themes": []},
    ]}
    raw_path = tmp_path / "raw.json"
    raw_path.write_text(json.dumps(raw), encoding="utf-8")
    csv_path = clean_hackathons(raw_path, tmp_path / "clean.csv")
    db = tmp_path / "test.db"
    assert load_to_sqlite(csv_path, db) == 2
    assert load_to_sqlite(csv_path, db) == 2          # second run: upsert, no duplicates
    assert validate_database(db, min_rows=2) == 2
    con = sqlite3.connect(db)
    row = con.execute("SELECT title, organizer, prize_amount, status, is_online FROM hackathons "
                      "WHERE title = 'Web3 Jam'").fetchone()
    assert row == ("Web3 Jam", "Unknown", None, "upcoming", 0)
    assert con.execute("SELECT COUNT(*) FROM hackathon_themes").fetchone()[0] == 2
    assert con.execute("SELECT COUNT(*) FROM pipeline_runs").fetchone()[0] == 2
