import tempfile
import unittest
from pathlib import Path

from approval_diet import analytics, pipeline


def base_row():
    return {"date": "2026-01-01", "channel": "short-video",
            "item_id": "ep01", "media_sha256": "a" * 64,
            "duration_sec": "64.5",
            "post_url": "https://example.invalid/1",
            "views": "", "likes": "", "checkpoint": "",
            "topic": "magic-city", "format": "flythrough",
            "hook": "landmark"}


def snap(**extra):
    base = {"channel": "short-video", "item_id": "ep01",
            "checkpoint": "24h",
            "captured_at": "2026-01-02T21:00:00+09:00",
            "source": "public-page",
            "metrics": {"views": 1200, "likes": 90, "saves": 40,
                        "shares": 18, "comments": 6}}
    base.update(extra)
    return base


class SnapshotTests(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        self.ledger = Path(self.dir.name) / "ledger.csv"
        pipeline.append_ledger(self.ledger, base_row())

    def tearDown(self):
        self.dir.cleanup()

    def test_append_copies_identity_and_analyze_reads_it(self):
        result = pipeline.ingest_snapshots(self.ledger, snap())
        self.assertEqual(len(result["added"]), 1)
        rows = pipeline.read_ledger(self.ledger)
        self.assertEqual(len(rows), 2)
        row = rows[-1]
        self.assertEqual(row["topic"], "magic-city")
        self.assertEqual(row["checkpoint"], "24h")
        self.assertEqual(row["views"], "1200")
        self.assertIn("snapshot_at=2026-01-02T21:00:00+09:00", row["notes"])
        analysis = analytics.analyze(rows)
        self.assertEqual(analysis["posts"], 1)
        self.assertEqual(analysis["total_views"], 1200)

    def test_exact_reingest_is_skipped_not_duplicated(self):
        pipeline.ingest_snapshots(self.ledger, snap())
        result = pipeline.ingest_snapshots(self.ledger, snap())
        self.assertEqual(result["added"], [])
        self.assertEqual(result["skipped"][0]["reason"], "duplicate")
        self.assertEqual(len(pipeline.read_ledger(self.ledger)), 2)

    def test_same_capture_time_different_metrics_conflicts(self):
        pipeline.ingest_snapshots(self.ledger, snap())
        bad = snap(metrics={"views": 9999})
        with self.assertRaises(ValueError):
            pipeline.ingest_snapshots(self.ledger, [snap(checkpoint="72h",
                captured_at="2026-01-04T21:00:00+09:00"), bad])
        # Whole batch refused: the valid 72h row was not written either.
        self.assertEqual(len(pipeline.read_ledger(self.ledger)), 2)

    def test_later_checkpoint_appends_and_latest_wins(self):
        pipeline.ingest_snapshots(self.ledger, snap())
        pipeline.ingest_snapshots(self.ledger, snap(
            checkpoint="7d", captured_at="2026-01-08T21:00:00+09:00",
            metrics={"views": 3000, "likes": 200}))
        rows = pipeline.read_ledger(self.ledger)
        self.assertEqual(len(rows), 3)
        self.assertEqual(analytics.analyze(rows)["total_views"], 3000)

    def test_match_by_post_url(self):
        result = pipeline.ingest_snapshots(self.ledger, snap(
            item_id="", post_url="https://example.invalid/1"))
        self.assertEqual(len(result["added"]), 1)

    def test_unknown_post_refused(self):
        with self.assertRaises(ValueError):
            pipeline.ingest_snapshots(self.ledger, snap(item_id="nope"))

    def test_validation_fails_closed(self):
        for bad in (snap(checkpoint="1h"),
                    snap(captured_at="2026-01-02 21:00"),
                    snap(captured_at="2026-01-02T21:00:00"),
                    snap(metrics={"views": -1}),
                    snap(metrics={"views": 1.5}),
                    snap(metrics={"views": True}),
                    snap(metrics={"password": 1}),
                    snap(metrics={}),
                    snap(token="secret")):
            with self.assertRaises(ValueError, msg=str(bad)):
                pipeline.ingest_snapshots(self.ledger, bad)
        self.assertEqual(len(pipeline.read_ledger(self.ledger)), 1)

    def test_blank_metric_stays_unknown(self):
        pipeline.ingest_snapshots(self.ledger, snap(
            metrics={"views": 100, "likes": None}))
        row = pipeline.read_ledger(self.ledger)[-1]
        self.assertEqual(row["likes"], "")

    def test_dry_run_writes_nothing(self):
        result = pipeline.ingest_snapshots(self.ledger, snap(), dry_run=True)
        self.assertEqual(len(result["added"]), 1)
        self.assertEqual(len(pipeline.read_ledger(self.ledger)), 1)


if __name__ == "__main__":
    unittest.main()
