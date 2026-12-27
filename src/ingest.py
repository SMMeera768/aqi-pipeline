"""Step 2: download every current AQI reading from data.gov.in and save it raw."""

import json
import logging
import os
import time
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime
from pathlib import Path
from uuid import uuid4

import requests
from dotenv import load_dotenv

RESOURCE_ID = "3b01bcb8-0b14-4abf-b6f2-c1bfd384ba69"
BASE_URL = f"https://api.data.gov.in/resource/{RESOURCE_ID}"
# One request must return everything: the API's record order changes between
# requests, so reading it in several pages repeats some records and misses others.
PAGE_SIZE = 5000
MAX_RETRIES = 3
TIMEOUT_SECONDS = 30
SETTLE_SECONDS = 10
MAX_RETRY_AFTER = 60  # if the API asks for a longer wait, stop instead
KEY_FIELDS = ("station", "pollutant_id", "last_update")
RAW_DIR = Path("data/raw")


logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s %(levelname)s %(message)s"
)

logger = logging.getLogger(__name__)



def retry_after(response) -> int | None:
    """Seconds the API asks us to wait, or None if it doesn't say so clearly."""

    value = response.headers.get("Retry-After", "")

    if value.isascii() and value.isdigit():
        return int(value)

    try:
        when = parsedate_to_datetime(value)
    except ValueError:
        return None

    if when.tzinfo is None:
        when = when.replace(tzinfo=timezone.utc)

    return max(0, round((when - datetime.now(timezone.utc)).total_seconds()))


def fetch_page(api_key: str, offset: int) -> dict:
    """Fetch one page. Retry network errors, 5xx and 429; fail at once on other 4xx."""

    params = {
        "api-key": api_key,
        "format": "json",
        "limit": PAGE_SIZE,
        "offset": offset
    }

    last_error = None

    for attempt in range(1, MAX_RETRIES + 1):
        wait = 2 ** attempt

        try:
            response = requests.get(
                BASE_URL,
                params=params,
                headers={
                   "User-Agent": "AQI-Pipeline/1.0",
                   "Accept": "application/json"
                },
                timeout=TIMEOUT_SECONDS
            )

        except (requests.ConnectionError, requests.Timeout) as error:
            last_error = type(error).__name__

        else:
            if response.status_code == 429:
                last_error = "too many requests (HTTP 429)"
                asked = retry_after(response)

                if asked is not None:
                    wait = asked

                if wait > MAX_RETRY_AFTER:
                    raise RuntimeError(
                        f"API request failed: HTTP 429, and the API asks to "
                        f"wait {wait} seconds. Try again later"
                    )

            elif response.status_code < 500:
                if 400 <= response.status_code < 500:
                    raise RuntimeError(
                        f"API request failed: HTTP {response.status_code}"
                    )
                response.raise_for_status()
                return response.json()

            else:
                last_error = f"server error {response.status_code}"

        logger.warning(
            "Attempt %d/%d failed at offset %d: %s",
            attempt, MAX_RETRIES, offset, last_error
        )

        if attempt < MAX_RETRIES:
            time.sleep(wait)

    raise RuntimeError(
        f"Gave up after {MAX_RETRIES} attempts "
        f"at offset {offset}: {last_error}"
    )









def get_total(page: dict) -> int:
    """Return the number of records the API says it has."""

    if "total" not in page:
        raise RuntimeError("API response has no 'total' field")

    return int(page["total"])


def check_duplicates(records: list[dict]) -> None:
    """Fail if two records share a station, pollutant and timestamp."""

    seen = {}
    exact = 0
    conflicting = 0

    for record in records:
        key = tuple(record.get(field) for field in KEY_FIELDS)

        if key not in seen:
            seen[key] = record
        elif seen[key] == record:
            exact += 1
        else:
            conflicting += 1

    if exact or conflicting:
        raise RuntimeError(
            f"Duplicate records: {exact} exact, {conflicting} conflicting "
            f"({len(seen)} unique of {len(records)})"
        )


def fetch_all(api_key: str) -> list[dict]:
    """Download every record in one request and check nothing is missing."""

    page = fetch_page(api_key, 0)
    records = page.get("records", [])
    total = get_total(page)

    logger.info("Got %d of %d records", len(records), total)

    if len(records) != total:
        raise RuntimeError(
            f"Incomplete download: got {len(records)} of {total} records"
        )

    check_duplicates(records)

    # The API reloads its data regularly, and total grows while it does.
    # Ask again from the end of the data: total must not have changed.
    time.sleep(SETTLE_SECONDS)
    new_total = get_total(fetch_page(api_key, len(records)))

    if new_total != total:
        raise RuntimeError(
            f"Total changed from {total} to {new_total} during the download. "
            "The API is probably reloading its data: try again in a few minutes"
        )

    return records


def save_raw(records: list[dict]) -> Path:
    """Save the records untouched, in a folder per day."""

    now = datetime.now(timezone.utc)

    folder = RAW_DIR / now.strftime("%Y-%m-%d")
    folder.mkdir(parents=True, exist_ok=True)

    path = folder / f"aqi_{now.strftime('%H%M%S')}.json"

    payload = {
        "fetched_at": now.isoformat(),
        "count": len(records),
        "records": records
    }

    # Write under another name first, so a half-written file never looks finished.
    part = path.with_name(f"{path.name}.{uuid4().hex}.part")

    try:
        part.write_text(json.dumps(payload, indent=2), encoding="utf-8")
        os.link(part, path)  # unlike a rename, never replaces an existing file
    finally:
        part.unlink(missing_ok=True)

    return path








def main() -> None:
    load_dotenv()

    api_key = os.environ.get("DATA_GOV_API_KEY")

    if not api_key:
        raise SystemExit("DATA_GOV_API_KEY is missing from .env")

    records = fetch_all(api_key)

    path = save_raw(records)

    logger.info("Saved %d records to %s", len(records), path)

    if records:
        logger.info("Fields in a record: %s", sorted(records[0].keys()))


if __name__ == "__main__":
    main()
