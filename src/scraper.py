"""Step 1 — SCRAPING.

Collects hackathon cards from https://devpost.com/hackathons with Playwright.

Why we need a real browser:
    The page is a JavaScript application. The HTML that the server sends does
    not contain any hackathon cards; the browser builds them after downloading
    JSON from /api/hackathons?page=N. New pages are requested only when the
    user scrolls down (infinite scroll), 9 hackathons at a time.

How we handle the dynamic content:
    1. open the page and WAIT until the first cards are rendered;
    2. scroll to the bottom in a loop and WAIT until the number of cards grows;
    3. stop when we have enough cards or when nothing new loads 3 times in a row;
    4. read every card from the DOM with one JavaScript call (page.evaluate).

As a safety net we also listen to the network responses the page itself
receives from /api/hackathons. They are used to fill gaps in DOM fields and
as a fallback if Devpost changes its CSS class names.

Run:  python -m src.scraper
"""
import json
import os
import re
import time
from datetime import datetime, timezone
from pathlib import Path

from playwright.sync_api import TimeoutError as PlaywrightTimeoutError
from playwright.sync_api import sync_playwright

from src.config import (BASE_URL, HEADLESS, MAX_SCROLLS, RAW_JSON_PATH,
                        TARGET_RAW_RECORDS, get_logger)

log = get_logger("scraper")

# CSS selector of one hackathon card on the listing page
TILE_SELECTOR = ".hackathon-tile"

# JavaScript executed inside the page. It turns every rendered card into a
# plain dictionary. Missing elements become null instead of crashing.
EXTRACT_CARDS_JS = """
(tileSelector) => {
  const clean = (el) => el ? el.textContent.replace(/\\s+/g, ' ').trim() : null;
  return Array.from(document.querySelectorAll(tileSelector)).map((tile) => {
    const pick = (sel) => clean(tile.querySelector(sel));
    const link = tile.querySelector('a[href]');

    // location block is the info row that has a globe / map-marker icon
    let location = null;
    tile.querySelectorAll('.info-with-icon').forEach((row) => {
      const icon = row.querySelector('i');
      const cls = icon ? icon.className : '';
      if (!location && (cls.includes('globe') || cls.includes('map'))) {
        location = clean(row.querySelector('.info') || row);
      }
    });

    return {
      title: pick('h3'),
      url: link ? link.href : null,
      organizer: pick('.host-label'),
      prize: pick('.prize-amount'),
      participants: pick('.participants strong') || pick('.participants'),
      submission_period: pick('.submission-period'),
      time_left: pick('.status-label'),
      location: location,
      themes: Array.from(tile.querySelectorAll('.theme-label')).map(clean).filter(Boolean),
      tile_classes: tile.className || '',
    };
  });
}
"""


def _normalize_url(url):
    """Drop tracking parameters and the trailing slash so URLs can be compared."""
    if not url:
        return None
    return url.split("?")[0].split("#")[0].rstrip("/")


def _api_item_to_record(item):
    """Convert one JSON object from /api/hackathons into our raw record format."""
    prize_html = item.get("prize_amount") or ""
    location = (item.get("displayed_location") or {}).get("location")
    return {
        "title": item.get("title"),
        "url": item.get("url"),
        "organizer": item.get("organization_name"),
        "prize": re.sub(r"<[^>]+>", "", prize_html) or None,   # remove the <span> tag
        "participants": item.get("registrations_count"),
        "submission_period": item.get("submission_period_dates"),
        "time_left": item.get("time_left_to_submission"),
        "location": location,
        "themes": [t.get("name") for t in item.get("themes") or [] if t.get("name")],
        "tile_classes": item.get("open_state") or "",
        "devpost_id": item.get("id"),
        "cash_prizes_count": (item.get("prizes_counts") or {}).get("cash"),
    }


def _merge_dom_with_api(dom_records, api_items):
    """Fill empty DOM fields with values from the captured API responses."""
    merged = []
    for rec in dom_records:
        api = api_items.get(_normalize_url(rec.get("url")))
        if api:
            api_rec = _api_item_to_record(api)
            for key, value in api_rec.items():
                if rec.get(key) in (None, "", []):
                    rec[key] = value
            rec["devpost_id"] = api_rec["devpost_id"]
            rec["cash_prizes_count"] = api_rec["cash_prizes_count"]
        merged.append(rec)
    return merged


def _scroll_like_a_user(page):
    """Scroll the way a person does, so the page's infinite-scroll code notices it.

    After new cards load, the browser often stays exactly at the bottom, so another
    "scroll to bottom" changes nothing and fires no scroll event. So we first move UP
    a little, pause, then go down to the last card and the bottom in separate steps.
    """
    page.evaluate("window.scrollBy(0, -800)")
    page.wait_for_timeout(300)
    try:
        page.locator(TILE_SELECTOR).last.scroll_into_view_if_needed(timeout=3_000)
    except Exception:
        pass
    page.wait_for_timeout(300)
    page.evaluate("window.scrollTo(0, document.body.scrollHeight)")
    page.wait_for_timeout(300)
    page.mouse.wheel(0, 1_200)
    page.evaluate("window.dispatchEvent(new Event('scroll'))")


# JavaScript run inside the page: the same request the page makes when it loads more cards
FETCH_PAGE_JS = """
async ([pageNo, statuses]) => {
  const qs = new URLSearchParams();
  qs.set('page', pageNo);
  statuses.forEach((s) => qs.append('status[]', s));
  const resp = await fetch('/api/hackathons?' + qs.toString(), {headers: {Accept: 'application/json'}});
  return resp.ok ? (await resp.json()).hackathons.length : -1;
}
"""


def _fetch_more_pages(page, api_items, target, max_pages=60):
    """Ask the page for more /api/hackathons pages until we have `target` items."""
    statuses = ["open", "upcoming", "ended"]
    log.info("Only %d hackathons so far; requesting more pages (statuses: %s)",
             len(api_items), ", ".join(statuses))
    for page_no in range(1, max_pages + 1):
        if len(api_items) >= target:
            break
        try:
            got = page.evaluate(FETCH_PAGE_JS, [page_no, statuses])
        except Exception as exc:
            log.warning("API page %d failed: %s", page_no, exc)
            break
        page.wait_for_timeout(300)  # let the response listener store the items
        if got <= 0:
            log.info("API page %d returned nothing, stopping", page_no)
            break
        if page_no % 5 == 0:
            log.info("API page %d: %d hackathons collected", page_no, len(api_items))
        time.sleep(0.8)  # be polite to the server
    log.info("After pagination: %d hackathons", len(api_items))


def _accept_cookies(page):
    """Close the cookie banner if it appears (it can cover the page)."""
    for name in ("Accept", "Accept all", "I agree", "Got it"):
        try:
            page.get_by_role("button", name=name).first.click(timeout=1500)
            log.info("Cookie banner closed (%s)", name)
            return
        except Exception:
            continue


def scrape_hackathons(output_path=RAW_JSON_PATH, target=TARGET_RAW_RECORDS,
                      max_scrolls=MAX_SCROLLS, headless=HEADLESS, url=BASE_URL):
    """Scrape hackathon cards and save them to a JSON file. Returns the file path."""
    output_path = Path(output_path)
    output_path.parent.mkdir(parents=True, exist_ok=True)
    api_items = {}  # url -> JSON object captured from the network

    def on_response(response):
        if "/api/hackathons" in response.url and response.status == 200:
            try:
                for item in response.json().get("hackathons", []):
                    api_items[_normalize_url(item.get("url"))] = item
            except Exception:  # not JSON or unexpected structure
                pass

    log.info("Starting browser (headless=%s), target=%d cards", headless, target)
    with sync_playwright() as p:
        # BROWSER_CHANNEL=chrome lets you use the Google Chrome already installed on your PC
        channel = os.environ.get("BROWSER_CHANNEL") or None
        browser = p.chromium.launch(headless=headless, channel=channel)
        context = browser.new_context(
            viewport={"width": 1366, "height": 900},
            locale="en-US",
            user_agent=("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
                        "(KHTML, like Gecko) Chrome/131.0 Safari/537.36"),
        )
        page = context.new_page()
        page.on("response", on_response)

        log.info("Opening %s", url)
        page.goto(url, wait_until="domcontentloaded", timeout=60_000)
        _accept_cookies(page)

        dom_ok = True
        try:
            page.wait_for_selector(TILE_SELECTOR, timeout=30_000)
        except PlaywrightTimeoutError:
            dom_ok = False
            log.warning("No '%s' cards appeared; will rely on captured API data", TILE_SELECTOR)

        # ---- infinite scroll loop ----
        page.mouse.move(683, 450)  # wheel events go to the element under the mouse
        stale_rounds = 0
        for i in range(1, max_scrolls + 1):
            count = page.locator(TILE_SELECTOR).count() if dom_ok else len(api_items)
            if count >= target:
                log.info("Target reached: %d cards", count)
                break
            _scroll_like_a_user(page)
            try:
                if dom_ok:
                    # wait until the browser has rendered MORE cards than before
                    page.wait_for_function(
                        "([sel, n]) => document.querySelectorAll(sel).length > n",
                        arg=[TILE_SELECTOR, count], timeout=12_000,
                    )
                else:
                    page.wait_for_timeout(3_000)
                stale_rounds = 0
            except PlaywrightTimeoutError:
                stale_rounds += 1
                log.warning("Scroll %d: no new cards (stale %d/3)", i, stale_rounds)
                if stale_rounds >= 3:
                    log.info("Nothing new is loading, stopping scroll")
                    break
            if i % 5 == 0:
                log.info("Scroll %d: %d cards on page", i, count)
            time.sleep(0.7)  # be polite to the server

        dom_records = page.evaluate(EXTRACT_CARDS_JS, TILE_SELECTOR) if dom_ok else []
        dom_records = [r for r in dom_records if r.get("title")]
        log.info("DOM cards extracted: %d | API items captured: %d", len(dom_records), len(api_items))

        # ---- pagination fallback ----
        # The listing shows only OPEN hackathons by default (a few dozen) and the
        # scroll can stop early. If we still have too few, the browser requests the
        # next pages of the same endpoint the page itself uses, with the statuses
        # open + upcoming + ended. The on_response listener captures them.
        if max(len(dom_records), len(api_items)) < target:
            _fetch_more_pages(page, api_items, target)
        browser.close()

    if len(dom_records) >= 5:
        records = _merge_dom_with_api(dom_records, api_items)
        dom_urls = {_normalize_url(r.get("url")) for r in records}
        extra = [_api_item_to_record(item) for key, item in api_items.items() if key not in dom_urls]
        records += extra
        source = "dom" if not extra else "dom+api_pagination"
        log.info("Records from DOM: %d, extra from API pages: %d", len(records) - len(extra), len(extra))
    else:
        # CSS classes probably changed — use the JSON the page itself loaded
        records = [_api_item_to_record(item) for item in api_items.values()]
        source = "network_fallback"
        log.warning("Using network fallback (%d records)", len(records))

    if not records:
        raise RuntimeError("Scraper collected 0 records — page structure may have changed")

    payload = {
        "source_url": url,
        "scraped_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "extraction_method": source,
        "record_count": len(records),
        "records": records,
    }
    output_path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    log.info("Saved %d raw records to %s", len(records), output_path)
    return str(output_path)


if __name__ == "__main__":
    scrape_hackathons()
