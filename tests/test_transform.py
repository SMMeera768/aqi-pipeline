from datetime import timedelta, timezone
from decimal import Decimal

import pytest

from transform import (ValidationError, clean_record, parse_observed_at,
                       station_conflicts, transform_snapshot)


def make_raw(**changes):
    """A valid raw record shaped like the API's. Pass changes to break one field."""

    raw = {
        "country": "India", "state": "TamilNadu", "city": "Coimbatore",
        "station": "SIDCO Kurichi, Coimbatore - TNPCB",
        "last_update": "26-12-2026 20:00:00",
        "latitude": "10.942451", "longitude": "76.978996",
        "pollutant_id": "NO2",
        "min_value": "22", "max_value": "23", "avg_value": "23",
    }

    raw.update(changes)

    return raw


def test_valid_record_is_cleaned():
    reading = clean_record(make_raw())

    assert reading.pollutant_code == "NO2"
    assert reading.avg_value == Decimal("23")


def test_na_becomes_none_not_zero():
    reading = clean_record(make_raw(min_value="NA", max_value="NA",
                                    avg_value="NA"))

    assert reading.min_value is None
    assert reading.avg_value is None


def test_observed_at_is_read_as_ist():
    moment = parse_observed_at("26-12-2026 20:00:00")

    assert moment.utcoffset() == timedelta(hours=5, minutes=30)
    assert moment.astimezone(timezone.utc).hour == 14


@pytest.mark.parametrize("changes, reason_start", [
    ({"min_value": "30", "max_value": "20", "avg_value": "25"}, "values out of order"),
    ({"min_value": "-1", "avg_value": "-1"}, "negative measurement"),
    ({"pollutant_id": "XYZ"}, "unknown pollutant"),
    ({"station": "   "}, "station is missing"),
    ({"last_update": "2026/12/26 20:00"}, "last_update has an unexpected format"),
    ({"latitude": "95"}, "latitude out of range"),
    ({"avg_value": "NA"}, "partly missing values"),
    ({"max_value": "abc"}, "max_value is not a number"),
])
def test_bad_records_are_rejected(changes, reason_start):
    with pytest.raises(ValidationError) as error:
        clean_record(make_raw(**changes))

    assert str(error.value).startswith(reason_start)


def test_exact_duplicates_are_kept_once():
    clean, rejected, duplicates = transform_snapshot([make_raw(),
                                                      make_raw()], "test.json")

    assert len(clean) == 1
    assert duplicates == 1
    assert rejected == []


def test_conflicting_duplicates_are_all_rejected():
    clean, rejected, _ = transform_snapshot([make_raw(),
                                             make_raw(avg_value="22")], "test.json")

    assert clean == []
    assert len(rejected) == 2
    assert rejected[0]["reason"].startswith("conflicting duplicate")


def test_rejected_record_keeps_raw_and_source():
    raw = make_raw(pollutant_id="XYZ")

    _, rejected, _ = transform_snapshot([raw], "data/raw/test.json")

    assert rejected[0]["raw_record"] == raw
    assert rejected[0]["source_file"] == "data/raw/test.json"


# Extra tests: rules and edge cases the tests above do not cover.

@pytest.mark.parametrize("changes, reason_start", [
    ({"city": ""}, "city is missing"),
    ({"state": None}, "state is missing"),
    ({"country": "NA"}, "country is missing"),
    ({"longitude": "-181"}, "longitude out of range"),
    ({"longitude": "east"}, "longitude is not a number"),
    ({"latitude": "NaN"}, "latitude is not a number"),
    ({"max_value": "Infinity"}, "max_value is not a number"),
    ({"last_update": "NA"}, "last_update is missing"),
    ({"last_update": "31-02-2026 20:00:00"}, "last_update has an unexpected format"),
    ({"max_value": "100000000"}, "measurement too large"),
])
def test_more_bad_records_are_rejected(changes, reason_start):
    with pytest.raises(ValidationError) as error:
        clean_record(make_raw(**changes))

    assert str(error.value).startswith(reason_start)


def test_absent_field_is_rejected():
    raw = make_raw()
    del raw["city"]

    with pytest.raises(ValidationError, match="city is missing"):
        clean_record(raw)


@pytest.mark.parametrize("marker", ["NA", "na", "N/A", "NULL", "NONE", "", "  ", "-", None])
def test_every_missing_marker_becomes_none(marker):
    reading = clean_record(make_raw(min_value=marker, max_value=marker, avg_value=marker,
                                    latitude=marker, longitude=marker))

    assert (reading.min_value, reading.max_value, reading.avg_value) == (None, None, None)
    assert (reading.latitude, reading.longitude) == (None, None)


@pytest.mark.parametrize("code", ["PM2.5", "PM10", "NO2", "SO2", "CO", "OZONE", "NH3"])
def test_known_pollutants_are_accepted_in_any_case(code):
    assert clean_record(make_raw(pollutant_id=code.lower())).pollutant_code == code


def test_extra_spaces_are_removed():
    reading = clean_record(make_raw(station="  Civil Lines,  Ajmer - RSPCB "))

    assert reading.station_name == "Civil Lines, Ajmer - RSPCB"


def test_zero_and_largest_storable_value_are_accepted():
    reading = clean_record(make_raw(min_value="0", max_value="99999999.99"))

    assert reading.min_value == 0
    assert reading.max_value == Decimal("99999999.99")


def test_empty_snapshot():
    assert transform_snapshot([], "test.json") == ([], [], 0)


def test_three_copies_count_as_two_duplicates():
    clean, rejected, duplicates = transform_snapshot([make_raw()] * 3, "test.json")

    assert (len(clean), len(rejected), duplicates) == (1, 0, 2)


def test_copies_that_match_after_cleaning_are_exact_duplicates():
    records = [make_raw(), make_raw(city=" Coimbatore ", avg_value="23.0")]
    clean, rejected, duplicates = transform_snapshot(records, "test.json")

    assert (len(clean), len(rejected), duplicates) == (1, 0, 1)


def test_identical_copies_are_rejected_too_if_another_copy_conflicts():
    records = [make_raw(), make_raw(), make_raw(avg_value="22")]
    clean, rejected, duplicates = transform_snapshot(records, "test.json")

    assert (clean, duplicates) == ([], 0)
    assert [r["raw_record"] for r in rejected] == records
    assert {r["source_file"] for r in rejected} == {"test.json"}


def test_same_values_with_different_station_details_conflict():
    clean, rejected, _ = transform_snapshot([make_raw(), make_raw(latitude="11")], "test.json")

    assert clean == []
    assert len(rejected) == 2


def test_invalid_copy_does_not_block_a_valid_one():
    """Current policy: invalid records are rejected before duplicates are compared."""
    records = [make_raw(), make_raw(avg_value="abc")]
    clean, rejected, duplicates = transform_snapshot(records, "test.json")

    assert (len(clean), len(rejected), duplicates) == (1, 1, 0)
    assert rejected[0]["reason"].startswith("avg_value is not a number")


def test_station_conflicts_lists_only_stations_with_different_details():
    readings = [
        clean_record(make_raw(station="A")),
        clean_record(make_raw(station="A", pollutant_id="CO", city="Chennai")),
        clean_record(make_raw(station="B")),
        clean_record(make_raw(station="B", pollutant_id="CO")),
    ]

    assert station_conflicts(readings) == ["A"]
