"""Step 2 — CLEANING & PREPROCESSING.

Reads data/raw_hackathons.json and writes data/clean_hackathons.csv.

Cleaning steps (in this order):
    1. Normalize text      — Unicode NFKC, collapse spaces, strip, fix empty strings
    2. Normalize URLs      — remove ?ref=... tracking params and trailing "/"
    3. Missing values      — drop rows without title/url (they are useless),
                             fill organizer/location with "Unknown",
                             keep unknown numbers as NULL (we never invent numbers)
    4. Remove duplicates   — same URL, then same (title, organizer)
    5. Type conversions    — prize text  -> amount (float) + currency (ISO code) + type
                             "22,325"    -> 22325 (integer)
                             "Oct 30 - Dec 04, 2026" -> start_date, end_date (ISO dates)
    6. Derived features    — status, is_online, duration_days, theme_count

Run:  python -m src.cleaner
"""
import json
import re
import unicodedata
from datetime import date, datetime, timezone
from pathlib import Path

import pandas as pd

from src.config import CLEAN_CSV_PATH, RAW_JSON_PATH, get_logger

log = get_logger("cleaner")

# Currency symbols / codes seen on Devpost -> ISO 4217 code
CURRENCY_MAP = {
    "CA$": "CAD", "C$": "CAD", "A$": "AUD", "AU$": "AUD", "US$": "USD", "HK$": "HKD",
    "S$": "SGD", "NZ$": "NZD", "R$": "BRL",
    "$": "USD", "€": "EUR", "£": "GBP", "₹": "INR", "¥": "JPY", "₩": "KRW",
    "₦": "NGN", "₺": "TRY", "₽": "RUB", "₸": "KZT", "₱": "PHP", "zł": "PLN",
}
ISO_CODES = {"USD", "EUR", "GBP", "INR", "JPY", "CAD", "AUD", "CHF", "SGD", "KZT",
             "BRL", "MXN", "NGN", "KRW", "CNY", "PLN", "TRY", "RUB", "HKD", "NZD", "PHP"}

MONTHS = {m: i for i, m in enumerate(
    ["jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec"], start=1)}

FINAL_COLUMNS = [
    "hackathon_url", "devpost_id", "title", "organizer", "status", "location", "is_online",
    "prize_raw", "prize_amount", "prize_currency", "prize_type", "participants",
    "submission_period_raw", "start_date", "end_date", "duration_days", "time_left_raw",
    "themes", "theme_count", "scraped_at",
]


# ---------------------------------------------------------------- text helpers
def normalize_text(value):
    """'  Hello\\n  World ' -> 'Hello World'; '' / 'N/A' -> None."""
    if value is None or (isinstance(value, float) and pd.isna(value)):
        return None
    text = unicodedata.normalize("NFKC", str(value))
    text = re.sub(r"\s+", " ", text).strip()
    return None if text.lower() in {"", "n/a", "na", "none", "null", "-"} else text


def normalize_url(url):
    url = normalize_text(url)
    if not url:
        return None
    url = url.split("?")[0].split("#")[0].rstrip("/")
    if url.startswith("//"):
        url = "https:" + url
    return url.lower()


# ---------------------------------------------------------------- prize
def parse_prize(text):
    """Split a prize string into (amount, currency, prize_type).

    '$100,000'      -> (100000.0, 'USD', 'cash')
    '€ 10.000'      -> (10000.0, 'EUR', 'cash')
    '₹50,000'       -> (50000.0, 'INR', 'cash')
    '$0'            -> (0.0, 'USD', 'non_cash')
    'Non-cash'      -> (0.0, None, 'non_cash')
    None            -> (None, None, 'unknown')
    """
    text = normalize_text(text)
    if not text:
        return None, None, "unknown"
    if re.search(r"non[- ]?cash|swag|merch", text, re.I):
        return 0.0, None, "non_cash"

    currency = None
    for symbol in sorted(CURRENCY_MAP, key=len, reverse=True):  # longest first: 'CA$' before '$'
        if symbol in text:
            currency = CURRENCY_MAP[symbol]
            break
    if currency is None:
        code = re.search(r"\b([A-Z]{3})\b", text)
        if code and code.group(1) in ISO_CODES:
            currency = code.group(1)

    number = re.search(r"\d[\d,.\s]*", text)
    if not number:
        return None, currency, "unknown"
    digits = number.group(0).strip().replace(" ", "")
    # '10.000' (European thousands) vs '1.5' (decimal): treat '.' + exactly 3 digits as thousands
    if re.fullmatch(r"\d{1,3}(\.\d{3})+", digits):
        digits = digits.replace(".", "")
    digits = digits.replace(",", "")
    try:
        amount = float(digits)
    except ValueError:
        return None, currency, "unknown"
    multiplier = re.search(r"\d\s*([kKmM])\b", text)
    if multiplier:
        amount *= 1_000 if multiplier.group(1).lower() == "k" else 1_000_000
    return amount, currency, ("cash" if amount > 0 else "non_cash")


# ---------------------------------------------------------------- participants
def parse_int(value):
    """'22,325 participants' -> 22325; None -> None."""
    if value is None or (isinstance(value, float) and pd.isna(value)):
        return None
    if isinstance(value, (int, float)):
        return int(value)
    digits = re.sub(r"[^\d]", "", str(value))
    return int(digits) if digits else None


# ---------------------------------------------------------------- dates
_DATE_PART = r"([A-Za-z]{3})[a-z]*\.?\s+(\d{1,2})(?:,\s*(\d{4}))?"


def _make_date(year, month_name, day):
    return date(int(year), MONTHS[month_name.lower()[:3]], int(day))


def parse_submission_period(text):
    """Turn Devpost's period text into (start_date, end_date).

    'Oct 30 - Dec 04, 2026'          -> (2026-10-30, 2026-12-04)
    'Dec 15 - Jan 10, 2027'          -> (2026-12-15, 2027-01-10)   (crosses New Year)
    'Dec 28, 2025 - Jan 05, 2026'    -> (2025-12-28, 2026-01-05)
    'Dec 05 - 07, 2025'              -> (2025-12-05, 2025-12-07)
    'Nov 12, 2026'                   -> (2026-11-12, 2026-11-12)
    """
    text = normalize_text(text)
    if not text:
        return None, None
    text = text.replace("–", "-").replace("—", "-")
    try:
        # Mon DD[, YYYY] - Mon DD, YYYY
        m = re.fullmatch(_DATE_PART + r"\s*-\s*" + _DATE_PART, text)
        if m:
            m1, d1, y1, m2, d2, y2 = m.groups()
            if not y2:
                return None, None
            end = _make_date(y2, m2, d2)
            start_year = y1 or (int(y2) - 1 if MONTHS[m1.lower()[:3]] > end.month else y2)
            return _make_date(start_year, m1, d1), end
        # Mon DD - DD, YYYY  (same month)
        m = re.fullmatch(r"([A-Za-z]{3})[a-z]*\.?\s+(\d{1,2})\s*-\s*(\d{1,2}),\s*(\d{4})", text)
        if m:
            mon, d1, d2, year = m.groups()
            return _make_date(year, mon, d1), _make_date(year, mon, d2)
        # Mon DD, YYYY (single day)
        m = re.fullmatch(_DATE_PART, text)
        if m and m.group(3):
            d = _make_date(m.group(3), m.group(1), m.group(2))
            return d, d
    except (KeyError, ValueError):
        pass
    return None, None


# ---------------------------------------------------------------- status
def derive_status(tile_classes, time_left, end_date, today=None):
    """open / upcoming / ended, taken from the card CSS class, label or dates."""
    classes = (normalize_text(tile_classes) or "").lower().split()
    for status in ("open", "upcoming", "ended"):
        if status in classes:
            return status
    label = (normalize_text(time_left) or "").lower()
    if "ended" in label:
        return "ended"
    if "start" in label or "upcoming" in label:
        return "upcoming"
    if "left" in label:
        return "open"
    if end_date is not None:
        return "ended" if end_date < (today or date.today()) else "open"
    return "unknown"


def normalize_themes(themes):
    if not isinstance(themes, list):
        themes = [] if themes is None or (isinstance(themes, float) and pd.isna(themes)) \
            else str(themes).split(";")
    cleaned = {normalize_text(t) for t in themes}
    return sorted(t for t in cleaned if t)


# ---------------------------------------------------------------- main step
def clean_hackathons(input_path=RAW_JSON_PATH, output_path=CLEAN_CSV_PATH):
    """Read raw JSON, clean it and save a CSV. Returns the CSV path."""
    payload = json.loads(Path(input_path).read_text(encoding="utf-8"))
    df = pd.DataFrame(payload["records"])
    scraped_at = payload.get("scraped_at") or datetime.now(timezone.utc).isoformat(timespec="seconds")
    log.info("Loaded %d raw records (method=%s)", len(df), payload.get("extraction_method"))

    for col in ["title", "url", "organizer", "prize", "participants", "submission_period",
                "time_left", "location", "themes", "tile_classes", "devpost_id"]:
        if col not in df.columns:
            df[col] = None

    # 1. text normalization
    for col in ["title", "organizer", "prize", "submission_period", "time_left", "location"]:
        df[col] = df[col].map(normalize_text)
    # 2. URL normalization
    df["hackathon_url"] = df["url"].map(normalize_url)

    log.info("Missing values before cleaning:\n%s",
             df[["title", "hackathon_url", "organizer", "prize", "participants",
                 "submission_period", "location"]].isna().sum().to_string())

    # 3a. drop rows without the required fields
    before = len(df)
    df = df.dropna(subset=["title", "hackathon_url"])
    log.info("Dropped %d rows without title or URL", before - len(df))

    # 4. duplicates (infinite scroll can render the same card twice; featured cards repeat)
    before = len(df)
    df = df.drop_duplicates(subset=["hackathon_url"], keep="first")
    title_key = df["title"].str.lower()
    df = df[~pd.DataFrame({"t": title_key, "o": df["organizer"]}).duplicated(keep="first")]
    log.info("Removed %d duplicate rows", before - len(df))

    # 3b. fill categorical gaps with an explicit label
    df["organizer"] = df["organizer"].fillna("Unknown")
    df["location"] = df["location"].fillna("Unknown")

    # 5. type conversions
    prize = df["prize"].map(parse_prize)
    df["prize_amount"] = prize.map(lambda t: t[0]).astype("Float64")
    df["prize_currency"] = prize.map(lambda t: t[1])
    df["prize_type"] = prize.map(lambda t: t[2])
    # API tells us if there are 0 cash prizes -> mark as non-cash
    if "cash_prizes_count" in df.columns:
        no_cash = (df["cash_prizes_count"] == 0) & (df["prize_type"] == "unknown")
        df.loc[no_cash, ["prize_type"]] = "non_cash"
        df.loc[no_cash, "prize_amount"] = 0.0

    df["participants"] = df["participants"].map(parse_int).astype("Int64")
    df.loc[df["participants"] < 0, "participants"] = pd.NA
    df["devpost_id"] = df["devpost_id"].map(parse_int).astype("Int64")

    dates = df["submission_period"].map(parse_submission_period)
    df["start_date"] = pd.to_datetime(dates.map(lambda t: t[0]), errors="coerce")
    df["end_date"] = pd.to_datetime(dates.map(lambda t: t[1]), errors="coerce")
    df["duration_days"] = (df["end_date"] - df["start_date"]).dt.days.astype("Int64")
    df.loc[df["duration_days"] < 0, ["start_date", "end_date", "duration_days"]] = pd.NA

    # 6. derived features
    df["status"] = [derive_status(c, t, e.date() if pd.notna(e) else None)
                    for c, t, e in zip(df["tile_classes"], df["time_left"], df["end_date"])]
    df["is_online"] = df["location"].str.contains("online", case=False, na=False).astype(int)
    theme_lists = df["themes"].map(normalize_themes)
    df["themes"] = theme_lists.map(lambda lst: "; ".join(lst))
    df["theme_count"] = theme_lists.map(len).astype(int)

    df["start_date"] = df["start_date"].dt.strftime("%Y-%m-%d")
    df["end_date"] = df["end_date"].dt.strftime("%Y-%m-%d")
    df = df.rename(columns={"prize": "prize_raw", "submission_period": "submission_period_raw",
                            "time_left": "time_left_raw"})
    df["scraped_at"] = scraped_at
    df = df[FINAL_COLUMNS].reset_index(drop=True)

    log.info("Clean dataset: %d rows x %d columns", *df.shape)
    log.info("Status counts: %s", df["status"].value_counts().to_dict())
    log.info("Prize types: %s", df["prize_type"].value_counts().to_dict())
    log.info("Missing values after cleaning:\n%s",
             df[["organizer", "prize_amount", "participants", "start_date"]].isna().sum().to_string())

    Path(output_path).parent.mkdir(parents=True, exist_ok=True)
    df.to_csv(output_path, index=False, encoding="utf-8")
    log.info("Saved clean data to %s", output_path)
    return str(output_path)


if __name__ == "__main__":
    clean_hackathons()
