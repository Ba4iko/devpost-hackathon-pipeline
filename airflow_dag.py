"""Apache Airflow DAG: Devpost hackathons  scrape -> clean -> load -> validate.

* Runs once per day (@daily) — never more often than every 24 hours.
* catchup=False: Airflow does not try to "catch up" missed past days.
* max_active_runs=1: two runs never write to the SQLite file at the same time.
* retries=2 with a 5-minute delay: if Devpost is slow or the network fails,
  the task is retried automatically before it is marked as failed.
* Each task logs what it did (record counts, missing values, duplicates ...),
  and the file paths are passed between tasks through XCom.
"""
import logging
import os
import sys
from datetime import datetime, timedelta
from pathlib import Path

from airflow import DAG

try:  # Airflow 3.x
    from airflow.providers.standard.operators.python import PythonOperator
except ImportError:  # Airflow 2.x
    from airflow.operators.python import PythonOperator

# Make "src" importable no matter where Airflow parses this file from
PROJECT_DIR = Path(os.environ.get("PROJECT_DIR", Path(__file__).resolve().parent))
sys.path.insert(0, str(PROJECT_DIR))

log = logging.getLogger("devpost_dag")


def scrape_task(**context):
    from src.scraper import scrape_hackathons
    log.info("=== STEP 1/4: SCRAPING devpost.com/hackathons (run %s) ===", context["run_id"])
    path = scrape_hackathons()
    return path  # -> XCom


def clean_task(**context):
    from src.cleaner import clean_hackathons
    raw_path = context["ti"].xcom_pull(task_ids="scrape_hackathons")
    log.info("=== STEP 2/4: CLEANING %s ===", raw_path)
    return clean_hackathons(input_path=raw_path)


def load_task(**context):
    from src.loader import load_to_sqlite
    csv_path = context["ti"].xcom_pull(task_ids="clean_hackathons")
    log.info("=== STEP 3/4: LOADING %s into SQLite ===", csv_path)
    return load_to_sqlite(csv_path=csv_path, run_label=context["run_id"])


def validate_task(**context):
    from src.loader import validate_database
    log.info("=== STEP 4/4: VALIDATING data/output.db ===")
    total = validate_database()
    log.info("PIPELINE FINISHED SUCCESSFULLY: %d hackathons in the database", total)
    return total


default_args = {
    "owner": "team_devpost",
    "retries": 2,
    "retry_delay": timedelta(minutes=5),
    "execution_timeout": timedelta(minutes=30),
}

with DAG(
    dag_id="devpost_hackathons_pipeline",
    description="Scrape Devpost hackathons, clean them and load into SQLite",
    default_args=default_args,
    start_date=datetime(2026, 11, 1),
    schedule="@daily",
    catchup=False,
    max_active_runs=1,
    tags=["scraping", "playwright", "sqlite", "final_project"],
) as dag:
    scrape = PythonOperator(task_id="scrape_hackathons", python_callable=scrape_task)
    clean = PythonOperator(task_id="clean_hackathons", python_callable=clean_task)
    load = PythonOperator(task_id="load_to_sqlite", python_callable=load_task)
    validate = PythonOperator(task_id="validate_data", python_callable=validate_task)

    scrape >> clean >> load >> validate
