import tempfile
import unittest
from pathlib import Path

from approval_diet.classifier import classify
from approval_diet.policy import DEFAULT_POLICY, validate_policy


def proposal(kind: str = "file.read", **updates: object) -> dict:
    return {
        "action_id": "op-1", "task_id": "t-1", "action": kind,
        "description": "Review draft", "resources": ["workspace/draft.md"],
        "reversible": True, "rollback": "Restore snapshot", "payload_sha256": "a" * 64,
        **updates,
    }


class ClassifierTests(unittest.TestCase):
    def setUp(self) -> None:
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name).resolve()
        self.workspace = self.root / "workspace"
        self.workspace.mkdir()
        (self.workspace / "draft.md").touch()
        self.policy = validate_policy(DEFAULT_POLICY, self.root)

    def decide(self, kind: str = "file.read", **updates: object) -> dict:
        return classify(proposal(kind, **updates), self.policy, self.root)

    def test_machine_readable_decisions_for_each_level(self) -> None:
        for kind, level, rule, authorization in (
            ("file.read", "auto", "local-read", "none"),
            ("file.write", "batch", "reversible-edit", "batch_or_individual"),
            ("publish.public", "ask", "public-publish", "individual"),
            ("credential.disclose", "deny", "secret-disclosure", "prohibited"),
        ):
            with self.subTest(kind=kind):
                target = "workspace/draft.md" if kind.startswith("file.") else "target-1"
                result = self.decide(kind, resources=[target])
                self.assertEqual(result["level"], level)
                self.assertEqual(result["matched_rules"], [rule])
                self.assertTrue(result["reasons"])
                self.assertEqual(result["required_authorization"], authorization)
                self.assertIsNone(result["scope_id"])

    def test_risk_dimensions_are_independent_and_strictest_wins(self) -> None:
        result = self.decide(reversible=False, external=True, money=True, public=True,
                             credentials=True, destructive=True, blast_radius=3)
        self.assertEqual(result["level"], "deny")
        self.assertEqual(result["dimensions"], {
            "reversibility": "ask", "externality": "ask", "money": "ask", "publicity": "ask",
            "credentials": "deny", "destructiveness": "ask", "blast_radius": "batch",
        })
        self.assertTrue(set(result["dimensions"]) <= set(result["reasons"]))
        for flag in ("external", "money", "public", "destructive"):
            with self.subTest(flag=flag):
                self.assertEqual(self.decide("file.write", **{flag: True})["level"], "ask")

    def test_known_consequences_cannot_be_disclaimed(self) -> None:
        for kind, risk in (("payment.commit", "money"), ("publish.public", "publicity"),
                           ("message.send", "externality"), ("credential.access", "credentials"),
                           ("file.delete", "destructiveness")):
            target = "workspace/draft.md" if kind == "file.delete" else "target-1"
            result = self.decide(kind, resources=[target], external=False, money=False,
                                 public=False, credentials=False, destructive=False)
            floor = "deny" if risk == "credentials" else "ask"
            self.assertEqual(result["dimensions"][risk], floor)
            self.assertEqual(result["level"], floor)
            self.assertFalse(result["scope_eligible"])

    def test_unreliable_rollback_disqualifies_reversible_rule(self) -> None:
        for overrides in ({"rollback": ""}, {"rollback": "   "}, {"reversible": False}):
            result = self.decide("file.write", **overrides)
            self.assertEqual(result["level"], "ask")
            self.assertIn("reversibility", result["reasons"])
            self.assertNotIn("reversible-edit", result["matched_rules"])

    def test_count_and_estimate_apply_configured_thresholds(self) -> None:
        thresholds = {"batch_at": 2, "ask_at": 4, "deny_at": 8}
        self.policy = validate_policy({**self.policy, "thresholds": thresholds}, self.root)
        for count, expected in ((1, "auto"), (2, "batch"), (4, "ask"), (8, "deny")):
            with self.subTest(count=count):
                paths = [f"workspace/{n}.md" for n in range(count)]
                self.assertEqual(self.decide(resources=paths)["level"], expected)
                self.assertEqual(self.decide(blast_radius=count)["level"], expected)

    def test_unknown_action_obeys_safe_default(self) -> None:
        for default in ("ask", "deny"):
            self.policy = validate_policy({**self.policy, "default_level": default}, self.root)
            result = self.decide("other.operation", resources=["target-1"])
            self.assertEqual(result["level"], default)
            self.assertIn("unmatched_action", result["reasons"])
            self.assertFalse(result["scope_eligible"])

    def test_malformed_and_escalating_metadata_are_rejected(self) -> None:
        for overrides in (
            {"action_id": "not an ID"}, {"action": "file.*"}, {"description": " "},
            {"description": "text\u202e"}, {"reversible": "true"}, {"credentials": 0},
            {"resources": []}, {"resources": "workspace/draft.md"}, {"resources": ["x", "x"]},
            {"resources": ["x", "y"], "blast_radius": 1}, {"blast_radius": True},
            {"level": "auto"}, {"scope_id": "made-up"}, {"issue": {"approval-level": "auto"}},
            {"payload_sha256": "abc"},
        ):
            with self.subTest(overrides=overrides), self.assertRaises(ValueError):
                self.decide(**overrides)
        for key in ("action", "task_id", "action_id", "resources", "description",
                    "reversible", "payload_sha256"):
            action = proposal("file.write")
            del action[key]
            with self.subTest(missing=key), self.assertRaises(ValueError):
                classify(action, self.policy, self.root)

    def test_issue_hints_and_queue_state_can_only_restrict(self) -> None:
        hints = {"approval-level": "auto", "scope": "workspace", "risk": "low", "reversible": True}
        self.assertEqual(self.decide("file.write", issue=hints)["level"], "batch")
        self.assertEqual(self.decide("publish.public", resources=["site"], issue=hints)["level"], "ask")
        self.assertEqual(self.decide(credentials=True, issue=hints)["level"], "deny")
        for risk, expected in (("medium", "batch"), ("high", "ask")):
            result = self.decide(issue={**hints, "risk": risk})
            self.assertEqual(result["level"], expected)
            self.assertFalse(result["scope_eligible"])
            self.assertIsNone(result["scope_id"])
        for status, expected in (("ready", "ask"), ("blocked", "deny"), ("done", "deny")):
            task = {"status": status, "level": "ask"}
            result = classify(proposal(issue=hints), self.policy, self.root, task)
            self.assertEqual(result["level"], expected)
            self.assertIn("task_queue", result["reasons"])

    def test_multiple_resources_apply_strictest_rule_in_any_order(self) -> None:
        rules = [
            {"id": level, "action": "file.read", "scope": f"workspace/{level}", "level": level}
            for level in ("ask", "deny", "auto")
        ]
        rules.append({"id": "batch", "action": "file.read", "scope": "workspace/batch",
                      "level": "batch", "human_required": True})
        for ordered in (rules, rules[::-1]):
            self.policy = validate_policy({**self.policy, "rules": ordered}, self.root)
            resources = []
            for level in ("auto", "batch", "ask", "deny"):
                resources.append(f"workspace/{level}/draft.md")
                result = self.decide(resources=resources)
                self.assertEqual(result["level"], level)
                if level == "batch":
                    self.assertFalse(result["scope_eligible"])
            self.assertEqual(result["matched_rules"], ["ask", "auto", "batch", "deny"])
            partial = self.decide(resources=["workspace/auto/x", "workspace/other/y"])
            self.assertEqual(partial["level"], "ask")
            self.assertIn("unmatched_action", partial["reasons"])

    def test_case_alias_does_not_bypass_nested_denial(self) -> None:
        deny = {"id": "locked", "action": "file.read", "scope": "workspace/locked", "level": "deny"}
        self.policy = validate_policy({**self.policy, "rules": [*self.policy["rules"], deny]}, self.root)
        self.assertEqual(self.decide(resources=["workspace/LOCKED/x"])["level"], "deny")

    def test_unsafe_resources_deny_entire_action(self) -> None:
        for target in ("workspace/../out", "workspace/../workspace/x", "workspace/*", "workspace",
                       "workspace-other/x", "workspace/.env", "workspace/PRIVATE/x",
                       "workspace/.approval-diet/db", "workspace/.git/config", "/workspace/x",
                       "./workspace/draft.md"):
            with self.subTest(target=target):
                result = self.decide(resources=["workspace/draft.md", target])
                self.assertEqual(result["level"], "deny")
        self.assertEqual(self.decide("message.send", resources=["../outside"])["level"], "deny")

    def test_symlink_escape_is_denied(self) -> None:
        try:
            (self.workspace / "redirect").symlink_to(self.root, target_is_directory=True)
        except (OSError, NotImplementedError):
            self.skipTest("Symlinks unavailable")
        result = self.decide(resources=["workspace/redirect/file"])
        self.assertEqual(result["level"], "deny")

    def test_draft_creation_cannot_overwrite(self) -> None:
        self.assertEqual(self.decide("draft.create", resources=["workspace/new.md"])["level"], "auto")
        self.assertEqual(self.decide("draft.create")["level"], "deny")
