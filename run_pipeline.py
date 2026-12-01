"""Run the whole pipeline once without Airflow (handy for testing in VS Code).

    python run_pipeline.py            # scrape + clean + load + validate
    python run_pipeline.py --skip-scrape   # reuse data/raw_hackathons.json
"""
import argparse

from src.cleaner import clean_hackathons
from src.loader import load_to_sqlite, validate_database
from src.scraper import scrape_hackathons

if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--skip-scrape", action="store_true", help="use the existing raw JSON")
    args = parser.parse_args()

    if not args.skip_scrape:
        scrape_hackathons()
    clean_hackathons()
    load_to_sqlite(run_label="manual")
    validate_database()
