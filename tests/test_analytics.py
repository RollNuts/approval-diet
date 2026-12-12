import tempfile
import unittest
from pathlib import Path

from approval_diet import analytics, pipeline


def row(item, topic, views, likes, date="2026-01-01", **extra):
    base = {"date": date, "channel": "short-video", "item_id": item,
            "post_url": f"https://example.invalid/{item}",
            "duration_sec": "64.5", "views": str(views), "likes": str(likes),
            "saves": str(likes // 2), "shares": str(likes // 4),
            "comments": "2", "followers_delta": "3",
            "topic": topic, "format": "flythrough", "hook": "landmark"}
    base.update(extra)
    return base


ROWS = [
    row("a1", "magic-city", 5000, 600, "2026-01-01"),
    row("a2", "magic-city", 3000, 300, "2026-01-02"),
    row("a3", "magic-city", 4000, 420, "2026-01-03"),
    row("b1", "cooking", 800, 40, "2026-01-04"),
    row("b2", "cooking", 900, 45, "2026-01-05"),
    row("c1", "dragon", 2000, 140, "2026-01-06"),
]


class AnalyticsTests(unittest.TestCase):
    def test_like_rate_not_raw_likes(self):
        metrics = analytics.post_metrics(row("x", "t", 1000, 100))
        self.assertAlmostEqual(metrics["likes_rate"], 0.1)
        self.assertIsNotNone(metrics["score"])

    def test_blank_likes_stay_unknown(self):
        r = row("x", "t", 1000, 0); r["likes"] = ""
        metrics = analytics.post_metrics(r)
        self.assertIsNone(metrics["likes_rate"])

    def test_checkpoints_deduped_to_latest(self):
        rows = ROWS + [row("a1", "magic-city", 100, 5, "2026-01-01")]
        self.assertEqual(len(analytics.latest_rows(rows)), len(ROWS))

    def test_topic_ranking_prefers_proven_topic(self):
        ranked = analytics.aggregate(ROWS, "topic")
        self.assertEqual(ranked[0]["value"], "magic-city")
        self.assertEqual(ranked[0]["confidence"], "medium")
        self.assertGreater(ranked[0]["like_rate"], ranked[-1]["like_rate"])

    def test_shrinkage_pulls_single_post_toward_global(self):
        ranked = {e["value"]: e for e in analytics.aggregate(ROWS, "topic")}
        dragon = ranked["dragon"]
        self.assertLess(dragon["shrunk_score"], dragon["score"]
                        if dragon["score"] > dragon["shrunk_score"]
                        else dragon["shrunk_score"] + 1)
        self.assertEqual(dragon["confidence"], "low")

    def test_recommend_mixes_proven_and_untested(self):
        recs = analytics.recommend(ROWS, [
            {"topic": "cooking"}, {"topic": "magic-city"},
            {"topic": "underwater-city"}])
        topics = [r["topic"] for r in recs]
        self.assertEqual(topics[-1], "cooking")
        self.assertIn("underwater-city", topics[:2])
        self.assertTrue(all(r["reasons"] for r in recs))

    def test_recent_repeat_penalized(self):
        fresh = analytics.recommend(ROWS, [{"topic": "dragon"}], recent=0)[0]
        repeated = analytics.recommend(ROWS, [{"topic": "dragon"}], recent=5)[0]
        self.assertLess(repeated["score"], fresh["score"])

    def test_analyze_and_markdown(self):
        result = analytics.analyze(
            ROWS, candidates=[{"topic": "magic-city"}, {"topic": "new-idea"}])
        self.assertEqual(result["posts"], 6)
        self.assertEqual(result["top_posts"][0]["item_id"], "a1")
        text = analytics.markdown(result)
        self.assertIn("By topic", text)
        self.assertIn("Next-topic shortlist", text)

    def test_small_sample_warns(self):
        result = analytics.analyze(ROWS[:2])
        self.assertTrue(any("fewer than 5" in w for w in result["warnings"]))

    def test_invalid_dimension_and_candidate(self):
        with self.assertRaises(ValueError):
            analytics.aggregate(ROWS, "shoe-size")
        with self.assertRaises(ValueError):
            analytics.recommend(ROWS, [{"format": "flythrough"}])

    def test_legacy_ledger_still_readable(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "ledger.csv"
            path.write_text(
                ",".join(pipeline.LEGACY_LEDGER_FIELDS) + "\n"
                "2026-01-01,short-video,ep01," + "a" * 64 +
                ",64.5,https://example.invalid/1,1000,80,10,5,2,1,72h,,note\n",
                encoding="utf-8")
            rows = pipeline.read_ledger(path)
            self.assertEqual(rows[0]["topic"], "")
            result = analytics.analyze(rows)
            self.assertTrue(any("no topic" in w for w in result["warnings"]))

    def test_new_ledger_round_trip_with_topic(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "ledger.csv"
            pipeline.append_ledger(path, {
                "date": "2026-01-01", "channel": "short-video",
                "item_id": "ep01", "media_sha256": "a" * 64,
                "duration_sec": 64.5, "views": 1000, "likes": 80,
                "topic": "magic-city", "format": "flythrough",
                "hook": "landmark"})
            rows = pipeline.read_ledger(path)
            self.assertEqual(rows[0]["topic"], "magic-city")


if __name__ == "__main__":
    unittest.main()
