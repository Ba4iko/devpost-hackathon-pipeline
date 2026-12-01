-- Example queries to show the table during the defense
-- Run:  sqlite3 data/output.db < sql/queries.sql     (or open output.db with the VS Code "SQLite Viewer" extension)
.headers on
.mode column

-- 1. How many hackathons and by status
SELECT status, COUNT(*) AS hackathons FROM hackathons GROUP BY status ORDER BY hackathons DESC;

-- 2. First 10 rows
SELECT id, title, organizer, status, prize_amount, prize_currency, participants, start_date, end_date
FROM hackathons LIMIT 10;

-- 3. Top 10 by participants
SELECT title, organizer, participants, prize_amount, prize_currency
FROM hackathons ORDER BY participants DESC LIMIT 10;

-- 4. Biggest USD prize pools
SELECT title, prize_amount FROM hackathons
WHERE prize_currency = 'USD' ORDER BY prize_amount DESC LIMIT 10;

-- 5. Most popular themes (uses the many-to-many table)
SELECT theme, COUNT(*) AS hackathons, ROUND(AVG(h.participants)) AS avg_participants
FROM hackathon_themes t JOIN hackathons h ON h.id = t.hackathon_id
GROUP BY theme ORDER BY hackathons DESC LIMIT 10;

-- 6. Online vs in-person
SELECT CASE is_online WHEN 1 THEN 'Online' ELSE 'In-person' END AS format, COUNT(*) AS n
FROM hackathons GROUP BY is_online;

-- 7. Prize types and currencies
SELECT prize_type, prize_currency, COUNT(*) AS n FROM hackathons GROUP BY prize_type, prize_currency ORDER BY n DESC;

-- 8. Open hackathons with the nearest deadline
SELECT title, end_date, time_left_raw FROM hackathons
WHERE status = 'open' AND end_date IS NOT NULL ORDER BY end_date LIMIT 10;

-- 9. History of pipeline runs (one row per Airflow run)
SELECT * FROM pipeline_runs ORDER BY run_id DESC;
