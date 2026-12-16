"""Тесты контроля отсутствия и задержки production-выпуска."""

from __future__ import annotations

import datetime as dt
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from newsdigest_public.production_status import evaluate_production_status  # noqa: E402

MSK = dt.timezone(dt.timedelta(hours=3))


def at(value: str) -> dt.datetime:
    return dt.datetime.fromisoformat(value)


class ProductionStatusTest(unittest.TestCase):
    def test_empty_manifest(self) -> None:
        result = evaluate_production_status({"latest_date": None}, at("2026-12-16T08:00:00+03:00"))
        self.assertEqual(result["code"], "no_publication")
        self.assertEqual(result["window_end_msk"], "06:50")
        self.assertEqual(result["release_ready_msk"], "09:00")

    def test_delay_starts_after_release_ready_time_not_window_end(self) -> None:
        manifest = {"latest_date": "2026-12-15"}
        waiting = evaluate_production_status(manifest, at("2026-12-16T08:59:00+03:00"))
        self.assertEqual(waiting["code"], "waiting")
        delayed = evaluate_production_status(manifest, at("2026-12-16T09:00:00+03:00"))
        self.assertEqual(delayed["code"], "delayed")
        self.assertIn("09:00 МСК", delayed["note"])
        self.assertIn("06:50 МСК", delayed["note"])

    def test_release_ready_time_is_configurable(self) -> None:
        manifest = {"latest_date": "2026-12-15"}
        waiting = evaluate_production_status(
            manifest,
            at("2026-12-16T09:30:00+03:00"),
            release_ready_msk="10:15",
        )
        self.assertEqual(waiting["code"], "waiting")
        self.assertEqual(waiting["release_ready_msk"], "10:15")
        delayed = evaluate_production_status(
            manifest,
            at("2026-12-16T10:15:00+03:00"),
            release_ready_msk="10:15",
        )
        self.assertEqual(delayed["code"], "delayed")

    def test_today_and_future(self) -> None:
        today = evaluate_production_status(
            {"latest_date": "2026-12-16"}, at("2026-12-16T07:00:00+03:00")
        )
        self.assertEqual(today["code"], "ok")
        future = evaluate_production_status(
            {"latest_date": "2026-12-17"}, at("2026-12-16T07:00:00+03:00")
        )
        self.assertEqual(future["code"], "future")

    def test_release_ready_cannot_be_earlier_than_window_end(self) -> None:
        with self.assertRaises(ValueError):
            evaluate_production_status(
                {"latest_date": None},
                at("2026-12-16T08:00:00+03:00"),
                release_ready_msk="06:00",
            )


if __name__ == "__main__":
    unittest.main()
