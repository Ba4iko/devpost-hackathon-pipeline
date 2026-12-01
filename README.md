# Hackathon Data Pipeline from Devpost

Final project — *Data Collection and Preparation*
Team: **Kosherbay Batyrkhan, Akhmetova Amina, Kyzaybay Balausa, Talgat Tastemir**

A mini data pipeline **"from website to database"**:

```
devpost.com/hackathons ──► scraper.py ──► cleaner.py ──► loader.py ──► data/output.db
   (JavaScript, infinite      Playwright     pandas         SQLite3         ▲
    scroll)                                                                 │
                    Apache Airflow DAG (@daily, retries, logging) ──────────┘
```

## 1. Website description

**URL:** https://devpost.com/hackathons — the largest catalogue of online and in-person hackathons.

**Why it is dynamic:** the HTML returned by the server has **no hackathon cards**. The page is a
JavaScript application: after loading, the browser requests `/api/hackathons?page=N` (9 hackathons
per request) and builds the cards. More cards are requested **only when the user scrolls down**
(infinite scroll). A plain `requests` + BeautifulSoup scraper gets an empty list, so we use a real
browser (Playwright).

**Collected fields (per hackathon):** title, URL, organizer, prize (amount + currency + type),
number of participants, submission period (start date, deadline), status (open / upcoming / ended),
location (online / city), themes (e.g. *Machine Learning/AI*, *Blockchain*, *Fintech*).

## 2. Project structure

```
project/
│ README.md               ← this file
│ requirements.txt        ← Python packages
│ airflow_dag.py          ← Airflow DAG: scrape >> clean >> load >> validate
│ run_pipeline.py         ← run all steps once without Airflow
│ Dockerfile              ← Airflow 2.10.5 + Playwright/Chromium image
│ docker-compose.yml      ← starts Airflow at http://localhost:8080
├── src/
│   ├── config.py         ← paths, settings, logger
│   ├── scraper.py        ← Step 1: Playwright scraping (infinite scroll)
│   ├── cleaner.py        ← Step 2: cleaning & preprocessing (pandas)
│   └── loader.py         ← Step 3: SQLite loading (UPSERT) + validation
├── sql/
│   ├── schema.sql        ← TABLE CREATION SCRIPT (schema of output.db)
│   └── queries.sql       ← example queries for the demo
├── tests/test_cleaner.py ← unit tests (pytest)
├── data/                 ← raw_hackathons.json, clean_hackathons.csv, output.db
└── airflow_logs/         ← Airflow task logs (proof of a successful run)
```

## 3. How to run the scraping (locally, VS Code)

Requires Python 3.10+.

```bash
python -m venv .venv
# Windows:  .venv\Scripts\activate        macOS/Linux:  source .venv/bin/activate
pip install -r requirements.txt
playwright install chromium

python -m src.scraper          # Step 1 -> data/raw_hackathons.json
python -m src.cleaner          # Step 2 -> data/clean_hackathons.csv
python -m src.loader           # Step 3 -> data/output.db (+ validation)

# or everything at once:
python run_pipeline.py
```

Useful options (environment variables):

| Variable | Default | Meaning |
|---|---|---|
| `HEADLESS=false` | `true` | show the browser window (good for the live demo) |
| `TARGET_RAW_RECORDS` | `320` | how many cards to load before stopping |
| `MAX_SCROLLS` | `80` | safety limit for the scroll loop |
| `BROWSER_CHANNEL=chrome` | – | use the Google Chrome installed on your PC instead of Playwright's Chromium |

Windows PowerShell example: `$env:HEADLESS="false"; python -m src.scraper`

Run the tests: `python -m pytest -q`

## 4. How to run Airflow

Airflow does not run natively on Windows, so we run it in **Docker** (Docker Desktop must be running).

```bash
docker compose up --build        # first build takes ~5–10 min
```

1. Open **http://localhost:8080**. Login: `admin`. Password — run:
   `docker exec devpost_airflow cat /opt/airflow/standalone_admin_password.txt`
2. Find the DAG **`devpost_hackathons_pipeline`**, switch it **On**, press ▶ **Trigger DAG**.
3. Open *Grid* view → all 4 tasks should become green:
   `scrape_hackathons → clean_hackathons → load_to_sqlite → validate_data`.
4. Click a task → **Logs** to see what it did. Logs are also saved to `airflow_logs/`.
5. `data/output.db` appears in the project folder (it is mounted into the container).

Stop: `Ctrl+C`, then `docker compose down`.
*(Linux only: run `echo "AIRFLOW_UID=$(id -u)" > .env` once before the first start.)*

**DAG settings:** `schedule="@daily"` (once per 24 h), `catchup=False`, `max_active_runs=1`,
`retries=2`, `retry_delay=5 min`, `execution_timeout=30 min`. Tasks pass file paths with **XCom**.

*Alternative without Docker (WSL2 / Linux / macOS):*
```bash
pip install "apache-airflow==2.10.5" --constraint \
  "https://raw.githubusercontent.com/apache/airflow/constraints-2.10.5/constraints-3.11.txt"
pip install -r requirements.txt && playwright install --with-deps chromium
export AIRFLOW__CORE__DAGS_FOLDER=$(pwd) AIRFLOW__CORE__LOAD_EXAMPLES=false
airflow standalone
```

## 5. Expected output

* `data/raw_hackathons.json` — ~320 raw cards with metadata (`scraped_at`, `extraction_method`)
* `data/clean_hackathons.csv` — **≥ 200** clean rows, 20 columns
* `data/output.db` — SQLite database with 3 tables:

| Table | Content |
|---|---|
| `hackathons` | one row per hackathon (schema in `sql/schema.sql`), `hackathon_url` is UNIQUE |
| `hackathon_themes` | hackathon ↔ theme (many-to-many) |
| `pipeline_runs` | one row per run: rows inserted / updated / total |

Main table columns: `id, hackathon_url, devpost_id, title, organizer, status, location, is_online,
prize_raw, prize_amount, prize_currency, prize_type, participants, submission_period_raw,
start_date, end_date, duration_days, time_left_raw, themes, theme_count, scraped_at, loaded_at`.

Log of a successful run ends with:
```
[INFO] loader: VALIDATION PASSED: 3xx rows >= 200
PIPELINE FINISHED SUCCESSFULLY: 3xx hackathons in the database
```

Look at the data: `sqlite3 data/output.db < sql/queries.sql`
or open `output.db` in VS Code with the **SQLite Viewer** extension.

## 6. Cleaning rules (short)

| Problem | Example | Solution |
|---|---|---|
| Messy text | `"  AI \n Hack "` | Unicode NFKC, collapse spaces, strip |
| Tracking params in links | `...devpost.com/?ref_feature=challenge` | cut query string, lowercase |
| Missing title / URL | — | row dropped (cannot identify it) |
| Missing organizer / location | `None` | filled with `"Unknown"` |
| Missing participants / prize | `None` | kept as `NULL` (we never invent numbers) |
| Duplicates | same card rendered twice | drop by URL, then by (title, organizer) |
| Prize formats | `$100,000`, `€10.000`, `₹50,000`, `$0` | → `prize_amount` (REAL) + `prize_currency` (ISO) + `prize_type` (cash / non_cash / unknown) |
| Participants | `"22,325"` | → INTEGER |
| Dates | `Oct 30 - Dec 04, 2026`, `Dec 15 - Jan 10, 2027` | → `start_date`, `end_date` (ISO), `duration_days` |
| Themes | list of labels | sorted unique list, `theme_count`, separate table |

## 7. Robustness

* Waits for elements (`wait_for_selector`, `wait_for_function`) instead of fixed sleeps.
* Scroll loop stops when the target is reached or when nothing new loads 3 times in a row.
* Captures the page's own `/api/hackathons` network responses: used to fill empty fields and as a
  **fallback** if Devpost renames its CSS classes.
* UPSERT on `hackathon_url` → daily runs update rows instead of duplicating them.
* One SQLite transaction per load; `validate_data` task fails the run if there are < 200 rows,
  duplicates or empty titles.

*Data is collected for educational purposes only, at a low request rate.*
