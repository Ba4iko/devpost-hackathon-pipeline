"""Shared configuration for the Devpost hackathon pipeline.

All paths are computed relative to the project root, so the code works the
same way locally (VS Code), inside Docker and inside Airflow.
The root can be overridden with the PROJECT_DIR environment variable.
"""
import logging
import os
from pathlib import Path

PROJECT_DIR = Path(os.environ.get("PROJECT_DIR", Path(__file__).resolve().parent.parent))

DATA_DIR = PROJECT_DIR / "data"
RAW_JSON_PATH = DATA_DIR / "raw_hackathons.json"      # output of scraper.py
CLEAN_CSV_PATH = DATA_DIR / "clean_hackathons.csv"    # output of cleaner.py
DB_PATH = DATA_DIR / "output.db"                      # SQLite database (loader.py)
SCHEMA_PATH = PROJECT_DIR / "sql" / "schema.sql"      # table creation script

# Scraping settings
BASE_URL = "https://devpost.com/hackathons"
TARGET_RAW_RECORDS = int(os.environ.get("TARGET_RAW_RECORDS", 320))  # collect extra, some rows get dropped
MAX_SCROLLS = int(os.environ.get("MAX_SCROLLS", 80))
HEADLESS = os.environ.get("HEADLESS", "true").lower() != "false"

# Quality gate: the assignment requires at least 200 clean records
MIN_CLEAN_RECORDS = 200


def get_logger(name: str) -> logging.Logger:
    """Return a logger that prints to stdout.

    Inside Airflow these messages appear in the task log, which is how we
    prove that every step of the pipeline ran.
    """
    # Airflow already configures the root logger (it writes into the task log).
    # When we run the scripts by hand, nothing is configured, so we add a simple
    # console format. This avoids printing every line twice inside Airflow.
    if not logging.getLogger().handlers:
        logging.basicConfig(
            level=logging.INFO,
            format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
        )
    logger = logging.getLogger(name)
    logger.setLevel(logging.INFO)
    return logger
