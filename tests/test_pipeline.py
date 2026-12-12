import tempfile
import unittest
from pathlib import Path

from approval_diet import pipeline

CONFIG = {
    "version": 1,
    "channels": [{
        "name": "short-video",
        "min_duration_sec": 61,
        "aspect": "9:16",
        "require_native_aspect": True,
        "ai_label_required": True,
        "caption_required": ["AI-generated"],
        "caption_forbidden": ["SECRET-CODE"],
        "visibility": "public",
    }],
}


def item(**overrides):
    base = {
        "item_id": "ep01",
        "media_sha256": "a" * 64,
        "duration_sec": 64.5,
        "width": 1080,
        "height": 1920,
        "native_aspect": True,
        "ai_generated": True,
        "qc_passed": True,
        "captions": {"short-video": "Hello. AI-generated."},
    }
    base.update(overrides)
    return base


class PipelineTests(unittest.TestCase):
    def test_plan_picks_first_postable(self):
        result = pipeline.plan(CONFIG, [item()], [])
        self.assertEqual(result["selections"][0]["item_id"], "ep01")

    def test_cropped_landscape_is_rejected(self):
        result = pipeline.plan(CONFIG, [item(native_aspect=False)], [])
        self.assertIsNone(result["selections"][0]["item_id"])
        self.assertIn("not_native_aspect", result["skipped"][0]["reason"])

    def test_short_and_forbidden_caption_rejected(self):
        channel = pipeline.validate_config(CONFIG)["channels"][0]
        failures = pipeline.check_item(channel, item(
            duration_sec=10,
            captions={"short-video": "AI-generated SECRET-CODE"}))
        self.assertIn("duration_below_floor", failures)
        self.assertIn("caption_contains_forbidden_text", failures)

    def test_duplicate_by_media_hash(self):
        ledger = [{"channel": "short-video", "item_id": "other",
                   "media_sha256": "a" * 64}]
        result = pipeline.plan(CONFIG, [item()], ledger)
        self.assertIsNone(result["selections"][0]["item_id"])
        self.assertEqual(result["skipped"][0]["reason"], "duplicate")

    def test_proposal_binds_caption(self):
        channel = pipeline.validate_config(CONFIG)["channels"][0]
        one = pipeline.publish_proposal(channel, item(), task_id="t1", action_id="a1")
        two = pipeline.publish_proposal(
            channel, item(captions={"short-video": "Other. AI-generated."}),
            task_id="t1", action_id="a1")
        self.assertEqual(one["action"], "publish.public")
        self.assertNotEqual(one["payload_sha256"], two["payload_sha256"])

    def test_proposal_refuses_qc_failure(self):
        channel = pipeline.validate_config(CONFIG)["channels"][0]
        with self.assertRaises(ValueError):
            pipeline.publish_proposal(channel, item(qc_passed=False),
                                      task_id="t1", action_id="a1")

    def test_ledger_round_trip_and_rates(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "ledger.csv"
            pipeline.append_ledger(path, {
                "date": "2026-01-01", "channel": "short-video", "item_id": "ep01",
                "media_sha256": "a" * 64, "duration_sec": 64.5,
                "post_url": "https://example.invalid/post/1",
                "views": 1000, "saves": 50, "shares": 10,
                "followers_delta": 5, "checkpoint": "24h",
                "changed_variable": "hook"})
            rows = pipeline.read_ledger(path)
            self.assertEqual(rows[0]["likes"], "")  # blank, never invented
            summary = pipeline.metrics_summary(rows)
            self.assertEqual(summary["short-video"]["posts"], 1)
            self.assertAlmostEqual(summary["short-video"]["saves_rate"], 0.05)

    def test_config_rejects_unknown_fields(self):
        with self.assertRaises(ValueError):
            pipeline.validate_config({"version": 1, "channels": [
                {"name": "x", "surprise": True}]})


if __name__ == "__main__":
    unittest.main()
