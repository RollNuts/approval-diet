import csv
import tempfile
import unittest
from pathlib import Path

from approval_diet import analytics, pipeline, wide_ledger

WIDE = [
    {"date": "2026-01-01", "ep": "ep01", "platform": "short-video",
     "url": "https://example.invalid/1", "length_sec": "64.5",
     "event_type": "lantern", "topic": "magic-city", "format": "flythrough",
     "hook": "landmark", "views_24h": "100", "likes_24h": "5",
     "saves_24h": "", "shares_24h": "2", "comments_24h": "1",
     "followers_delta_24h": "3", "views_72h": "250", "views_7d": "",
     "gen_attempts": "7", "notes": "first"},
    {"date": "2026-01-02", "ep": "ep02", "platform": "short-video",
     "url": "https://example.invalid/2", "length_sec": "10",
     "event_type": "", "topic": "cooking", "format": "fixed",
     "hook": "question", "views_24h": "", "likes_24h": "",
     "saves_24h": "", "shares_24h": "", "comments_24h": "",
     "followers_delta_24h": "", "views_72h": "", "views_7d": "",
     "gen_attempts": "", "notes": ""},
]


class WideLedgerTest(unittest.TestCase):
    def test_checkpoint_expansion_and_blanks_stay_unknown(self):
        rows = wide_ledger.convert_rows(WIDE)
        self.assertEqual(len(rows), 3)  # ep01 24h+72h, ep02 no metrics
        day, later, unmeasured = rows
        self.assertEqual(day["checkpoint"], "24h")
        self.assertEqual(day["channel"], "short-video")
        self.assertEqual(day["item_id"], "ep01")
        self.assertEqual(day["duration_sec"], "64.5")
        self.assertEqual(day["views"], "100")
        self.assertEqual(day["saves"], "")  # blank is unknown, not zero
        self.assertEqual(day["followers_delta"], "3")
        self.assertEqual(later["checkpoint"], "72h")
        self.assertEqual(later["views"], "250")
        self.assertEqual(later["likes"], "")  # not recorded at 72h
        self.assertEqual(unmeasured["checkpoint"], "")
        self.assertEqual(unmeasured["views"], "")

    def test_unmapped_columns_preserved_in_notes(self):
        rows = wide_ledger.convert_rows(WIDE)
        self.assertIn("extra: event_type=lantern; gen_attempts=7",
                      rows[0]["notes"])
        self.assertTrue(rows[0]["notes"].startswith("first | "))

    def test_non_numeric_metric_rejected(self):
        bad = [dict(WIDE[0], views_24h="many")]
        with self.assertRaises(ValueError):
            wide_ledger.convert_rows(bad)

    def test_converted_file_reads_back_and_analyzes(self):
        with tempfile.TemporaryDirectory() as tmp:
            source = Path(tmp) / "wide.csv"
            destination = Path(tmp) / "ledger.csv"
            with source.open("w", newline="", encoding="utf-8") as stream:
                writer = csv.DictWriter(stream, fieldnames=list(WIDE[0]))
                writer.writeheader()
                writer.writerows(WIDE)
            result = wide_ledger.convert_file(source, destination)
            self.assertEqual(result["source_rows"], 2)
            self.assertEqual(result["converted_rows"], 3)
            ledger = pipeline.read_ledger(destination)
            self.assertEqual(len(ledger), 3)
            report = analytics.analyze(ledger)
            self.assertEqual(report["posts"], 2)
            self.assertEqual(report["posts_with_views"], 1)
            self.assertEqual(report["total_views"], 250)
            with self.assertRaises(ValueError):
                wide_ledger.convert_file(source, destination)
            wide_ledger.convert_file(source, destination, overwrite=True)


if __name__ == "__main__":
    unittest.main()
