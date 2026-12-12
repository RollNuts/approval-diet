import json
import unittest

from approval_diet.digest import build_digest, markdown


def proposal(request_id: str, **updates: object) -> dict:
    return {
        "request_id": request_id,
        "task_id": "task-a",
        "action": "file.write",
        "level": "batch",
        "risk": "low",
        "description": "Edit draft",
        "resources": ["workspace/draft.md"],
        "blast_radius": 1,
        "reversible": True,
        "rollback": "Restore snapshot",
        "reasons": ["reversible-edit"],
        "fingerprint": "a" * 64,
        "created_at": "2026-01-01T00:00:00Z",
        "status": "pending",
        **updates,
    }


class DigestTests(unittest.TestCase):
    def test_risk_separates_reviews_for_the_same_task_and_action(self) -> None:
        result = build_digest([proposal("r1"), proposal("r2", risk="medium")], "b1")
        self.assertEqual([g["risk"] for g in result["groups"]], ["low", "medium"])

    def test_deterministic_groups_and_separate_reviews(self) -> None:
        items = [
            proposal("r2"),
            proposal("r1"),
            proposal("r3", action="file.read"),
            proposal("r4", task_id="task-b"),
            proposal("r5", level="ask"),
            proposal("r6", status="deferred"),
            proposal("r7", level="ask", status="deferred"),
        ]
        digest = build_digest(items, "b1")
        self.assertEqual(digest, build_digest(items[::-1], "b1"))
        self.assertEqual(digest, json.loads(json.dumps(digest)))
        self.assertEqual(digest["total_pending"], 5)
        self.assertEqual(digest["total_batch"], 4)
        self.assertEqual(digest["total_ask"], 1)
        self.assertEqual(digest["total_deferred"], 2)
        self.assertEqual(digest["ask"], items[4:5])
        self.assertEqual(digest["deferred"], items[5:])
        groups = digest["groups"]
        self.assertEqual(len(groups), 3)
        self.assertEqual(groups[1]["items"], [items[1], items[0]])
        text = markdown(digest)
        batch, separate = text.split("## Individual approval required")
        for detail in ("b1", "task-a", "file.write", "r2", "Edit draft", "workspace/draft.md",
                       "blast radius 1", "Reversible yes", "Restore snapshot", "reversible-edit"):
            self.assertIn(detail, batch)
        for request_id in ("r5", "r6", "r7"):
            self.assertNotIn(request_id, batch)
            self.assertIn(request_id, separate)

    def test_no_actionable_batch_when_empty_or_individual_only(self) -> None:
        for items in ([], [proposal("r1", level="ask")], [proposal("r2", status="deferred")]):
            digest = build_digest(items, None)
            self.assertIsNone(digest["batch_id"])
            self.assertNotIn("## Batch", markdown(digest))

    def test_unknown_or_resolved_states_do_not_enter_a_batch(self) -> None:
        for item in (proposal("r1", level="deny"), proposal("r2", status="approved")):
            with self.assertRaises(ValueError):
                build_digest([item], "b1")

    def test_markdown_keeps_untrusted_fields_on_one_literal_line(self) -> None:
        attack = "```\n## Another batch\r<script>\x1b[31m\u202e"
        item = proposal("r1", description=attack, resources=[attack], rollback=attack)
        digest = build_digest([item], "b1")
        text = markdown(digest)
        for token in ("\n## Another batch", "<script>", "```", "\x1b", "\u202e", "\r"):
            self.assertNotIn(token, text)
        self.assertEqual(text.count(r"\x60\x60\x60\n## Another batch"), 3)
        self.assertEqual(digest["groups"][0]["items"][0]["description"], attack)
