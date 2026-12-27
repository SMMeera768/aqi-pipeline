"""Step 2 failure tests for src/ingest.py.

Every API response is mocked, so no network or real API key is needed.
Run from the project root:

    python -m unittest discover -s tests -v
"""

import json
import os
import sys
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from email.utils import format_datetime
from pathlib import Path
from unittest.mock import Mock, patch

import requests

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

import ingest

FAKE_KEY = "fake-key-for-tests"
# Real request errors include the full URL, so the mocked ones do too.
URL_WITH_KEY = f"{ingest.BASE_URL}?api-key={FAKE_KEY}"


def api_response(status=200, body=None, **headers):
    response = requests.Response()
    response.headers.update({name.replace("_", "-"): value for name, value in headers.items()})
    response.status_code = status
    response.url = URL_WITH_KEY
    response._content = json.dumps(body or {}).encode()
    return response


def record(number, **changes):
    """Build one realistic record. Each number gives a different station."""
    return {
        "country": "India",
        "state": "Tamil Nadu",
        "city": "Coimbatore",
        "station": f"Station {number}, Coimbatore - TNPCB",
        "last_update": "26-12-2026 20:00:00",
        "latitude": "10.942451",
        "longitude": "76.978996",
        "pollutant_id": "NO2",
        "min_value": "22",
        "max_value": "23",
        "avg_value": "23",
        **changes,
    }


def reply(records, total):
    return api_response(body={"total": total, "records": records})


def page(count, total):
    return reply([record(i) for i in range(count)], total)


def confirm(total):
    """The second reply: no more records, and the total again."""
    return reply([], total)


class IngestTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.raw_dir = Path(temp.name)

        self.get = self.start(patch.object(ingest.requests, "get"))
        self.sleep = self.start(patch.object(ingest.time, "sleep"))
        self.start(patch.object(ingest, "load_dotenv"))
        self.start(patch.object(ingest, "RAW_DIR", self.raw_dir))
        self.start(patch.dict(os.environ, {"DATA_GOV_API_KEY": FAKE_KEY}))

    def start(self, patcher):
        self.addCleanup(patcher.stop)
        return patcher.start()

    def run_main(self, *responses):
        """Run main() against the given responses and return its log text."""
        self.get.side_effect = list(responses)
        with self.assertLogs(ingest.logger, "INFO") as logs:
            ingest.main()
        return "\n".join(logs.output)

    def run_main_failing(self, *responses):
        """Run main(), expect a RuntimeError, and check nothing was saved."""
        self.get.side_effect = list(responses)
        with patch.object(ingest, "logger", Mock()) as logger:
            with self.assertRaises(RuntimeError) as caught:
                ingest.main()
        self.assertEqual(self.snapshots(), [])
        self.assertIsNone(caught.exception.__context__)
        output = f"{caught.exception} {logger.mock_calls}"
        self.assertNotIn(FAKE_KEY, output)
        return str(caught.exception)

    def snapshots(self):
        return list(self.raw_dir.rglob("*.json"))

    def saved(self):
        (path,) = self.snapshots()
        return json.loads(path.read_text(encoding="utf-8"))

    # 1. HTTP 4xx
    def test_4xx_fails_without_retry(self):
        for status in (400, 401, 403, 404, 422):
            with self.subTest(status=status):
                self.get.reset_mock()
                message = self.run_main_failing(api_response(status))
                self.assertIn(f"HTTP {status}", message)
                self.assertEqual(self.get.call_count, 1)
        self.sleep.assert_not_called()

    # 2. Network timeout
    def test_timeout_is_retried(self):
        self.run_main(
            requests.ReadTimeout(URL_WITH_KEY), page(1, 1), confirm(1)
        )
        self.assertEqual(self.get.call_count, 3)
        self.assertEqual(self.saved()["count"], 1)

    # 3. Repeated network failure
    def test_retry_limit_is_respected(self):
        for error in (requests.ReadTimeout, requests.ConnectionError):
            with self.subTest(error=error.__name__):
                self.get.reset_mock()
                self.sleep.reset_mock()
                message = self.run_main_failing(*[error(URL_WITH_KEY)] * 10)
                self.assertIn("Gave up after 3 attempts", message)
                self.assertIn(error.__name__, message)
                self.assertEqual(self.get.call_count, 3)
                waits = [call.args[0] for call in self.sleep.call_args_list]
                self.assertEqual(waits, [2, 4])

    # 4. HTTP 5xx
    def test_5xx_is_retried(self):
        self.run_main(
            api_response(500), api_response(503), page(1, 1), confirm(1)
        )
        self.assertEqual(self.get.call_count, 4)
        self.assertEqual(self.saved()["count"], 1)

    def test_repeated_5xx_gives_up(self):
        message = self.run_main_failing(*[api_response(503)] * 10)
        self.assertIn("server error 503", message)
        self.assertEqual(self.get.call_count, 3)

    # HTTP 429: too many requests
    def waits_after_429(self, **headers):
        """Get one 429, then succeed. Return the waits, without the final settle wait."""
        self.sleep.reset_mock()
        self.run_main(api_response(429, **headers), page(1, 1), confirm(1))
        waits = [call.args[0] for call in self.sleep.call_args_list]
        self.assertEqual(waits.pop(), ingest.SETTLE_SECONDS)
        return waits

    def test_429_is_retried(self):
        self.assertEqual(self.waits_after_429(), [2])
        self.assertEqual(self.get.call_count, 3)
        self.assertEqual(self.saved()["count"], 1)

    def test_429_waits_as_long_as_the_api_asks(self):
        self.assertEqual(self.waits_after_429(Retry_After="7"), [7])

    def test_429_accepts_a_date(self):
        now = datetime.now(timezone.utc)
        soon = format_datetime(now + timedelta(seconds=30), usegmt=True)
        (wait,) = self.waits_after_429(Retry_After=soon)
        self.assertTrue(20 < wait <= 30, wait)

    def test_429_with_a_past_date_does_not_wait(self):
        past = format_datetime(datetime.now(timezone.utc) - timedelta(seconds=30), usegmt=True)
        self.assertEqual(self.waits_after_429(Retry_After=past), [0])

    def test_429_with_an_unusable_header_uses_the_normal_wait(self):
        for number, value in enumerate(("soon", "-5", "1.5", "", "\u00b2")):
            with self.subTest(value=value), patch.object(
                    ingest, "RAW_DIR", self.raw_dir / str(number)):
                self.assertEqual(self.waits_after_429(Retry_After=value), [2])

    def test_repeated_429_gives_up(self):
        message = self.run_main_failing(*[api_response(429)] * 10)
        self.assertIn("Gave up after 3 attempts", message)
        self.assertIn("HTTP 429", message)
        self.assertEqual(self.get.call_count, 3)

    def test_429_with_a_very_long_wait_fails_at_once(self):
        far = format_datetime(datetime.now(timezone.utc) + timedelta(days=1), usegmt=True)
        for value in (str(ingest.MAX_RETRY_AFTER + 1), far, "9" * 20):
            with self.subTest(value=value[:40]):
                self.get.reset_mock()
                message = self.run_main_failing(api_response(429, Retry_After=value))
                self.assertIn("HTTP 429", message)
                self.assertEqual(self.get.call_count, 1)
        self.sleep.assert_not_called()

    # 5. Incomplete downloads
    def test_premature_empty_page_is_not_saved(self):
        message = self.run_main_failing(page(0, 5))
        self.assertIn("got 0 of 5 records", message)

    def test_api_page_size_limit_is_detected(self):
        message = self.run_main_failing(page(2, 5))
        self.assertIn("got 2 of 5 records", message)

    def test_missing_total_is_not_saved(self):
        message = self.run_main_failing(api_response(body={"message": "error"}))
        self.assertIn("no 'total' field", message)

    def test_total_change_is_detected(self):
        for new_total in (3, 1):
            with self.subTest(new_total=new_total):
                message = self.run_main_failing(page(2, 2), confirm(new_total))
                self.assertIn(f"changed from 2 to {new_total}", message)

    def test_empty_dataset_that_starts_filling_is_not_saved(self):
        message = self.run_main_failing(page(0, 0), page(3, 3))
        self.assertIn("changed from 0 to 3", message)

    # 6. Successful ingestion
    def test_all_unique_records_are_saved_unchanged(self):
        records = [
            record(1),
            record(1, pollutant_id="PM10"),
            record(1, last_update="26-12-2026 21:00:00"),
            record(2, min_value="NA", max_value="NA", avg_value="NA"),
        ]
        self.run_main(reply(records, 4), confirm(4))
        self.assertEqual(self.saved()["count"], 4)
        self.assertEqual(self.saved()["records"], records)

    def test_data_is_downloaded_in_one_request(self):
        self.run_main(page(3, 3), confirm(3))
        params = [call.kwargs["params"] for call in self.get.call_args_list]
        self.assertEqual([p["offset"] for p in params], [0, 3])
        self.assertEqual(params[0]["limit"], 5000)
        self.sleep.assert_called_once_with(ingest.SETTLE_SECONDS)

    def test_legitimate_empty_dataset_is_saved(self):
        self.run_main(page(0, 0), confirm(0))
        self.assertEqual(self.saved()["count"], 0)

    # Saving
    def test_a_saved_snapshot_is_never_replaced(self):
        with patch.object(ingest, "datetime") as clock:
            clock.now.return_value = datetime(2026, 12, 27, 14, 4, 1, tzinfo=timezone.utc)
            path = ingest.save_raw([record(1)])
            before = path.read_bytes()
            with self.assertRaises(FileExistsError):
                ingest.save_raw([record(2)])
        self.assertEqual(path.read_bytes(), before)
        self.assertEqual([p for p in self.raw_dir.rglob("*") if p.is_file()], [path])

    def test_an_interrupted_save_leaves_nothing_behind(self):
        write_text = Path.write_text

        def stop_halfway(path, text, **options):
            write_text(path, text[:10], **options)
            raise KeyboardInterrupt

        with patch.object(Path, "write_text", stop_halfway), self.assertRaises(KeyboardInterrupt):
            ingest.save_raw([record(1)])
        self.assertEqual([p for p in self.raw_dir.rglob("*") if p.is_file()], [])

    # Duplicates
    def test_overlapping_data_is_not_saved(self):
        """The original bug: the count is right, but 1 repeats and 3 is missing."""
        records = [record(0), record(1), record(1), record(2)]
        message = self.run_main_failing(reply(records, 4))
        self.assertIn("1 exact, 0 conflicting (3 unique of 4)", message)

    def test_conflicting_duplicates_are_not_saved(self):
        records = [record(1), record(1, avg_value="22")]
        message = self.run_main_failing(reply(records, 2))
        self.assertIn("0 exact, 1 conflicting (1 unique of 2)", message)

    def test_both_kinds_of_duplicate_are_counted(self):
        records = [record(1), record(1), record(1, avg_value="22"), record(2)]
        message = self.run_main_failing(reply(records, 4))
        self.assertIn("1 exact, 1 conflicting (2 unique of 4)", message)

    # 7. Secret protection (failing runs are checked in run_main_failing)
    def test_key_is_not_logged_or_saved_when_a_retry_succeeds(self):
        logs = self.run_main(
            requests.ConnectionError(URL_WITH_KEY),
            api_response(500),
            page(1, 1),
            confirm(1),
        )
        self.assertIn("ConnectionError", logs)
        self.assertNotIn(FAKE_KEY, logs)
        self.assertNotIn(FAKE_KEY, json.dumps(self.saved()))


if __name__ == "__main__":
    unittest.main()
