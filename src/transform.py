"""Step 4: turn raw API records into clean, validated readings. No database here."""

from collections import defaultdict
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from decimal import Decimal, InvalidOperation

IST = timezone(timedelta(hours=5, minutes=30), name="IST")  # working assumption, see Problems log

TIMESTAMP_FORMAT = "%d-%m-%Y %H:%M:%S"

MISSING_MARKERS = {"", "NA", "N/A", "NULL", "NONE", "-"}

KNOWN_POLLUTANTS = {"PM2.5", "PM10", "NO2", "SO2", "CO", "OZONE", "NH3"}

MAX_MEASUREMENT = Decimal("99999999.99")  # largest value a NUMERIC(10, 2) column can store


class ValidationError(ValueError):
    """A record broke a rule. The message is the rejection reason."""


@dataclass(frozen=True)
class CleanReading:
    station_name: str
    city: str
    state: str
    country: str
    latitude: Decimal | None
    longitude: Decimal | None
    pollutant_code: str
    observed_at: datetime
    min_value: Decimal | None
    max_value: Decimal | None
    avg_value: Decimal | None

    @property
    def key(self) -> tuple:
        return (self.station_name, self.pollutant_code, self.observed_at)


def is_missing(value) -> bool:
    return value is None or str(value).strip().upper() in MISSING_MARKERS


def parse_number(value, field: str) -> Decimal | None:
    if is_missing(value):
        return None

    try:
        number = Decimal(str(value).strip())
    except InvalidOperation:
        raise ValidationError(f"{field} is not a number: {value!r}") from None

    if not number.is_finite():
        raise ValidationError(f"{field} is not a number: {value!r}")

    return number


def parse_observed_at(value) -> datetime:
    if is_missing(value):
        raise ValidationError("last_update is missing")

    try:
        naive = datetime.strptime(str(value).strip(), TIMESTAMP_FORMAT)
    except ValueError:
        raise ValidationError(f"last_update has an unexpected format: {value!r}") from None

    return naive.replace(tzinfo=IST)


def required_text(raw: dict, field: str) -> str:
    value = raw.get(field)

    if is_missing(value):
        raise ValidationError(f"{field} is missing")

    return " ".join(str(value).split())


def clean_record(raw: dict) -> CleanReading:
    station = required_text(raw, "station")
    city = required_text(raw, "city")
    state = required_text(raw, "state")
    country = required_text(raw, "country")

    code = required_text(raw, "pollutant_id").upper()

    if code not in KNOWN_POLLUTANTS:
        raise ValidationError(f"unknown pollutant: {code}")

    latitude = parse_number(raw.get("latitude"), "latitude")
    longitude = parse_number(raw.get("longitude"), "longitude")

    if latitude is not None and not -90 <= latitude <= 90:
        raise ValidationError(f"latitude out of range: {latitude}")

    if longitude is not None and not -180 <= longitude <= 180:
        raise ValidationError(f"longitude out of range: {longitude}")

    low = parse_number(raw.get("min_value"), "min_value")
    high = parse_number(raw.get("max_value"), "max_value")
    avg = parse_number(raw.get("avg_value"), "avg_value")

    present = [v for v in (low, high, avg) if v is not None]

    if 0 < len(present) < 3:
        raise ValidationError("partly missing values: min, max and avg must be all present or all missing")

    if any(v < 0 for v in present):
        raise ValidationError("negative measurement")

    if any(v > MAX_MEASUREMENT for v in present):
        raise ValidationError(f"measurement too large: the database limit is {MAX_MEASUREMENT}")

    if present and not low <= avg <= high:
        raise ValidationError(f"values out of order: expected min <= avg <= max, got {low}, {avg}, {high}")

    observed_at = parse_observed_at(raw.get("last_update"))

    return CleanReading(station, city, state, country, latitude, longitude,
                        code, observed_at, low, high, avg)


def transform_snapshot(records: list[dict], source_file: str) -> tuple[list, list, int]:
    """Clean every record. Returns (clean readings, rejected records, exact duplicates removed)."""

    rejected = []
    groups = defaultdict(list)

    for raw in records:
        try:
            reading = clean_record(raw)
        except ValidationError as error:
            rejected.append({"raw_record": raw, "reason": str(error),
                             "source_file": source_file})
            continue

        groups[reading.key].append((reading, raw))

    clean = []
    exact_duplicates = 0

    for group in groups.values():
        distinct = {reading for reading, _ in group}

        if len(distinct) == 1:
            clean.append(group[0][0])
            exact_duplicates += len(group) - 1
        else:
            for _, raw in group:
                rejected.append({
                    "raw_record": raw,
                    "reason": "conflicting duplicate: same station, pollutant and time, different values",
                    "source_file": source_file,
                })

    return clean, rejected, exact_duplicates


def station_conflicts(readings: list) -> list[str]:
    """Station names that appear with more than one set of details."""

    details = defaultdict(set)

    for r in readings:
        details[r.station_name].add((r.city, r.state, r.country, r.latitude,
                                     r.longitude))

    return sorted(name for name, seen in details.items() if len(seen) > 1)
